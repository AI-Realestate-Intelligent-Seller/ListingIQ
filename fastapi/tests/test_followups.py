"""Tests for the Follow-ups board: only replied threads, and the decisions on them."""

import csv
import io
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from openpyxl import load_workbook

from app.models import Booking, Conversation, Lead, Message, User
from app.sms import service

BROKER_EMAIL = 'ather.shamim@linchpinglobal.net'
OTHER_EMAIL = 'rival@othergroup.net'
CONTACT = '+13125848528'
SECOND_CONTACT = '+13125848529'
SMS_URL = '/api/v1/sms/conversations'
FOLLOWUPS_URL = '/api/v1/followups'
APPOINTMENT_ADDRESS = '4517 W Adams St, Chicago, IL 60624'


@pytest.fixture
def sent_sms(monkeypatch):
    """Capture outbound SMS instead of calling the simulator/Telnyx."""
    outbox = []

    def fake_send(payload):
        outbox.append(payload)
        return {'data': {'id': f'sim-{len(outbox)}'}}

    monkeypatch.setattr('app.sms.service.send_sms', fake_send)
    return outbox


@pytest.fixture(autouse=True)
def no_ai_replies(monkeypatch):
    """Bobbie's pipeline needs DeepSeek; the board only cares that a reply landed."""
    monkeypatch.setattr('app.routes.webhooks.service.process_ai_reply',
                        lambda conversation_id, text: None)


def conversation_payload(**overrides):
    return {
        'contact': CONTACT,
        'name': 'Marcus Webb',
        'property_address': '4517 W Adams St, Austin, TX',
        'outreach_reason': 'The property appears to have come off the market without a recorded sale',
        'ai_enabled': True,
        **overrides,
    }


def start_conversation(client, headers, **overrides) -> int:
    response = client.post(SMS_URL, json=conversation_payload(**overrides), headers=headers)
    assert response.status_code == 201, response.text
    return response.json()['conversation']['id']


def owner_replies(client, text='Maybe — depends what my place is worth honestly', contact=CONTACT):
    response = client.post('/api/v1/webhooks/telnyx', json={'data': {
        'event_type': 'message.received',
        'payload': {
            'id': f'inbound-{contact}',
            'from': {'phone_number': contact},
            'to': [{'phone_number': service.FIXED_FROM}],
            'text': text,
        },
    }})
    assert response.status_code == 200, response.text


# --------------------------------------------------------------------------
# Who is listed
# --------------------------------------------------------------------------

def test_unauthenticated_cannot_list_followups(client):
    assert client.get(FOLLOWUPS_URL).status_code == 401


def test_only_leads_who_replied_are_listed(client, make_user, auth_header, sent_sms):
    """The SMS tab is the whole inbox; Follow-ups is only the answered threads."""
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    replied_id = start_conversation(client, headers)
    silent_id = start_conversation(client, headers, contact=SECOND_CONTACT, name='Priya Nguyen')
    owner_replies(client)

    rows = client.get(FOLLOWUPS_URL, headers=headers).json()
    assert [row['id'] for row in rows] == [replied_id]
    assert rows[0]['reply_count'] == 1
    assert rows[0]['followup_state'] == 'pending'
    # The silent thread is still in the SMS workspace, just not here.
    listed = client.get(SMS_URL, headers=headers).json()
    assert {item['id'] for item in listed} == {replied_id, silent_id}


