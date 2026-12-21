"""Named contact lists: imported from any file, kept out of the pool, campaigns and AI replies."""

import csv
import io
import json

import pytest
from openpyxl import Workbook

from app.leads import campaign as campaign_service
from app.leads import contact_lists
from app.models import Conversation, Lead, User
from app.sms import outbound_worker
from app.sms import service as sms_service

EMAIL = 'lists.broker@linchpinglobal.net'
LEADS = '/api/v1/leads'
HEADERS = ['First Name', 'Last Name', 'Phone', 'Email', 'Property Address', 'City', 'Outreach Reason',
           'Client Type', 'Viewed Listing', 'Briefing', 'LP Lead ID']
CONDO = '1750 N Clybourn Avenue Unit 402, Chicago, IL, 60614'
ROWS = [
    ['Jake', 'White', '+13125550142', 'jake@example.com', '', 'Chicago', 'Viewed a home', 'Buyer', CONDO, 'Wants a condo.', 'a1'],
    ['Bea', 'Stone', '+13125550143', '', '', 'Chicago', 'Viewed a home', 'Pending', CONDO, '', 'a2'],
    ['Emma', 'Mail', '', 'emma@example.com', '', '', '', 'Renter', '', '', 'a3'],
    ['Sam', 'Oak', '+13125550145', '', '12 Oak St, Joliet, IL, 60435', 'Joliet', '', 'Seller', '', '', 'a4'],
    ['No', 'Contact', '', '', '', 'Chicago', '', 'Other', '', '', 'a5'],
]


def csv_file(rows, headers=HEADERS):
    out = io.StringIO()
    csv.writer(out).writerows([headers, *rows])
    return ('leads.csv', out.getvalue().encode())


def xlsx_file(rows):
    book, out = Workbook(), io.BytesIO()
    for row in [HEADERS, *rows]:
        book.active.append(row)
    book.save(out)
    return ('leads.xlsx', out.getvalue())


@pytest.fixture
def broker(make_user, auth_header):
    make_user(EMAIL, role='hob')
    return auth_header(EMAIL)


def import_to(client, headers, file, list_name='SpaceMatch', **data):
    return client.post(f'{LEADS}/import', headers=headers, files={'file': file},
                       data={'list_name': list_name, **data})


def pool(client, headers, **params):
    return client.get(LEADS, headers=headers, params=params).json()


def listed(client, headers, name='SpaceMatch'):
    leads = client.get(f'{LEADS}/contact-list', headers=headers, params={'name': name}).json()['leads']
    return {lead['owner_name']: lead for lead in leads}


@pytest.mark.parametrize('make_file', [csv_file, xlsx_file])
def test_every_reachable_lead_is_listed_and_none_reach_the_pool(client, broker, make_file):
    result = import_to(client, broker, make_file(ROWS)).json()
    assert (result['created'], result['updated'], result['list_name']) == (4, 0, 'SpaceMatch')
    assert len(result['warnings']) == 1

    leads = listed(client, broker)
    assert set(leads) == {'Jake White', 'Bea Stone', 'Emma Mail', 'Sam Oak'}
    jake = leads['Jake White']
    assert (jake['client_type'], jake['email'], jake['viewed_listing'], jake['briefing']) == (
        'Buyer', 'jake@example.com', CONDO, 'Wants a condo.')
    assert leads['Emma Mail']['phone'] is None

    body = pool(client, broker)
    assert body['leads'] == [] and body['facets']['total'] == 0
    assert body['unreachable']['total'] == 0
    assert body['contact_lists'] == [{'name': 'SpaceMatch', 'count': 4}]
    assert pool(client, broker, stage='no_address')['leads'] == []
    overview = client.get('/api/v1/team/overview', headers=broker)
    assert overview.json()['total_leads'] == 0


def test_importing_again_updates_instead_of_duplicating(client, broker, session):
    import_to(client, broker, csv_file(ROWS))
    lead = session.query(Lead).filter(Lead.owner_name == 'Bea Stone').one()
    lead.dnc = True
    session.commit()

    changed = [ROWS[1][:7] + ['Buyer', CONDO, 'Now a buyer.', 'a2']]
    result = import_to(client, broker, csv_file(changed), list_name=' spacematch ').json()
    assert (result['created'], result['updated'], result['list_name']) == (0, 1, 'SpaceMatch')
    bea = listed(client, broker)['Bea Stone']
    assert (bea['client_type'], bea['briefing'], bea['dnc']) == ('Buyer', 'Now a buyer.', True)


