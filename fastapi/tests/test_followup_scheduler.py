from datetime import datetime, timedelta

from app.core.config import settings
from app.models import Campaign, Conversation, Lead, Message
from app.sms import service as sms_service
from app.sms import followup_scheduler


def _thread(session, make_user):
    user = make_user('followups@example.com', role='broker')
    campaign = Campaign(user_id=user.id, name='Silent owners', status='sent')
    session.add(campaign)
    session.commit()
    conversation = Conversation(
        contact='+13125550120', user_id=user.id, name='Ana',
        property_address='950 Edgar Dr Apt 4, Charleston, IL 61920',
        campaign_id=campaign.id, ai_enabled=True, handled_by='bobbie',
        lead_status='processing', queue_status='idle',
    )
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return conversation


def test_three_followups_then_marks_no_response_dead(session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    start = datetime(2026, 8, 25, 9, 0)
    sms = settings['sms']
    monkeypatch.setitem(sms, 'followup_enabled', True)
    monkeypatch.setitem(sms, 'followup_first_delay_hours', 48)
    monkeypatch.setitem(sms, 'followup_gap_hours', 72)
    monkeypatch.setitem(sms, 'followup_max_attempts', 3)
    monkeypatch.setattr(followup_scheduler.bobbie, 'generate_no_response_followup',
                        lambda _conversation, _history, attempt, maximum, agent_context=None:
                        f'Follow-up {attempt}/{maximum}' if agent_context is not None else None)

    def fake_send(db, thread, text, event_type, suppress_auto_reply=False):
        assert suppress_auto_reply is True
        message = Message(conversation_id=thread.id, direction='outbound', text=text,
                          event_type=event_type, created_at=start)
        db.add(message)
        db.commit()
        return message

    monkeypatch.setattr(followup_scheduler, 'send_and_store_message', fake_send)
    followup_scheduler.schedule_initial_followup(session, conversation, start)
    assert conversation.next_followup_at == start + timedelta(days=2)

    for attempt in range(1, 4):
        due = start + timedelta(days=2 + (attempt - 1) * 3)
        assert followup_scheduler.process_due_conversation(session, conversation.id, due) == 'sent'
        session.refresh(conversation)
        assert conversation.followup_attempt_count == attempt

    assert conversation.final_followup_sent_at == start + timedelta(days=8)
    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(days=11)) == 'dead'
    session.refresh(conversation)
    assert conversation.lead_status == 'no_response'
    assert conversation.queue_status == 'dead'
    assert conversation.ai_enabled is False
    assert conversation.dead_at == start + timedelta(days=11)


def test_owner_reply_cancels_current_cadence(session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    start = datetime(2026, 8, 25, 9, 0)
    monkeypatch.setitem(settings['sms'], 'followup_enabled', True)
    followup_scheduler.schedule_initial_followup(session, conversation, start)
    session.add(Message(conversation_id=conversation.id, direction='inbound', text='Yes, tell me more',
                        created_at=start + timedelta(hours=1)))
    session.commit()
    followup_scheduler.cancel_followup_cadence(session, conversation, owner_replied=True)
    assert conversation.next_followup_at is None
    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(days=2)) == 'cancelled'


def test_human_takeover_cancels_due_followup(session, make_user):
    conversation = _thread(session, make_user)
    followup_scheduler.schedule_initial_followup(session, conversation)
    from app.sms.service import hand_to_broker
    hand_to_broker(session, conversation)
    assert conversation.handled_by == 'broker'
    assert conversation.ai_enabled is False
    assert conversation.next_followup_at is None