def test_all_scope_includes_replied_and_silent_conversations(client, make_user, auth_header,
                                                             sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    replied_id = start_conversation(client, headers)
    silent_id = start_conversation(client, headers, contact=SECOND_CONTACT, name='Priya Nguyen')
    owner_replies(client)

    rows = client.get(f'{FOLLOWUPS_URL}?scope=all', headers=headers)
    assert rows.status_code == 200, rows.text
    by_id = {row['id']: row for row in rows.json()}
    assert set(by_id) == {replied_id, silent_id}
    assert by_id[replied_id]['reply_count'] == 1
    assert by_id[silent_id]['reply_count'] == 0


def test_followup_exports_match_categories_and_include_full_details(
    client, make_user, auth_header, session, sent_sms,
):
    broker = make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    contacts = [CONTACT, SECOND_CONTACT, '+13125848530', '+13125848531']
    names = ['Other Reply', 'Positive Lead', 'Opted Out', 'Silent Owner']
    ids = [start_conversation(client, headers, contact=contact, name=name,
                              property_address=f'{index} Export Ave, Austin, TX')
           for index, (contact, name) in enumerate(zip(contacts, names), start=1)]
    for contact in contacts[:3]:
        owner_replies(client, f'Reply from {contact}', contact)

    positive = session.get(Conversation, ids[1])
    positive.lead_status = 'interested'
    opted_out = session.get(Conversation, ids[2])
    opted_out.lead_status = 'dnc'
    opted_out.dnc_alert = True
    session.add(Lead(
        user_id=broker.id,
        owner_name='Positive Lead',
        phone=contacts[1],
        property_address='2 Export Ave, Austin, TX',
        area='Austin',
        conversation_id=ids[1],
        signals='high_equity',
        outreach_reason='High equity owner',
        details=json.dumps({'beds': 3, 'emails': ['owner@example.test']}),
        score=82,
    ))
    session.add(Booking(
        user_id=broker.id,
        phone=contacts[1],
        name='Positive Lead',
        title='Property consultation',
        location_address='2 Export Ave, Austin, TX',
        start_at=datetime.utcnow() + timedelta(days=1),
        end_at=datetime.utcnow() + timedelta(days=1, minutes=30),
    ))
    session.commit()

    expected = {
        'replied': {'Other Reply'},
        'leads': {'Positive Lead'},
        'opt_out': {'Opted Out'},
        'all': set(names),
    }
    for category, expected_names in expected.items():
        response = client.get(
            f'{FOLLOWUPS_URL}/export', headers=headers,
            params={'category': category, 'format': 'csv'},
        )
        assert response.status_code == 200, response.text
        exported = list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        assert {row['Owner Name'] for row in exported} == expected_names

    response = client.get(
        f'{FOLLOWUPS_URL}/export', headers=headers,
        params={'category': 'leads', 'format': 'xlsx'},
    )
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content), read_only=True)
    assert workbook.sheetnames == [
        'Conversations', 'Properties', 'Property Details', 'Messages', 'Appointments',
    ]
    assert len(list(workbook['Conversations'].iter_rows(values_only=True))) == 2
    assert len(list(workbook['Properties'].iter_rows(values_only=True))) == 2
    details = list(workbook['Property Details'].iter_rows(values_only=True))
    assert ('beds', '3') in {(row[2], row[3]) for row in details[1:]}
    messages = list(workbook['Messages'].iter_rows(values_only=True))
    assert any(row[3] == 'inbound' and 'Reply from' in row[7] for row in messages[1:])
    assert len(list(workbook['Appointments'].iter_rows(values_only=True))) == 2


def test_agent_all_scope_only_includes_assigned_conversations(
        client, make_user, auth_header, session, sent_sms):
    broker = make_user(BROKER_EMAIL, role='broker')
    agent = make_user('agent@linchpinglobal.net', role='agent')
    broker_headers = auth_header(BROKER_EMAIL)
    assigned_id = start_conversation(client, broker_headers)
    unassigned_id = start_conversation(
        client, broker_headers, contact=SECOND_CONTACT, name='Priya Nguyen')
    session.add_all([
        Lead(
            user_id=broker.id,
            owner_name='Marcus Webb',
            phone=CONTACT,
            property_address='4517 W Adams St, Austin, TX',
            conversation_id=assigned_id,
            assigned_agent_id=agent.id,
        ),
        Lead(
            user_id=broker.id,
            owner_name='Priya Nguyen',
            phone=SECOND_CONTACT,
            property_address='90 Lake Ave, Austin, TX',
            conversation_id=unassigned_id,
        ),
    ])
    session.commit()

    agent_headers = auth_header('agent@linchpinglobal.net')
    assert client.get(FOLLOWUPS_URL, headers=agent_headers).json() == []
    rows = client.get(f'{FOLLOWUPS_URL}?scope=all', headers=agent_headers)

    assert rows.status_code == 200, rows.text
    assert [row['id'] for row in rows.json()] == [assigned_id]


def test_followups_reject_unknown_scope(client, make_user, auth_header):
    make_user(BROKER_EMAIL, role='broker')
    response = client.get(f'{FOLLOWUPS_URL}?scope=unknown', headers=auth_header(BROKER_EMAIL))
    assert response.status_code == 400


