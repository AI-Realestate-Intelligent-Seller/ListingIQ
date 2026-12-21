"""Persisted Personal AI follow-ups for campaign owners who have not replied."""

import threading
from datetime import datetime, timedelta

from ..core.config import settings
from ..db import SessionLocal
from ..logger import get_logger
from ..leads import template as message_template
from ..models import Campaign, Conversation, Lead, Message, User
from . import bobbie
from .runtime_context import AgentResolutionError, resolve_agent_runtime_context, runtime_context_is_current
from .service import SmsDeliveryError, history_for, send_and_store_message

logger = get_logger(__name__)
_stop = threading.Event()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


def _hours(name: str) -> timedelta:
    return timedelta(hours=max(float(settings['sms'][name]), 0))


def _has_inbound(session, conversation: Conversation) -> bool:
    query = session.query(Message.id).filter(
        Message.conversation_id == conversation.id,
        Message.direction == 'inbound',
    )
    if conversation.followup_started_at:
        query = query.filter(Message.created_at >= conversation.followup_started_at)
    return query.first() is not None


def schedule_initial_followup(session, conversation: Conversation, now: datetime | None = None) -> None:
    """Start a fresh cadence after a successful campaign outreach."""
    if not conversation.ai_enabled:
        # The AI writes the follow-ups, so a thread a person handles gets none.
        return
    campaign = session.get(Campaign, conversation.campaign_id) if conversation.campaign_id else None
    if campaign is not None and campaign.followup_enabled is False:
        return
    if not settings['sms']['followup_enabled'] and not (campaign and campaign.followup_enabled):
        return
    now = now or datetime.utcnow()
    conversation.followup_attempt_count = 0
    conversation.followup_retry_count = 0
    conversation.followup_last_failure_code = None
    conversation.followup_last_http_status = None
    conversation.followup_last_failure_reason = None
    conversation.followup_started_at = now
    conversation.final_followup_sent_at = None
    conversation.dead_at = None
    delay = (timedelta(hours=campaign.followup_delay_hours)
             if campaign and campaign.followup_enabled and campaign.followup_delay_hours
             else _hours('followup_first_delay_hours'))
    conversation.next_followup_at = now + delay
    session.add(conversation)
    session.commit()


def cancel_followup_cadence(session, conversation: Conversation, owner_replied: bool = False) -> None:
    conversation.next_followup_at = None
    if owner_replied:
        was_dead = bool(conversation.dead_at) or conversation.queue_status == 'dead'
        if (was_dead and conversation.lead_status == 'no_response'
                and conversation.handled_by == 'bobbie' and not conversation.dnc_alert):
            # A reply revives a lead that went quiet, so Bobbie answers it again.
            # Opt-outs, realtors, wrong numbers and broker-owned threads stay as they are.
            conversation.ai_enabled = True
            logger.info('[followup] conversation=%s revived=true ai_enabled=true', conversation.id)
        conversation.dead_at = None
        if conversation.lead_status == 'no_response':
            conversation.lead_status = 'processing'
        if conversation.queue_status == 'dead':
            conversation.queue_status = 'idle'
    session.add(conversation)
    session.commit()


def resume_silent_followup_cadence(session, conversation: Conversation,
                                   now: datetime | None = None) -> None:
    if (not settings['sms']['followup_enabled'] or conversation.campaign_id is None
            or _has_inbound(session, conversation) or conversation.dnc_alert
            or conversation.meeting_booked or conversation.dead_at):
        return
    now = now or datetime.utcnow()
    delay = ('followup_first_delay_hours' if not conversation.followup_attempt_count
             else 'followup_gap_hours')
    conversation.next_followup_at = now + _hours(delay)
    session.add(conversation)
    session.commit()


def _eligible(session, conversation: Conversation) -> bool:
    return bool(
        conversation.ai_enabled
        and conversation.handled_by == 'bobbie'
        and not conversation.dnc_alert
        and not conversation.meeting_booked
        and conversation.lead_status not in ('not_interested', 'wrong_info', 'realtor', 'dnc')
        and not _has_inbound(session, conversation)
    )