def test_default_cadence_is_one_followup_then_dead_after_72_hours(session, make_user, monkeypatch):
    """Default: one follow-up 48h after outreach, then dead 72h after that follow-up."""
    import os
    if 'BOBBIE_FOLLOWUP_MAX_ATTEMPTS' not in os.environ:
        assert settings['sms']['followup_max_attempts'] == 1

    conversation = _thread(session, make_user)
    start = datetime(2026, 8, 25, 9, 0)
    sms = settings['sms']
    monkeypatch.setitem(sms, 'followup_enabled', True)
    monkeypatch.setitem(sms, 'followup_first_delay_hours', 48)
    monkeypatch.setitem(sms, 'followup_gap_hours', 72)
    monkeypatch.setitem(sms, 'followup_max_attempts', 1)
    calls = []
    monkeypatch.setattr(followup_scheduler.bobbie, 'generate_no_response_followup',
                        lambda _c, _h, attempt, maximum, agent_context=None:
                        calls.append((attempt, maximum)) or f'Follow-up {attempt}/{maximum}')
    sent = []

    def fake_send(db, thread, text, event_type, suppress_auto_reply=False):
        sent.append((text, event_type))
        message = Message(conversation_id=thread.id, direction='outbound', text=text,
                          event_type=event_type, created_at=start)
        db.add(message)
        db.commit()
        return message

    monkeypatch.setattr(followup_scheduler, 'send_and_store_message', fake_send)
    followup_scheduler.schedule_initial_followup(session, conversation, start)
    assert conversation.next_followup_at == start + timedelta(hours=48)

    followup_at = start + timedelta(hours=48)
    assert followup_scheduler.process_due_conversation(session, conversation.id, followup_at) == 'sent'
    session.refresh(conversation)
    assert calls == [(1, 1)]
    assert sent == [('Follow-up 1/1', 'ai.followup.1')]
    assert conversation.followup_attempt_count == 1
    assert conversation.final_followup_sent_at == followup_at
    assert conversation.next_followup_at == followup_at + timedelta(hours=72)
    assert conversation.dead_at is None

    # Not due yet: the scheduler only picks rows whose next_followup_at has passed.
    early = followup_at + timedelta(hours=71)
    assert followup_scheduler.run_due_followups(early) == {'sent': 0, 'dead': 0, 'cancelled': 0, 'retry': 0}
    session.refresh(conversation)
    assert conversation.dead_at is None

    dead_at = followup_at + timedelta(hours=72)
    assert followup_scheduler.process_due_conversation(session, conversation.id, dead_at) == 'dead'
    session.refresh(conversation)
    assert len(sent) == 1  # no second follow-up was sent
    assert conversation.lead_status == 'no_response'
    assert conversation.queue_status == 'dead'
    assert conversation.ai_enabled is False
    assert conversation.dead_at == dead_at
    assert conversation.next_followup_at is None


def test_reply_after_single_followup_prevents_dead(session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    start = datetime(2026, 8, 25, 9, 0)
    sms = settings['sms']
    monkeypatch.setitem(sms, 'followup_enabled', True)
    monkeypatch.setitem(sms, 'followup_max_attempts', 1)
    monkeypatch.setattr(followup_scheduler.bobbie, 'generate_no_response_followup',
                        lambda *_a, **_k: 'Follow-up')
    monkeypatch.setattr(followup_scheduler, 'send_and_store_message', lambda *a, **k: None)
    followup_scheduler.schedule_initial_followup(session, conversation, start)
    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(hours=48)) == 'sent'
    session.add(Message(conversation_id=conversation.id, direction='inbound', text='Maybe',
                        created_at=start + timedelta(hours=60)))
    session.commit()
    followup_scheduler.cancel_followup_cadence(session, conversation, owner_replied=True)
    assert conversation.next_followup_at is None
    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(hours=120)) == 'cancelled'
    session.refresh(conversation)
    assert conversation.dead_at is None
    assert conversation.queue_status != 'dead'


def test_single_followup_uses_first_followup_wording():
    from types import SimpleNamespace
    from app.sms.bobbie import generate_no_response_followup
    thread = SimpleNamespace(property_address='12 Oak St', contact='+13125550120')
    assert generate_no_response_followup(thread, [], 1, 1).startswith('Just circling back')
    # The three-step cadence is unchanged.
    assert generate_no_response_followup(thread, [], 1, 3).startswith('Just circling back')
    assert generate_no_response_followup(thread, [], 2, 3).startswith('I wanted to follow up once more')
    assert generate_no_response_followup(thread, [], 3, 3).startswith('Just closing the loop')


def _mock_followup_text(monkeypatch):
    monkeypatch.setattr(
        followup_scheduler.bobbie, 'generate_no_response_followup',
        lambda *_args, **_kwargs: 'Checking in',
    )