def test_any_source_can_have_its_own_list(client, broker):
    import_to(client, broker, csv_file(ROWS))
    other = csv_file([['Zed Fair', 'zed@example.com', 'Buyer']], ['Name', 'Email', 'Lead Type'])
    assert import_to(client, broker, other, list_name='Open house 50%_off').json()['created'] == 1
    assert listed(client, broker, 'Open house 50%_off')['Zed Fair']['client_type'] == 'Buyer'
    assert len(listed(client, broker)) == 4
    assert import_to(client, broker, other, list_name='x' * 46).status_code == 400


@pytest.mark.parametrize('header', ['Inquiry Source', 'Lead Source', 'Source'])
def test_the_source_column_is_shown_whatever_it_is_called(client, broker, header):
    import_to(client, broker, csv_file([['Zed', 'zed@example.com', 'Zillow']], ['Name', 'Email', header]))
    lead = listed(client, broker)['Zed']
    assert lead['inquiry_source'] == 'Zillow'
    assert client.get(f"{LEADS}/{lead['id']}", headers=broker).json()['signals'] == []


def test_preview_recognises_an_export_and_the_broker_can_overrule_it(client, broker):
    def preview(**data):
        return client.post(f'{LEADS}/preview', headers=broker, data=data).json()

    first = client.post(f'{LEADS}/preview', headers=broker, files={'file': csv_file(ROWS)}).json()
    assert first['contact_list'] is True and first['importable'] == 4
    as_pool = preview(token=first['token'], contact_list='false', mapping=json.dumps({'property_address': 'Property Address'}))
    assert as_pool['contact_list'] is False and as_pool['importable'] == 3
    vendor = csv_file([['Ann', '+13125550150', '1 Elm St, Austin, TX 78702']], ['Name', 'Phone', 'Property Address'])
    assert client.post(f'{LEADS}/preview', headers=broker, files={'file': vendor}).json()['contact_list'] is False


def test_a_listed_lead_does_not_block_the_same_property_in_the_pool(client, broker):
    import_to(client, broker, csv_file(ROWS))
    vendor = csv_file([['Sam Oak', '+13125550145', '12 Oak St, Joliet, IL, 60435']], ['Name', 'Phone', 'Property Address'])
    assert import_to(client, broker, vendor, list_name='').json()['created'] == 1
    assert pool(client, broker)['facets']['total'] == 1


def test_a_campaign_reaches_listed_leads_and_leaves_the_ai_off(client, broker, session, monkeypatch):
    sent = []
    monkeypatch.setattr(sms_service, 'send_sms', lambda payload: sent.append(payload) or {'data': {'id': f'm{len(sent)}'}})
    import_to(client, broker, csv_file(ROWS))
    leads = listed(client, broker)
    # Opening a chat without writing must not keep the lead out.
    client.post(f"{LEADS}/contact-list/{leads['Jake White']['id']}/chat", headers=broker)
    assert listed(client, broker)['Jake White']['conversation_id'] is None

    owner = session.query(User).filter(User.email == EMAIL).one()
    campaign, left_out = campaign_service.create_draft(session, owner, [lead['id'] for lead in leads.values()])
    assert [row['owner_name'] for row in left_out] == ['Emma Mail']
    # Buyers have no address, so the opening message must not mention one.
    assert '{{address}}' not in campaign.message_template
    page = campaign_service.preview(session, owner, campaign)
    assert {row['owner_name'] for row in page['recipients']} == {'Jake White', 'Bea Stone', 'Sam Oak'}

    campaign.message_template = 'Hi {{first_name}}, about {{address}}'
    session.commit()
    page = campaign_service.preview(session, owner, campaign)
    assert [row['owner_name'] for row in page['recipients']] == ['Sam Oak']
    assert 'Reword' in page['skipped'][0]['reason']

    campaign.message_template = 'Hi {{first_name}}'
    campaign.followup_enabled = True
    campaign.followup_delay_hours = 1
    session.commit()
    campaign_service.send(session, owner, campaign)
    while outbound_worker.process_submission_once('test'):
        pass
    assert sorted(item['text'] for item in sent) == ['Hi Bea', 'Hi Jake', 'Hi Sam']
    session.expire_all()
    threads = session.query(Conversation).all()
    assert len(threads) == 3
    assert {(row.ai_enabled, row.handled_by, row.next_followup_at) for row in threads} == {(False, 'broker', None)}

    # The campaign holds them now, and a second one cannot text them.
    assert set(listed(client, broker)) == {'Emma Mail'}
    with pytest.raises(ValueError, match='Already has a chat'):
        campaign_service.create_draft(session, owner, [leads['Jake White']['id']])