def test_a_broker_never_sees_another_brokerages_followups(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    make_user(OTHER_EMAIL, role='broker', brokerage_id='brokerage-2', brokerage_name='Other Group')
    start_conversation(client, auth_header(BROKER_EMAIL))
    owner_replies(client)

    assert client.get(FOLLOWUPS_URL, headers=auth_header(OTHER_EMAIL)).json() == []


def test_followups_are_ordered_by_the_most_recent_reply(client, make_user, auth_header, session,
                                                        sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    first_id = start_conversation(client, headers)
    second_id = start_conversation(client, headers, contact=SECOND_CONTACT, name='Priya Nguyen')
    owner_replies(client)
    owner_replies(client, 'Send me the estimate', SECOND_CONTACT)

    # The webhook stamps both replies within the same second, so make the gap explicit.
    reply = (session.query(Message)
             .filter(Message.conversation_id == second_id, Message.direction == 'inbound')
             .one())
    reply.created_at = datetime.utcnow() + timedelta(minutes=5)
    session.commit()

    rows = client.get(FOLLOWUPS_URL, headers=headers).json()
    assert [row['id'] for row in rows] == [second_id, first_id]


def test_the_reason_names_an_unanswered_reply(client, make_user, auth_header, sent_sms):
    """Bobbie stepped back and the owner spoke last: the assignee owes a reply."""
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    client.post(f'{SMS_URL}/{conversation_id}/handover?to=broker', headers=headers)
    owner_replies(client)

    row = client.get(f'{FOLLOWUPS_URL}/{conversation_id}', headers=headers).json()
    assert row['awaiting_broker_reply'] is True
    assert row['reason'] == 'reply_needed'
    assert row['reason_label'] == 'Reply needs an answer'


def test_a_quiet_thread_reports_the_days_of_silence(client, make_user, auth_header, session,
                                                    sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client, 'Not right now, thanks')
    # Bobbie answers, the owner goes quiet, and two days pass.
    conversation = session.query(Conversation).filter(Conversation.id == conversation_id).one()
    service.update_lead_progress(session, conversation, lead_status='processing', dnc_alert=False)
    client.post(f'{SMS_URL}/{conversation_id}/messages', json={'text': 'No problem at all.'},
                headers=headers)
    for message in session.query(Message).filter(Message.conversation_id == conversation_id):
        message.created_at = datetime.utcnow() - timedelta(days=3)
    session.commit()

    row = client.get(f'{FOLLOWUPS_URL}/{conversation_id}', headers=headers).json()
    assert row['reason'] == 'no_response'
    assert row['waiting_days'] == 3
    assert row['reason_label'] == 'No response · 3 days'


# --------------------------------------------------------------------------
# Decisions
# --------------------------------------------------------------------------

def test_accepting_and_declining_a_lead_round_trips(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    accepted = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/state',
                           json={'state': 'accepted'}, headers=headers)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()['followup_state'] == 'accepted'

    declined = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/state',
                           json={'state': 'declined'}, headers=headers)
    assert declined.json()['followup_state'] == 'declined'

    # A decision is a note on the outcome; it never moves the thread off Bobbie.
    assert declined.json()['handled_by'] == 'bobbie'
    assert client.get(f'{FOLLOWUPS_URL}?state=declined', headers=headers).json()[0]['id'] == conversation_id
    assert client.get(f'{FOLLOWUPS_URL}?state=pending', headers=headers).json() == []


def test_an_unknown_decision_is_rejected(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    assert client.post(f'{FOLLOWUPS_URL}/{conversation_id}/state',
                       json={'state': 'maybe'}, headers=headers).status_code == 422
    assert client.get(f'{FOLLOWUPS_URL}?state=maybe', headers=headers).status_code == 400


def test_a_manual_status_override_is_not_merged(client, make_user, auth_header, sent_sms):
    """The person reading the thread outranks the classifier, in either direction."""
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client, 'I might sell at the right price.')
    assert client.get(f'{FOLLOWUPS_URL}/{conversation_id}', headers=headers).json()['lead_status'] == 'interested'

    response = client.patch(f'{FOLLOWUPS_URL}/{conversation_id}',
                            json={'lead_status': 'want_more_info'}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()['lead_status'] == 'want_more_info'


def test_marking_do_not_contact_stops_autopilot(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    body = client.patch(f'{FOLLOWUPS_URL}/{conversation_id}',
                        json={'lead_status': 'dnc'}, headers=headers).json()
    assert body['dnc_alert'] is True
    assert body['ai_enabled'] is False
    assert body['handled_by'] == 'broker'
    assert body['reason'] == 'opted_out'


def test_manual_status_change_clears_stale_opt_out_reason(
        client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    client.patch(f'{FOLLOWUPS_URL}/{conversation_id}',
                 json={'lead_status': 'dnc'}, headers=headers)
    body = client.patch(f'{FOLLOWUPS_URL}/{conversation_id}',
                        json={'lead_status': 'interested'}, headers=headers).json()

    assert body['lead_status'] == 'interested'
    assert body['dnc_alert'] is False
    assert body['reason'] == 'reply_needed'


def test_an_unknown_status_is_rejected(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    assert client.patch(f'{FOLLOWUPS_URL}/{conversation_id}',
                        json={'lead_status': 'hot'}, headers=headers).status_code == 422


def test_actions_on_another_brokerages_thread_are_not_found(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    make_user(OTHER_EMAIL, role='broker', brokerage_id='brokerage-2', brokerage_name='Other Group')
    conversation_id = start_conversation(client, auth_header(BROKER_EMAIL))
    owner_replies(client)

    intruder = auth_header(OTHER_EMAIL)
    assert client.get(f'{FOLLOWUPS_URL}/{conversation_id}', headers=intruder).status_code == 404
    assert client.post(f'{FOLLOWUPS_URL}/{conversation_id}/state',
                       json={'state': 'accepted'}, headers=intruder).status_code == 404


# --------------------------------------------------------------------------
# Scheduling
# --------------------------------------------------------------------------

def test_booking_an_appointment_texts_the_owner(client, make_user, auth_header, session, sent_sms):
    broker = make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    slots = client.get('/api/v1/sms/calendar/availability', headers=headers).json()['slots']
    assert slots, 'the broker should have open weekday slots'

    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/appointment',
                           json={'start_at': slots[0]['start_at'], 'end_at': slots[0]['end_at'],
                                 'title': 'Home value walkthrough',
                                 'address': APPOINTMENT_ADDRESS, 'notify': True},
                           headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['notified'] is True
    assert body['note'] is None
    assert body['followup']['meeting_booked'] is True
    assert body['followup']['reason'] == 'appointment_booked'

    booking = session.query(Booking).one()
    assert booking.user_id == broker.id
    assert booking.phone == CONTACT
    assert booking.title == 'Home value walkthrough'
    assert booking.location_address == APPOINTMENT_ADDRESS
    # The owner was told, and Bobbie must not answer this confirmation.
    assert sent_sms[-1]['to'] == CONTACT
    assert 'confirmed' in sent_sms[-1]['text']
    assert sent_sms[-1]['suppress_auto_reply'] is True
    # A person booked it, so the owner is told they are meeting that person, and
    # the thread records it as theirs rather than as Bobbie's.
    assert 'meeting with Test User is confirmed' in sent_sms[-1]['text']
    assert f'Address: {APPOINTMENT_ADDRESS}' in sent_sms[-1]['text']
    assert 'google.com/maps/search/' in sent_sms[-1]['text']
    assert 'Join here:' not in sent_sms[-1]['text']
    assert 'Bobbie' not in sent_sms[-1]['text']
    assert sent_sms[-1]['simulation_event_type'] == 'broker.booking'
    # Greeted by first name, as the initial outreach does.
    assert sent_sms[-1]['text'].startswith('Thanks, Marcus.')


def test_a_taken_slot_is_refused(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    slot = client.get('/api/v1/sms/calendar/availability', headers=headers).json()['slots'][0]
    booking = {'start_at': slot['start_at'], 'end_at': slot['end_at'],
               'address': APPOINTMENT_ADDRESS, 'notify': False}
    assert client.post(f'{FOLLOWUPS_URL}/{conversation_id}/appointment', json=booking,
                       headers=headers).status_code == 200
    assert client.post(f'{FOLLOWUPS_URL}/{conversation_id}/appointment', json=booking,
                       headers=headers).status_code == 409


def test_manual_appointment_requires_a_complete_street_address(
        client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)
    slot = client.get('/api/v1/sms/calendar/availability', headers=headers).json()['slots'][0]

    response = client.post(
        f'{FOLLOWUPS_URL}/{conversation_id}/appointment',
        json={
            'start_at': slot['start_at'],
            'end_at': slot['end_at'],
            'address': 'Chicago',
            'notify': False,
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert 'complete street address' in response.json()['detail']


def test_an_opted_out_owner_cannot_be_booked(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)
    slot = client.get('/api/v1/sms/calendar/availability', headers=headers).json()['slots'][0]
    client.patch(f'{FOLLOWUPS_URL}/{conversation_id}', json={'lead_status': 'dnc'}, headers=headers)

    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/appointment',
                           json={'start_at': slot['start_at'], 'end_at': slot['end_at'],
                                 'address': APPOINTMENT_ADDRESS, 'notify': True},
                           headers=headers)
    assert response.status_code == 409
    assert 'opted out' in response.json()['detail']


@pytest.mark.parametrize('saved_zone, sent_zone, expected', [
    ('Asia/Karachi', None, 'Asia/Karachi'),           # the zone saved at login
    ('Asia/Karachi', 'America/Denver', 'America/Denver'),  # the dialog's zone wins
])
def test_owner_confirmation_uses_the_bookers_timezone(client, make_user, auth_header, session, sent_sms,
                                                      saved_zone, sent_zone, expected):
    make_user(BROKER_EMAIL, role='broker')
    session.query(User).filter(User.email == BROKER_EMAIL).update({'timezone': saved_zone})
    session.commit()
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)
    start = (datetime.utcnow() + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)

    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/appointment',
                           json={'start_at': start.isoformat() + 'Z',
                                 'end_at': (start + timedelta(minutes=30)).isoformat() + 'Z',
                                 'address': APPOINTMENT_ADDRESS, 'notify': True, 'timezone': sent_zone},
                           headers=headers)
    assert response.status_code == 200, response.text

    local = start.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(expected))
    text = sent_sms[-1]['text']
    assert f"{local.strftime('%I:%M %p')}–" in text
    assert expected in text


def test_a_failed_confirmation_still_reports_the_booking(client, make_user, auth_header, session,
                                                         monkeypatch, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)
    slot = client.get('/api/v1/sms/calendar/availability', headers=headers).json()['slots'][0]

    def refuse(*args, **kwargs):
        raise service.SmsDeliveryError('carrier rejected')

    monkeypatch.setattr('app.routes.followups.service.send_and_store_message', refuse)
    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/appointment',
                           json={'start_at': slot['start_at'], 'end_at': slot['end_at'],
                                 'address': APPOINTMENT_ADDRESS, 'notify': True},
                           headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()['notified'] is False
    assert 'carrier rejected' in response.json()['note']
    # The meeting is real even though the text is not.
    assert session.query(Booking).count() == 1
    assert response.json()['followup']['meeting_booked'] is True


# --------------------------------------------------------------------------
# Reply suggestions
# --------------------------------------------------------------------------

def test_reply_suggestions_are_drafted_from_the_thread_history(
        client, make_user, auth_header, sent_sms, monkeypatch):
    seen = {}

    def fake_completion(messages, **options):
        seen['messages'] = messages
        return {'content': '```json\n{"suggestions": ["Happy to run the numbers for you."]}\n```'}

    monkeypatch.setattr('app.sms.reply_suggest.ai_client.is_configured', lambda: True)
    monkeypatch.setattr('app.sms.reply_suggest.ai_client.completion', fake_completion)

    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/reply-suggestions', headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['source'] == 'ai'
    assert body['suggestions'] == ['Happy to run the numbers for you.']
    # The owner's latest message is what the drafts must answer.
    assert 'depends what my place is worth' in seen['messages'][1]['content']
    # Suggesting never sends anything.
    assert len(sent_sms) == 1


def test_reply_suggestions_see_the_property_details_behind_the_thread(
        client, make_user, auth_header, session, sent_sms, monkeypatch):
    """An owner asking about their own house should get the imported value back."""
    import json

    from app.models import Lead

    seen = {}

    def fake_completion(messages, **options):
        seen['messages'] = messages
        return {'content': '{"suggestions": ["It shows 3 beds and 2 baths."]}'}

    monkeypatch.setattr('app.sms.reply_suggest.ai_client.is_configured', lambda: True)
    monkeypatch.setattr('app.sms.reply_suggest.ai_client.completion', fake_completion)

    user = make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    session.add(Lead(user_id=user.id, owner_name='Marcus Webb', phone=CONTACT,
                     property_address='4517 W Adams St, Austin, TX',
                     signals='expired,pre_foreclosure',
                     details=json.dumps({'Bedrooms': 3, 'Bathrooms': 2, 'Year Built': 1962}),
                     conversation_id=conversation_id))
    session.commit()
    owner_replies(client, text='How many bedrooms do you have on file for it?')

    body = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/reply-suggestions', headers=headers).json()
    assert body['source'] == 'ai'
    prompt = seen['messages'][1]['content']
    assert '"Bedrooms": 3' in prompt
    assert '"Year Built": 1962' in prompt
    # Visible to the model, but marked as something a draft must not raise.
    assert '"sensitive_signals": ["Pre-Foreclosure"]' in prompt


def test_reply_suggestions_fall_back_to_templates_when_ai_is_down(
        client, make_user, auth_header, sent_sms, monkeypatch):
    from app.ai import client as ai_client

    def boom(messages, **options):
        raise ai_client.AiUnavailableError('AI provider unreachable')

    monkeypatch.setattr('app.sms.reply_suggest.ai_client.is_configured', lambda: True)
    monkeypatch.setattr('app.sms.reply_suggest.ai_client.completion', boom)

    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)

    body = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/reply-suggestions', headers=headers).json()
    assert body['source'] == 'template'
    assert body['suggestions']
    # The owner asked about value, so the templates should speak to price.
    assert any('price' in text.lower() for text in body['suggestions'])
    assert 'could not be reached' in body['note']


def test_reply_suggestions_for_another_brokerages_thread_are_not_found(
        client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    make_user(OTHER_EMAIL, role='broker', brokerage_id='brokerage-2', brokerage_name='Other Group')
    conversation_id = start_conversation(client, auth_header(BROKER_EMAIL))
    owner_replies(client)

    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/reply-suggestions',
                           headers=auth_header(OTHER_EMAIL))
    assert response.status_code == 404


def test_no_reply_suggestions_for_an_opted_out_owner(client, make_user, auth_header, sent_sms):
    make_user(BROKER_EMAIL, role='broker')
    headers = auth_header(BROKER_EMAIL)
    conversation_id = start_conversation(client, headers)
    owner_replies(client)
    client.patch(f'{FOLLOWUPS_URL}/{conversation_id}', json={'lead_status': 'dnc'}, headers=headers)

    response = client.post(f'{FOLLOWUPS_URL}/{conversation_id}/reply-suggestions', headers=headers)
    assert response.status_code == 409


def test_sql_thread_summaries_match_reading_every_message(make_user, session):
    """The card summary computed in SQL equals the one built from the full history."""
    from datetime import datetime, timedelta

    from app.models import Conversation, Message
    from app.routes import followups as followups_route

    owner = make_user('summary-owner@example.test', role='broker')
    busy = Conversation(contact='+13125550170', user_id=owner.id)
    quiet = Conversation(contact='+13125550171', user_id=owner.id)
    silent = Conversation(contact='+13125550172', user_id=owner.id)
    session.add_all([busy, quiet, silent])
    session.flush()
    at = datetime(2026, 10, 1, 9, 0, 0)
    session.add_all([
        Message(conversation_id=busy.id, direction='outbound', text='hello', status='delivered', created_at=at),
        Message(conversation_id=busy.id, direction='inbound', text='who is this', created_at=at + timedelta(minutes=3)),
        # Same timestamp: the later id wins, as in ORDER BY created_at, id.
        Message(conversation_id=busy.id, direction='outbound', text='reply A', status='failed',
                failure_reason='carrier rejected', created_at=at + timedelta(minutes=5)),
        Message(conversation_id=busy.id, direction='outbound', text='reply B', status='sent',
                created_at=at + timedelta(minutes=5)),
        Message(conversation_id=busy.id, direction='inbound', text='ok thanks', created_at=at + timedelta(minutes=9)),
        Message(conversation_id=quiet.id, direction='outbound', text='first touch', status='queued', created_at=at),
    ])
    session.commit()

    ids = [busy.id, quiet.id, silent.id]
    in_sql = followups_route._thread_summaries(session, ids)
    for conversation_id in ids:
        history = (session.query(Message).filter(Message.conversation_id == conversation_id)
                   .order_by(Message.created_at, Message.id).all())
        expected = followups_route._summary_from_messages(history)
        assert in_sql.get(conversation_id, followups_route._NO_MESSAGES) == expected

    assert in_sql[busy.id].latest_outbound_status == 'sent'
    assert in_sql[busy.id].reply_count == 2
    assert silent.id not in in_sql