def test_telnyx_stop_failure_is_terminal_and_suppresses_duplicate_recipient_rows(
        session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    duplicate = Conversation(contact='(312) 555-0120', user_id=conversation.user_id,
                             ai_enabled=True, handled_by='bobbie', lead_status='processing')
    lead = Lead(user_id=conversation.user_id, owner_name='Ana', phone='+1 312 555 0120',
                property_address='950 Edgar Dr', dnc=False)
    session.add_all([duplicate, lead])
    session.commit()
    _mock_followup_text(monkeypatch)
    monkeypatch.setattr(
        sms_service, 'send_sms',
        lambda _payload: (_ for _ in ()).throw(sms_service.SmsDeliveryError(
            'Telnyx error: blocked', provider_code='40300', http_status=403,
            category='recipient_opted_out', suppress_recipient=True,
        )),
    )

    assert followup_scheduler.process_due_conversation(session, conversation.id) == 'failed'
    session.expire_all()
    primary = session.get(Conversation, conversation.id)
    duplicate = session.get(Conversation, duplicate.id)
    lead = session.get(Lead, lead.id)
    failed = session.query(Message).filter(Message.conversation_id == primary.id).one()
    assert primary.followup_retry_count == 1
    assert primary.followup_last_failure_code == '40300'
    assert primary.followup_last_http_status == 403
    assert primary.next_followup_at is None
    assert primary.dnc_alert is True and duplicate.dnc_alert is True and lead.dnc is True
    assert failed.status == 'sending_failed'
    assert failed.failure_code == '40300' and failed.provider_http_status == 403
    from app.experiments.service import _followup_analytics
    analytics, _by_campaign = _followup_analytics(session, [primary.campaign_id])
    assert analytics['sent'] == 0


def test_transient_followup_retries_persist_with_backoff_and_reset_after_acceptance(
        session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    _mock_followup_text(monkeypatch)
    monkeypatch.setitem(settings['sms_submission'], 'max_attempts', 3)
    monkeypatch.setitem(settings['sms'], 'followup_retry_base_seconds', 5)
    calls = {'count': 0}

    def flaky(_payload):
        calls['count'] += 1
        if calls['count'] < 3:
            raise sms_service.SmsDeliveryError(
                'temporary outage', retryable=True, provider_code='50000',
                http_status=503, category='provider_transient')
        return {'data': {'id': 'accepted-third-attempt'}}

    monkeypatch.setattr(sms_service, 'send_sms', flaky)
    start = datetime(2026, 12, 3, 8, 0)
    assert followup_scheduler.process_due_conversation(session, conversation.id, start) == 'retry'
    session.refresh(conversation)
    assert conversation.followup_retry_count == 1
    assert conversation.next_followup_at == start + timedelta(seconds=5)

    # Expiring the identity map proves the retry state is read back from the
    # database rather than retained only in process memory.
    session.expire_all()
    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(seconds=5)) == 'retry'
    session.refresh(conversation)
    assert conversation.followup_retry_count == 2
    assert conversation.next_followup_at == start + timedelta(seconds=15)

    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(seconds=15)) == 'sent'
    session.refresh(conversation)
    assert conversation.followup_retry_count == 0
    assert conversation.followup_attempt_count == 1
    assert conversation.followup_last_failure_code is None


def test_transient_followup_stops_after_retry_exhaustion(session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    _mock_followup_text(monkeypatch)
    monkeypatch.setitem(settings['sms_submission'], 'max_attempts', 2)
    monkeypatch.setitem(settings['sms'], 'followup_retry_base_seconds', 1)
    monkeypatch.setattr(
        sms_service, 'send_sms',
        lambda _payload: (_ for _ in ()).throw(sms_service.SmsDeliveryError(
            'temporary outage', retryable=True, http_status=503,
            category='provider_transient')),
    )
    start = datetime(2026, 12, 3, 8, 0)
    assert followup_scheduler.process_due_conversation(session, conversation.id, start) == 'retry'
    assert followup_scheduler.process_due_conversation(
        session, conversation.id, start + timedelta(seconds=1)) == 'failed'
    session.refresh(conversation)
    assert conversation.followup_retry_count == 2
    assert conversation.next_followup_at is None


def test_uncertain_followup_acceptance_is_never_retried(session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    _mock_followup_text(monkeypatch)
    monkeypatch.setattr(
        sms_service, 'send_sms',
        lambda _payload: (_ for _ in ()).throw(sms_service.SmsDeliveryError(
            'timeout after submit', ambiguous=True, category='acceptance_unknown')),
    )
    assert followup_scheduler.process_due_conversation(session, conversation.id) == 'uncertain'
    session.refresh(conversation)
    message = session.query(Message).filter(Message.conversation_id == conversation.id).one()
    assert conversation.next_followup_at is None
    assert message.status == 'delivery_unconfirmed'


def test_scheduler_restart_quarantines_inflight_followup_instead_of_resending(
        session, make_user, monkeypatch):
    conversation = _thread(session, make_user)
    session.add(Message(
        conversation_id=conversation.id, direction='outbound', text='Checking in',
        event_type='ai.followup.1', status='submitting', created_at=datetime.utcnow(),
    ))
    session.commit()
    _mock_followup_text(monkeypatch)
    monkeypatch.setattr(
        sms_service, 'send_sms',
        lambda _payload: (_ for _ in ()).throw(AssertionError('must not resubmit')),
    )

    assert followup_scheduler.process_due_conversation(session, conversation.id) == 'uncertain'
    session.refresh(conversation)
    message = session.query(Message).filter(Message.conversation_id == conversation.id).one()
    assert conversation.next_followup_at is None
    assert message.status == 'delivery_unconfirmed'