def test_a_draft_takes_leads_off_their_list_until_it_is_discarded(client, broker, session):
    import_to(client, broker, csv_file([ROWS[0]]))
    jake = listed(client, broker)['Jake White']['id']
    draft = client.post('/api/v1/campaigns/draft', headers=broker, json={'lead_ids': [jake]}).json()['campaign']
    assert listed(client, broker) == {}
    # The list itself stays, and importing the file again does not free the lead.
    assert import_to(client, broker, csv_file([ROWS[0]])).json()['created'] == 0
    assert pool(client, broker)['contact_lists'] == [{'name': 'SpaceMatch', 'count': 0}]

    assert client.delete(f"/api/v1/campaigns/{draft['id']}", headers=broker).status_code < 300
    assert set(listed(client, broker)) == {'Jake White'}
    assert pool(client, broker)['contact_lists'] == [{'name': 'SpaceMatch', 'count': 1}]


def test_a_campaign_shows_and_filters_client_types(client, broker, session):
    import_to(client, broker, csv_file(ROWS))
    leads = listed(client, broker)
    # A corrected type counts, not the one in the file.
    client.patch(f"{LEADS}/contact-list/{leads['Bea Stone']['id']}", headers=broker, json={'client_type': 'Buyer'})
    owner = session.query(User).filter(User.email == EMAIL).one()
    campaign, _ = campaign_service.create_draft(session, owner, [lead['id'] for lead in leads.values()])
    url = f'/api/v1/campaigns/{campaign.id}'

    preview = client.get(url, headers=broker).json()['preview']
    assert preview['client_types'] == ['Buyer', 'Seller']
    assert {row['owner_name']: row['client_type'] for row in preview['recipients']} == {
        'Jake White': 'Buyer', 'Bea Stone': 'Buyer', 'Sam Oak': 'Seller'}
    # Types are not signals: reasons are still grouped by real signals only.
    assert preview['signal_options'] == []

    def shown(**params):
        page = client.get(url, headers=broker, params=params).json()['preview']
        assert page['client_types'] == ['Buyer', 'Seller']
        return {row['owner_name'] for row in page['recipients']}

    assert shown(client_type='Buyer') == {'Jake White', 'Bea Stone'}
    assert shown(client_type='Seller') == {'Sam Oak'}
    assert shown(client_type='Pending') == set()

    # "Select all filtered" acts on that type only.
    removed = client.post(f'{url}/recipients/remove', headers=broker, json={
        'selection': {'mode': 'filtered', 'filters': {'client_type': 'Buyer'}}}).json()
    assert removed['result']['removed_contacts'] == 2
    assert [row['owner_name'] for row in removed['campaign']['preview']['recipients']] == ['Sam Oak']


def test_ai_never_answers_a_listed_lead(client, broker, session, monkeypatch):
    monkeypatch.setattr(sms_service, 'send_and_store_message',
                        lambda *args, **kwargs: pytest.fail('the AI replied'))
    import_to(client, broker, csv_file(ROWS))
    owner = session.query(User).filter(User.email == EMAIL).one()
    thread = Conversation(contact='+13125550142', user_id=owner.id, name='Jake', ai_enabled=True, handled_by='bobbie')
    session.add(thread)
    session.commit()

    sms_service.process_ai_reply(thread.id, 'Is the condo still available?')
    session.refresh(thread)
    assert (thread.ai_enabled, thread.handled_by) == (False, 'broker')

    url = f'/api/v1/sms/conversations/{thread.id}'
    assert client.post(f'{url}/handover', headers=broker, params={'to': 'bobbie'}).status_code == 409
    assert client.patch(url, headers=broker, json={'ai_enabled': True}).status_code == 409
    assert client.patch(url, headers=broker, json={'ai_enabled': False}).status_code == 200


def test_ai_stays_available_for_a_pool_lead_who_is_also_listed(client, broker, session):
    import_to(client, broker, csv_file(ROWS))
    owner = session.query(User).filter(User.email == EMAIL).one()
    assert contact_lists.is_direct_contact(session, '+13125550145', owner)
    thread = Conversation(contact='+13125550145', user_id=owner.id)
    session.add(thread)
    session.flush()
    session.add(Lead(user_id=owner.id, phone='+13125550145', property_address='12 Oak St', conversation_id=thread.id))
    session.commit()
    assert not contact_lists.is_direct_contact(session, '+13125550145', owner)