def process_due_conversation(session, conversation_id: int,
                             now: datetime | None = None) -> str:
    """Process one claimed due row. Returns sent, dead, cancelled, or retry."""
    now = now or datetime.utcnow()
    conversation = session.query(Conversation).filter(Conversation.id == conversation_id).first()
    if not conversation or not _eligible(session, conversation):
        if conversation:
            cancel_followup_cadence(session, conversation)
        return 'cancelled'

    maximum = max(int(settings['sms']['followup_max_attempts']), 1)
    campaign = session.get(Campaign, conversation.campaign_id) if conversation.campaign_id else None
    custom_followup = bool(campaign and campaign.followup_enabled and campaign.followup_template)
    if custom_followup:
        maximum = 1
    if conversation.followup_attempt_count >= maximum:
        conversation.next_followup_at = None
        conversation.dead_at = now
        conversation.lead_status = 'no_response'
        conversation.queue_status = 'dead'
        conversation.ai_enabled = False
        session.add(conversation)
        session.commit()
        logger.info('[followup] conversation=%s status=dead attempts=%s', conversation.id, maximum)
        return 'dead'

    attempt = conversation.followup_attempt_count + 1
    in_flight = (session.query(Message).filter(
        Message.conversation_id == conversation.id,
        Message.event_type == f'ai.followup.{attempt}',
        Message.status == 'submitting',
    ).order_by(Message.id.desc()).first())
    if in_flight is not None:
        # A previous process stopped after durably recording intent but before
        # recording Telnyx's response. Acceptance is unknowable, so resending
        # could duplicate an owner-facing SMS.
        in_flight.status = 'delivery_unconfirmed'
        in_flight.failure_reason = (
            'Application restarted while provider submission was in flight; not retried.'
        )
        conversation.followup_retry_count += 1
        conversation.followup_last_failure_reason = in_flight.failure_reason
        conversation.next_followup_at = None
        session.add_all([in_flight, conversation])
        session.commit()
        logger.warning('[followup] conversation=%s cadence_attempt=%s outcome=uncertain '
                       'reason=stale_submission', conversation.id, attempt)
        return 'uncertain'
    if custom_followup:
        lead = (session.query(Lead).filter(Lead.conversation_id == conversation.id,
                                           Lead.campaign_id == campaign.id).first())
        owner = session.get(User, campaign.user_id)
        if lead is None or owner is None:
            cancel_followup_cadence(session, conversation)
            return 'cancelled'
        message = message_template.render(campaign.followup_template, lead, owner)
    else:
        try:
            agent_context = resolve_agent_runtime_context(session, conversation)
        except AgentResolutionError as error:
            logger.warning('[followup] conversation=%s cancelled=true reason=%s', conversation.id, error)
            cancel_followup_cadence(session, conversation)
            return 'cancelled'
        message = bobbie.generate_no_response_followup(
            conversation, history_for(session, conversation), attempt, maximum,
            agent_context=agent_context)
        try:
            current = runtime_context_is_current(session, conversation, agent_context)
        except AgentResolutionError:
            current = False
        if not current:
            # The agent or their active Persona changed while the text was written.
            logger.warning('[followup] conversation=%s skipped=true reason=agent_context_changed', conversation.id)
            conversation.next_followup_at = now + timedelta(minutes=10)
            session.add(conversation)
            session.commit()
            return 'retry'
    try:
        send_and_store_message(session, conversation, message, f'ai.followup.{attempt}', True)
    except SmsDeliveryError as error:
        conversation.followup_retry_count += 1
        conversation.followup_last_failure_code = error.provider_code
        conversation.followup_last_http_status = error.http_status
        conversation.followup_last_failure_reason = str(error)[:2000]
        retry_limit = max(int(settings['sms_submission']['max_attempts']), 1)
        if error.retryable and conversation.followup_retry_count < retry_limit:
            delay_seconds = error.retry_after or (
                max(float(settings['sms']['followup_retry_base_seconds']), 1)
                * (2 ** (conversation.followup_retry_count - 1))
            )
            conversation.next_followup_at = now + timedelta(seconds=delay_seconds)
            outcome = 'retry'
        else:
            # Explicit rejections and uncertain acceptance are terminal. The
            # latter must never be resent because Telnyx may have accepted it.
            conversation.next_followup_at = None
            outcome = 'uncertain' if error.ambiguous else 'failed'
        session.add(conversation)
        session.commit()
        logger.warning(
            '[followup] conversation=%s cadence_attempt=%s submission_attempt=%s '
            'outcome=%s provider_code=%s http_status=%s error=%s',
            conversation.id, attempt, conversation.followup_retry_count, outcome,
            error.provider_code, error.http_status, error,
        )
        return outcome

    conversation.followup_attempt_count = attempt
    conversation.followup_retry_count = 0
    conversation.followup_last_failure_code = None
    conversation.followup_last_http_status = None
    conversation.followup_last_failure_reason = None
    conversation.next_followup_at = None if custom_followup else now + _hours('followup_gap_hours')
    if attempt >= maximum:
        conversation.final_followup_sent_at = now
    session.add(conversation)
    session.commit()
    logger.info('[followup] conversation=%s attempt=%s/%s sent=true', conversation.id, attempt, maximum)
    return 'sent'


def run_due_followups(now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.utcnow()
    counts = {'sent': 0, 'dead': 0, 'cancelled': 0, 'retry': 0}
    session = SessionLocal()
    try:
        ids = [row[0] for row in session.query(Conversation.id).filter(
            Conversation.next_followup_at.isnot(None),
            Conversation.next_followup_at <= now,
        ).order_by(Conversation.next_followup_at, Conversation.id).all()]
    finally:
        session.close()

    for conversation_id in ids:
        session = SessionLocal()
        try:
            # Atomically claim the due row so concurrent app workers cannot send it twice.
            # A short persisted lease prevents concurrent sends. If this
            # process dies before finishing, the row becomes due again.
            claimed = session.query(Conversation).filter(
                Conversation.id == conversation_id,
                Conversation.next_followup_at.isnot(None),
                Conversation.next_followup_at <= now,
            ).update({Conversation.next_followup_at: now + timedelta(minutes=10)},
                     synchronize_session=False)
            session.commit()
            if not claimed:
                continue
            outcome = process_due_conversation(session, conversation_id, now)
            counts[outcome] = counts.get(outcome, 0) + 1
        except Exception as error:  # noqa: BLE001 - one lead must not stop the scheduler
            session.rollback()
            logger.exception('[followup] conversation=%s processing failed: %s', conversation_id, error)
        finally:
            session.close()
    return counts


def _run() -> None:
    poll = max(float(settings['sms']['followup_poll_seconds']), 1)
    while not _stop.wait(poll):
        try:
            run_due_followups()
        except Exception as error:  # noqa: BLE001
            logger.exception('[followup] scheduler tick failed: %s', error)


def start_followup_scheduler() -> None:
    global _worker
    if not settings['sms']['followup_enabled']:
        logger.info('[followup] scheduler disabled')
        return
    with _worker_lock:
        if _worker and _worker.is_alive():
            return
        _worker = threading.Thread(target=_run, name='bobbie-followup-scheduler', daemon=True)
        _worker.start()
        logger.info('[followup] scheduler started')
