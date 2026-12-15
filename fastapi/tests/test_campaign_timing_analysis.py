"""Overall outreach timing: send-day buckets and reply crediting."""

from datetime import datetime

from app.leads import timing_analysis
from app.models import Campaign, Conversation, Message


def _thread(session, user, campaign, contact, status='new'):
    conversation = Conversation(user_id=user.id, contact=contact, lead_status=status)
    session.add(conversation)
    session.flush()
    return conversation


def _msg(session, conversation, direction, event_type, at, campaign=None, status='delivered'):
    session.add(Message(
        conversation_id=conversation.id, direction=direction, event_type=event_type,
        status=status, created_at=at, campaign_id=campaign.id if campaign else None, text='x',
    ))


def test_timing_buckets_credit_replies_to_the_send_they_answer(session, make_user, client, auth_header):
    owner = make_user('timing-owner@example.com', role='broker')
    outsider = make_user('timing-outsider@example.com', role='broker', brokerage_id='brokerage-2')
    campaign = Campaign(user_id=owner.id, name='Run', message_template='Hi', status='sent')
    other = Campaign(user_id=outsider.id, name='Other', message_template='Hi', status='sent')
    session.add_all([campaign, other])
    session.flush()

    # Mon 2026-06-01: initial, no reply. Wed 2026-06-10: follow-up, replied Thu (positive thread).
    a = _thread(session, owner, campaign, '+13125550001', status='interested')
    _msg(session, a, 'outbound', 'outreach.initial', datetime(2026, 6, 1, 15), campaign)
    _msg(session, a, 'outbound', 'ai.followup.1', datetime(2026, 6, 10, 15))
    _msg(session, a, 'inbound', 'message.received', datetime(2026, 6, 11, 15))
    _msg(session, a, 'inbound', 'message.received', datetime(2026, 6, 11, 16))  # second text: not double counted

    # Mon 2026-06-01: initial replied the same day.
    b = _thread(session, owner, campaign, '+13125550002')
    _msg(session, b, 'outbound', 'outreach.initial', datetime(2026, 6, 1, 15), campaign)
    _msg(session, b, 'inbound', 'message.received', datetime(2026, 6, 1, 18))

    # Failed sends are not outreach.
    c = _thread(session, owner, campaign, '+13125550003')
    _msg(session, c, 'outbound', 'outreach.initial', datetime(2026, 6, 2, 15), campaign, status='failed')

    # Another brokerage stays invisible.
    d = _thread(session, outsider, other, '+13125550004')
    _msg(session, d, 'outbound', 'outreach.initial', datetime(2026, 6, 2, 15), other)
    session.commit()

    result = timing_analysis.timing_patterns(session, owner, 'UTC')
    mon, tue, wed, thu = (result['weekdays'][i] for i in range(4))
    assert (mon['sent'], mon['initial'], mon['replied'], mon['positive']) == (2, 2, 1, 0)
    assert tue['sent'] == 0
    assert (wed['sent'], wed['followup'], wed['replied'], wed['positive']) == (1, 1, 1, 1)
    assert thu['replies_received'] == 1 and mon['replies_received'] == 1
    assert mon['reply_rate'] == 0.5
    week1, week2 = result['weeks_of_month'][0], result['weeks_of_month'][1]
    assert (week1['sent'], week1['replied']) == (2, 1)
    assert (week2['sent'], week2['replied'], week2['positive']) == (1, 1, 1)
    assert result['totals']['sent'] == 3 and result['totals']['replied'] == 2

    # Buckets follow the viewer's time zone, not UTC.
    shifted = timing_analysis.timing_patterns(session, owner, 'Asia/Tokyo')
    assert shifted['timezone'] == 'Asia/Tokyo'
    assert shifted['weekdays'][1]['sent'] == 2  # Mon 15:00 UTC is Tue 00:00 in Tokyo

    ranged = timing_analysis.timing_patterns(session, owner, 'UTC', date_from=datetime(2026, 6, 5).date())
    assert ranged['totals']['sent'] == 1

    response = client.get('/api/v1/campaigns/analysis/timing?tz=Not/AZone',
                          headers=auth_header('timing-owner@example.com'))
    assert response.status_code == 200, response.text
    assert response.json()['timezone'] == 'UTC'
    assert response.json()['totals']['sent'] == 3


def test_timing_splits_first_outreach_from_followups(session, make_user):
    owner = make_user('timing-kinds@example.com', role='broker')
    campaign = Campaign(user_id=owner.id, name='Run', message_template='Hi', status='sent')
    session.add(campaign)
    session.flush()
    # Initial Mon (no reply) -> follow-up Wed, replied (positive thread).
    a = _thread(session, owner, campaign, '+13125550011', status='interested')
    _msg(session, a, 'outbound', 'outreach.initial', datetime(2026, 6, 1, 15), campaign)
    _msg(session, a, 'outbound', 'ai.followup.1', datetime(2026, 6, 3, 15))
    _msg(session, a, 'inbound', 'message.received', datetime(2026, 6, 3, 16))
    # Initial Mon, replied straight away.
    b = _thread(session, owner, campaign, '+13125550012')
    _msg(session, b, 'outbound', 'outreach.initial', datetime(2026, 6, 1, 15), campaign)
    _msg(session, b, 'inbound', 'message.received', datetime(2026, 6, 1, 16))
    session.commit()

    result = timing_analysis.timing_patterns(session, owner, 'UTC')
    initial, followup = result['by_kind']['initial'], result['by_kind']['followup']
    assert (initial['totals']['sent'], initial['totals']['replied'], initial['totals']['positive']) == (2, 1, 0)
    assert initial['weekdays'][0]['reply_rate'] == 0.5
    assert initial['weekdays'][2]['sent'] == 0
    assert (followup['totals']['sent'], followup['totals']['replied'], followup['totals']['positive']) == (1, 1, 1)
    assert followup['weekdays'][2]['reply_rate'] == 1.0
    # The combined view still adds both up.
    assert (result['totals']['sent'], result['totals']['replied'], result['totals']['positive']) == (3, 2, 1)