def test_lists_are_private_to_the_brokerage(client, broker, make_user, auth_header):
    import_to(client, broker, csv_file(ROWS))
    make_user('other.lists@linchpinglobal.net', role='broker', brokerage_id='brokerage-2')
    other = auth_header('other.lists@linchpinglobal.net')
    assert listed(client, other) == {}
    assert pool(client, other)['contact_lists'] == []


def test_a_chat_is_opened_without_sending_and_keeps_the_ai_off(client, broker, session, monkeypatch):
    sent = []
    monkeypatch.setattr(sms_service, 'send_sms', lambda payload: sent.append(payload) or {'data': {'id': 'm1'}})
    import_to(client, broker, csv_file(ROWS))
    jake = listed(client, broker)['Jake White']
    url = f"{LEADS}/contact-list/{jake['id']}/chat"
    thread_id = client.post(url, headers=broker).json()['conversation_id']
    assert client.post(url, headers=broker).json()['conversation_id'] == thread_id
    assert sent == []
    thread = session.get(Conversation, thread_id)
    assert (thread.ai_enabled, thread.handled_by) == (False, 'broker')

    messages = f'/api/v1/sms/conversations/{thread_id}/messages'
    assert client.post(messages, headers=broker, json={'text': 'Hi Jake'}).status_code == 200
    assert [item['text'] for item in sent] == ['Hi Jake']
    session.refresh(thread)
    assert thread.next_followup_at is None

    # Having a thread must not make a listed lead look like a pool lead.
    owner = session.query(User).filter(User.email == EMAIL).one()
    assert contact_lists.is_direct_contact(session, '+13125550142', owner)
    assert client.post(f'/api/v1/sms/conversations/{thread_id}/handover', headers=broker, params={'to': 'bobbie'}).status_code == 409
    assert client.get(f"{LEADS}/{jake['id']}", headers=broker).json()['stage'] == 'direct_contact'
    assert listed(client, broker)['Jake White']['conversation_id'] == thread_id


def test_a_chat_needs_a_phone_and_permission(client, broker, session):
    import_to(client, broker, csv_file(ROWS))
    leads = listed(client, broker)
    assert client.post(f"{LEADS}/contact-list/{leads['Emma Mail']['id']}/chat", headers=broker).status_code == 409
    session.get(Lead, leads['Sam Oak']['id']).dnc = True
    session.commit()
    assert client.post(f"{LEADS}/contact-list/{leads['Sam Oak']['id']}/chat", headers=broker).status_code == 409
    assert session.query(Conversation).count() == 0


@pytest.mark.parametrize('external_id', ['a1', ''])
def test_corrections_survive_importing_the_file_again(client, broker, external_id):
    file = csv_file([ROWS[0][:-1] + [external_id]])
    import_to(client, broker, file)
    lead_id = listed(client, broker)['Jake White']['id']
    changes = {'owner_name': 'Jacob White', 'phone': '(312) 555-0199', 'email': 'jacob@example.com',
               'client_type': 'Seller', 'briefing': 'Call after 5.'}
    saved = client.patch(f'{LEADS}/contact-list/{lead_id}', headers=broker, json=changes)
    assert saved.status_code == 200, saved.text
    expected = {**changes, 'phone': '+13125550199'}
    assert {key: saved.json()[key] for key in expected} == expected

    again = import_to(client, broker, file).json()
    assert (again['created'], again['updated']) == (0, 1)
    leads = listed(client, broker)
    assert list(leads) == ['Jacob White']
    assert {key: leads['Jacob White'][key] for key in expected} == expected
    detail = client.get(f'{LEADS}/{lead_id}', headers=broker).json()
    assert [row['phone'] for row in detail['phone_numbers']] == ['+13125550199']
    assert not {'_edits', '_file_identity'} & set(detail['details'])


def test_a_correction_must_leave_the_lead_reachable(client, broker, make_user, auth_header):
    import_to(client, broker, csv_file(ROWS))
    url = f"{LEADS}/contact-list/{listed(client, broker)['Emma Mail']['id']}"
    for change in ({'email': ''}, {'email': 'nope'}, {'phone': '12'}):
        assert client.patch(url, headers=broker, json=change).status_code == 400
    assert listed(client, broker)['Emma Mail']['email'] == 'emma@example.com'
    make_user('other.lists@linchpinglobal.net', role='broker', brokerage_id='brokerage-2')
    other = auth_header('other.lists@linchpinglobal.net')
    assert client.patch(url, headers=other, json={'owner_name': 'X'}).status_code == 404
    assert client.post(f'{url}/chat', headers=other).status_code == 404
