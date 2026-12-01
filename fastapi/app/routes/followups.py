"""Follow-ups API — the brokerage's primary conversation work queue.

The SMS workspace is the chat module: every thread this user has, answered or
not. Follow-ups is the working list built on top of it. Only conversations with
at least one inbound reply appear, each carrying the reason it is waiting and
the decisions the assignee can record on it: accept the lead, decline it, or
book the meeting.

HOB and broker visibility is brokerage-scoped from the JWT (see app.tenancy).
Agent visibility is narrower: only leads explicitly assigned to that agent can
be listed or acted on. Taking a thread over and reading
its messages stay on the SMS endpoints — this module adds no second way to do
either.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from .. import cache, query_progress
from ..db import SessionLocal
from ..leads import address as address_key
from ..followups import exporter as followup_exporter
from ..leads.catalog import signal_label
from ..leads.service import split_signals
from ..location.geocoding_service import build_query
from ..lofty import export as lofty_export
from ..logger import get_logger
from ..models import Campaign, Conversation, Lead, LoftyExport, Message, User
from ..schemas import (
    FOLLOWUP_STATES,
    FollowUpAppointmentRequest,
    FollowUpAppointmentResult,
    FollowUpOut,
    FollowUpStateRequest,
    FollowUpStatusUpdate,
    LoftySendRequest,
    ReplySuggestions,
)
from ..sms import calendar_service, reply_suggest, service
from ..sms.runtime_context import AgentResolutionError, resolve_agent_runtime_context
from ..tenancy import brokerage_user_ids
from .auth import get_current_user, get_db

router = APIRouter()
logger = get_logger(__name__)

# The same roles that run an SMS workspace work their own follow-ups.
FOLLOWUP_ROLES = {'hob', 'broker', 'agent'}

# A thread the owner has gone quiet on for this long reads as "no response".
STALE_AFTER_DAYS = 2


def _require_access(user: User) -> None:
    if user.role not in FOLLOWUP_ROLES:
        raise HTTPException(status_code=403, detail='Your role does not have access to follow-ups.')


def _visible_conversation_ids(session: Session, user: User) -> list[int]:
    """Agent visibility follows explicit lead assignment; other roles keep tenant scope."""
    if user.role == 'agent':
        rows = (
            session.query(Lead.conversation_id)
            .filter(
                Lead.assigned_agent_id == user.id,
                Lead.conversation_id.isnot(None),
            )
            .all()
        )
        return [row[0] for row in rows]
    return [
        row[0]
        for row in session.query(Conversation.id)
        .filter(Conversation.user_id.in_(brokerage_user_ids(session, user)))
        .all()
    ]


def _owned_conversation(session: Session, conversation_id: int, user: User) -> Conversation:
    conversation = (session.query(Conversation)
                    .filter(Conversation.id == conversation_id,
                            Conversation.id.in_(_visible_conversation_ids(session, user)))
                    .first())
    if not conversation:
        raise HTTPException(status_code=404, detail='Conversation not found')
    return conversation


def _replied_conversation_ids(session: Session, user: User) -> list[int]:
    """Ids of this user's conversations carrying at least one inbound message.

    A lead who never answered belongs in the SMS workspace, not here.
    """
    rows = (session.query(Message.conversation_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .filter(Conversation.id.in_(_visible_conversation_ids(session, user)),
                    Message.direction == 'inbound')
            .distinct()
            .all())
    return [row[0] for row in rows if row[0] is not None]


@dataclass(frozen=True)
class _Latest:
    direction: str | None
    text: str | None
    created_at: datetime | None


@dataclass(frozen=True)
class _ThreadSummary:
    """Everything a follow-up card reads from a thread's messages."""
    latest: _Latest | None = None
    latest_outbound_status: str | None = None
    latest_outbound_failure_reason: str | None = None
    first_reply_at: datetime | None = None
    last_reply_at: datetime | None = None
    reply_count: int = 0
    message_count: int = 0


_NO_MESSAGES = _ThreadSummary()


def _summary_from_messages(messages: list[Message]) -> _ThreadSummary:
    """Summarise one thread's messages, already ordered oldest first."""
    if not messages:
        return _NO_MESSAGES
    inbound = [message for message in messages if message.direction == 'inbound']
    outbound = [message for message in messages if message.direction == 'outbound']
    latest = messages[-1]
    return _ThreadSummary(
        latest=_Latest(latest.direction, latest.text, latest.created_at),
        latest_outbound_status=outbound[-1].status if outbound else None,
        latest_outbound_failure_reason=outbound[-1].failure_reason if outbound else None,
        first_reply_at=inbound[0].created_at if inbound else None,
        last_reply_at=inbound[-1].created_at if inbound else None,
        reply_count=len(inbound),
        message_count=len(messages),
    )


def _thread_summaries(session: Session, ids: list[int]) -> dict[int, _ThreadSummary]:
    """Card summaries for many threads in three queries, without loading every message.

    Same results as `_summary_from_messages` over each thread's full history:
    counts and first/last reply times are aggregates, and the latest message and
    latest outbound message are picked per thread by created_at, then id.
    """
    if not ids:
        return {}
    inbound = Message.direction == 'inbound'
    totals = {row.conversation_id: row for row in (
        session.query(Message.conversation_id,
                      func.count(Message.id).label('message_count'),
                      func.sum(case((inbound, 1), else_=0)).label('reply_count'),
                      func.min(case((inbound, Message.created_at))).label('first_reply_at'),
                      func.max(case((inbound, Message.created_at))).label('last_reply_at'))
        .filter(Message.conversation_id.in_(ids))
        .group_by(Message.conversation_id).all())}

    def newest(*criteria, columns):
        rank = (session.query(
                    Message.id.label('id'),
                    func.row_number().over(
                        partition_by=Message.conversation_id,
                        order_by=(Message.created_at.desc(), Message.id.desc()),
                    ).label('rank'))
                .filter(Message.conversation_id.in_(ids), *criteria)
                .subquery())
        return {row.conversation_id: row for row in (
            session.query(Message.conversation_id, *columns)
            .join(rank, rank.c.id == Message.id)
            .filter(rank.c.rank == 1).all())}

    latest = newest(columns=(Message.direction, Message.text, Message.created_at))
    latest_outbound = newest(Message.direction == 'outbound',
                             columns=(Message.status, Message.failure_reason))
    summaries = {}
    for conversation_id, total in totals.items():
        last = latest.get(conversation_id)
        out = latest_outbound.get(conversation_id)
        summaries[conversation_id] = _ThreadSummary(
            latest=_Latest(last.direction, last.text, last.created_at) if last else None,
            latest_outbound_status=out.status if out else None,
            latest_outbound_failure_reason=out.failure_reason if out else None,
            first_reply_at=total.first_reply_at,
            last_reply_at=total.last_reply_at,
            reply_count=int(total.reply_count or 0),
            message_count=int(total.message_count),
        )
    return summaries


def _leads_by_conversation(session: Session, user: User, ids: list[int]) -> dict[int, list[Lead]]:
    """All property leads behind each visible conversation."""
    if not ids:
        return {}
    rows = (session.query(Lead)
            .filter(Lead.conversation_id.in_(ids))
            .all())
    grouped: dict[int, list[Lead]] = defaultdict(list)
    for lead in rows:
        grouped[lead.conversation_id].append(lead)
    return grouped


def _days_since(value: datetime | None, now: datetime) -> int | None:
    if not value:
        return None
    return max((now - value).days, 0)


def _reason(conversation: Conversation, latest: Message | None, waiting_days: int | None) -> tuple[str, str]:
    """Why this thread is on the list, in the order that matters to the assignee.

    The first line of every card, so the ordering is the triage: an opt-out is
    a compliance stop, an unanswered reply is owed today, a booking is either
    settled or still to arrange, and only then does silence matter.
    """
    if conversation.lead_status == 'realtor':
        return 'realtor', 'Realtor — do not contact'
    if conversation.dnc_alert or conversation.lead_status == 'dnc':
        return 'opted_out', 'Opted out — do not contact'
    if conversation.lead_status == 'location_discussion':
        return 'location_discussion', 'Appointment to confirm'
    if conversation.handled_by == 'broker' and latest is not None and latest.direction == 'inbound':
        return 'reply_needed', 'Reply needs an answer'
    if conversation.meeting_booked:
        return 'appointment_booked', 'Appointment booked'
    if conversation.lead_status in ('interested', 'ready_to_sell'):
        return 'appointment_pending', 'Appointment to confirm'
    if conversation.lead_status == 'wrong_info':
        return 'wrong_info', 'Wrong number/info'
    if conversation.lead_status == 'not_interested':
        return 'not_interested', 'Not interested'
    if waiting_days is not None and waiting_days >= STALE_AFTER_DAYS:
        return 'no_response', f'No response · {waiting_days} days'
    return 'in_conversation', 'Conversation in progress'


def _campaign_names(session: Session, user: User) -> dict[int, str]:
    rows = (session.query(Campaign.id, Campaign.name)
            .filter(Campaign.user_id.in_(brokerage_user_ids(session, user))).all())
    return {row[0]: row[1] for row in rows}


def _serialize(conversation: Conversation, summary: _ThreadSummary, leads: list[Lead],
               now: datetime, campaign_names: dict[int, str] | None = None,
               sent_to_lofty: bool = False) -> dict:
    lead = next((row for row in leads if row.property_address == conversation.property_address),
                leads[-1] if leads else None)
    latest = summary.latest
    # The assignee owes a reply when Bobbie has stepped back and the owner spoke last.
    awaiting = bool(conversation.handled_by == 'broker' and latest is not None
                    and latest.direction == 'inbound')
    waiting_days = _days_since(latest.created_at if latest else None, now)
    reason, reason_label = _reason(conversation, latest, waiting_days)

    return {
        'id': conversation.id,
        'lead_id': lead.id if lead else None,
        'campaign_id': conversation.campaign_id,
        'campaign_name': (campaign_names or {}).get(conversation.campaign_id),
        'contact': conversation.contact,
        'name': conversation.name,
        'property_address': conversation.property_address,
        'area': lead.area if lead else None,
        'properties': [
            {
                'lead_id': row.id,
                'address': row.property_address,
                'area': row.area,
                'campaign_id': row.campaign_id,
                'campaign_name': (campaign_names or {}).get(row.campaign_id),
                'signals': [signal_label(key) for key in split_signals(row)],
            }
            for row in sorted(leads, key=lambda item: item.id)
        ],
        'has_multiple_properties': len({address_key.canonical(row.property_address) for row in leads
                                        if address_key.canonical(row.property_address)}) > 1,
        'ai_enabled': bool(conversation.ai_enabled),
        'handled_by': conversation.handled_by,
        'awaiting_broker_reply': awaiting,
        'lead_status': conversation.lead_status,
        'queue_status': conversation.queue_status,
        'dnc_alert': bool(conversation.dnc_alert),
        'meeting_booked': bool(conversation.meeting_booked),
        'sent_to_lofty': sent_to_lofty,
        'followup_state': conversation.followup_state or 'pending',
        'reason': reason,
        'reason_label': reason_label,
        'latest_outbound_status': summary.latest_outbound_status,
        'latest_outbound_failure_reason': summary.latest_outbound_failure_reason,
        'waiting_days': waiting_days,
        'reply_count': summary.reply_count,
        'message_count': summary.message_count,
        'first_reply_at': summary.first_reply_at,
        'last_reply_at': summary.last_reply_at,
        'latest_message': latest.text if latest else None,
        'latest_message_at': latest.created_at if latest else None,
        'created_at': conversation.created_at,
    }


def _serialize_one(session: Session, conversation: Conversation, user: User) -> dict:
    messages = (session.query(Message)
                .filter(Message.conversation_id == conversation.id)
                .order_by(Message.created_at, Message.id)
                .all())
    leads = (session.query(Lead)
             .filter(Lead.conversation_id == conversation.id)
             .order_by(Lead.id).all())
    sent_to_lofty = (session.query(LoftyExport.id).filter(
        LoftyExport.conversation_id == conversation.id,
        LoftyExport.status == 'completed',
    ).first() is not None)
    return _serialize(conversation, _summary_from_messages(messages), leads, datetime.utcnow(),
                      _campaign_names(session, user), sent_to_lofty)


@router.get('', response_model=list[FollowUpOut])
def list_followups(
    state: str | None = Query(None, description="Filter by decision: pending, accepted or declined"),
    campaign_id: int | None = Query(None, description="Only replies from this campaign"),
    scope: str = Query('replied', description="Show replied conversations or all conversations"),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Replied threads by default, or the entire inbox when scope is ``all``.

    `campaign_id` narrows the list to one batch of outreach, which is how the
    board answers "who replied to the campaign I sent on Tuesday".
    """
    _require_access(current_user)
    return _cached_followups(session, current_user, state, campaign_id, scope)


def _is_opted_out(row: dict) -> bool:
    return row['lead_status'] == 'dnc' or row['dnc_alert'] or row['reason'] == 'opted_out'


def _is_positive_lead(row: dict) -> bool:
    return row['reply_count'] > 0 and not _is_opted_out(row) and (
        row['sent_to_lofty'] or row['meeting_booked'] or
        row['lead_status'] in {'interested', 'ready_to_sell', 'location_discussion'}
    )


def _export_category_rows(rows: list[dict], category: str) -> list[dict]:
    if category == 'leads':
        return [row for row in rows if _is_positive_lead(row)]
    if category == 'replied':
        return [row for row in rows
                if row['reply_count'] > 0 and not _is_positive_lead(row)
                and not _is_opted_out(row)]
    if category == 'opt_out':
        return [row for row in rows if _is_opted_out(row)]
    return rows


@router.get('/export')
def export_followups(
    category: str = Query(..., regex='^(replied|leads|opt_out|all)$'),
    format: str = Query('csv', regex='^(csv|xlsx)$'),
    search: str = '',
    campaign_id: list[int] = Query(default=[]),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Export the current Follow-ups category with complete thread evidence."""
    _require_access(current_user)
    rows = _export_category_rows(
        _followups_payload(session, current_user, None, None, 'all'), category,
    )
    if campaign_id:
        wanted_campaigns = set(campaign_id)
        rows = [row for row in rows if row['campaign_id'] in wanted_campaigns]
    needle = search.strip().lower()
    if needle:
        rows = [row for row in rows if any(
            needle in str(row.get(field) or '').lower()
            for field in ('name', 'contact', 'property_address')
        )]

    data = followup_exporter.dataset(
        session, rows, category, brokerage_user_ids(session, current_user),
    )
    if format == 'xlsx':
        content = followup_exporter.xlsx_bytes(data)
        media_type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:
        content = followup_exporter.csv_bytes(data)
        media_type = 'text/csv; charset=utf-8'
    return Response(
        content=content,
        media_type=media_type,
        headers={'Content-Disposition': f'attachment; filename="followups-{category}.{format}"'},
    )


def _followups_cache_key(user: User, state: str | None, campaign_id: int | None, scope: str):
    """Cache namespace, dependencies and key — shared by the list and its /load shortcut."""
    return ('followups-v2', cache.CONVERSATION_TABLES,
            {'user': user.id, 'role': user.role, 'state': state,
             'campaign_id': campaign_id, 'scope': scope})


def _cached_followups(
    session: Session,
    current_user: User,
    state: str | None,
    campaign_id: int | None,
    scope: str,
    progress=None,
) -> list[dict]:
    """Follow-up rows shaped like the response model, served from Redis when fresh."""
    return cache.get_or_load(
        *_followups_cache_key(current_user, state, campaign_id, scope),
        lambda: [FollowUpOut(**row).dict() for row in _followups_payload(
            session, current_user, state, campaign_id, scope, progress=progress,
        )],
    )


def _followups_payload(
    session: Session,
    current_user: User,
    state: str | None,
    campaign_id: int | None,
    scope: str,
    progress=None,
) -> list[dict]:
    if state is not None and state not in FOLLOWUP_STATES:
        raise HTTPException(status_code=400,
                            detail=f"State must be one of: {', '.join(FOLLOWUP_STATES)}.")
    if scope not in {'replied', 'all'}:
        raise HTTPException(status_code=400, detail="Scope must be one of: replied, all.")

    ids = (_replied_conversation_ids(session, current_user) if scope == 'replied' else
           _visible_conversation_ids(session, current_user))
    total = len(ids)
    if progress:
        progress(total, 0)
    if not ids:
        return []

    conversations = (session.query(Conversation)
                     .filter(Conversation.id.in_(ids))
                     .all())
    summaries = _thread_summaries(session, ids)
    leads = _leads_by_conversation(session, current_user, ids)
    campaign_names = _campaign_names(session, current_user)
    lofty_completed_ids = {row[0] for row in session.query(LoftyExport.conversation_id).filter(
        LoftyExport.conversation_id.in_(ids),
        LoftyExport.status == 'completed',
    ).all()}
    now = datetime.utcnow()

    rows = []
    for loaded, conversation in enumerate(conversations, start=1):
        rows.append(_serialize(conversation, summaries.get(conversation.id, _NO_MESSAGES),
                               leads.get(conversation.id, []), now, campaign_names,
                               conversation.id in lofty_completed_ids))
        if progress:
            progress(total, loaded)
    if campaign_id is not None:
        rows = [row for row in rows if row['campaign_id'] == campaign_id]
    if state is not None:
        rows = [row for row in rows if row['followup_state'] == state]
    # In All, silent threads use their latest activity. Replied keeps its
    # purpose-built reply ordering. Missing timestamps sort last.
    sort_field = 'last_reply_at' if scope == 'replied' else 'latest_message_at'
    rows.sort(key=lambda row: (row[sort_field] is not None, row[sort_field] or datetime.min),
              reverse=True)
    return rows


def _load_followups_job(
    job_id: str,
    user_id: int,
    state: str | None,
    campaign_id: int | None,
    scope: str,
) -> None:
    session = SessionLocal()
    try:
        user = session.get(User, user_id)
        if user is None:
            raise LookupError('The account no longer exists.')
        _require_access(user)
        # Shaped exactly like GET /followups (response_model), so the client can
        # use the job result directly instead of re-running the query.
        rows = _cached_followups(
            session,
            user,
            state,
            campaign_id,
            scope,
            progress=lambda total, loaded: query_progress.update(
                job_id, total=total, loaded=loaded,
            ),
        )
        job = query_progress.read(job_id)
        query_progress.complete(
            job_id, rows, total=max(int(job['total']) if job else 0, len(rows)),
        )
    except Exception as error:  # noqa: BLE001 - the job must report every failure
        query_progress.fail(job_id, error)
    finally:
        session.close()


@router.post('/load', status_code=202)
def start_followups_load(
    background: BackgroundTasks,
    state: str | None = Query(None),
    campaign_id: int | None = Query(None),
    scope: str = Query('replied'),
    current_user: User = Depends(get_current_user),
):
    _require_access(current_user)
    if state is not None and state not in FOLLOWUP_STATES:
        raise HTTPException(status_code=400,
                            detail=f"State must be one of: {', '.join(FOLLOWUP_STATES)}.")
    if scope not in {'replied', 'all'}:
        raise HTTPException(status_code=400, detail="Scope must be one of: replied, all.")
    # Already cached and current: answer now, no job for the browser to poll.
    cached = cache.peek(*_followups_cache_key(current_user, state, campaign_id, scope))
    if cached is not None:
        return {'job_id': None, 'status': 'completed', 'result': cached}
    try:
        job = query_progress.create(current_user.id, 'followups')
    except query_progress.ProgressStoreUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error))
    background.add_task(
        _load_followups_job, job['job_id'], current_user.id, state, campaign_id, scope,
    )
    return {'job_id': job['job_id']}


@router.get('/{conversation_id}', response_model=FollowUpOut)
def get_followup(conversation_id: int, current_user: User = Depends(get_current_user),
                 session: Session = Depends(get_db)):
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    return _serialize_one(session, conversation, current_user)


@router.post('/{conversation_id}/state', response_model=FollowUpOut)
def set_followup_state(
    conversation_id: int,
    payload: FollowUpStateRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Record the decision on a lead: accepted, declined, or back to pending.

    This is a note on who owns the outcome. It does not move the thread between
    Bobbie and the assignee — that is a handover, and stays an explicit action.
    """
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    service.update_lead_progress(session, conversation, followup_state=payload.state)
    logger.info('[followup] conversation %s marked %s by user %s',
                conversation.id, payload.state, current_user.id)
    return _serialize_one(session, conversation, current_user)


@router.patch('/{conversation_id}', response_model=FollowUpOut)
def update_followup_status(
    conversation_id: int,
    payload: FollowUpStatusUpdate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Set the lead status by hand, overriding what the classifier concluded.

    Unlike the automatic path this does not merge with the current status: the
    person reading the thread outranks the classifier, in either direction.
    """
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    previous_status = conversation.lead_status
    updates: dict = {'lead_status': payload.lead_status}
    if payload.lead_status in ('dnc', 'realtor'):
        # An owner marked do-not-contact (or a realtor) must never be texted again, by anyone.
        updates.update(dnc_alert=True, ai_enabled=False, handled_by='broker')
    else:
        # A manual override outranks the earlier classification in both directions.
        # Without clearing this flag, the API would keep serializing the old
        # opt-out reason after the visible lead status had changed.
        updates['dnc_alert'] = False
    service.update_lead_progress(session, conversation, **updates)
    logger.info('[followup] conversation %s status set to %s by user %s',
                conversation.id, payload.lead_status, current_user.id)
    if previous_status != payload.lead_status:
        from ..leads import events as lead_events
        lead = session.query(Lead).filter(Lead.conversation_id == conversation.id).first()
        if lead:
            lead_events.log_event(
                session, lead.id, lead_events.STAGE, 'stage_changed',
                actor_type=current_user.role, actor_id=current_user.id,
                from_value=previous_status, to_value=payload.lead_status,
            )
    return _serialize_one(session, conversation, current_user)


@router.post('/{conversation_id}/reply-suggestions', response_model=ReplySuggestions)
def suggest_replies(conversation_id: int, current_user: User = Depends(get_current_user),
                    session: Session = Depends(get_db)):
    """Draft next replies from this thread's history. Nothing is sent.

    POST rather than GET: each call spends an AI provider request, so it should not
    be something a browser or a proxy can repeat on its own.
    """
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    if conversation.dnc_alert or conversation.lead_status == 'dnc':
        raise HTTPException(status_code=409, detail='This owner has opted out and cannot be contacted.')
    try:
        agent_context = resolve_agent_runtime_context(session, conversation)
    except AgentResolutionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return reply_suggest.suggest(session, conversation, agent_context)


@router.post('/{conversation_id}/appointment', response_model=FollowUpAppointmentResult)
def book_appointment(
    conversation_id: int,
    payload: FollowUpAppointmentRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Book a meeting with this owner and, optionally, text them the details."""
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    if conversation.dnc_alert or conversation.lead_status == 'dnc':
        raise HTTPException(status_code=409, detail='This owner has opted out and cannot be contacted.')
    if build_query(payload.address) is None:
        raise HTTPException(
            status_code=400,
            detail='Enter a complete street address including city, state, and ZIP code.',
        )

    try:
        booking = calendar_service.create_booking(
            session,
            current_user.id,
            conversation.contact,
            conversation.name or '',
            payload.title or 'Property consultation',
            payload.start_at,
            payload.end_at,
            location_address=payload.address,
        )
    except calendar_service.SlotTakenError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    service.update_lead_progress(session, conversation, meeting_booked=True)

    notified, note = False, None
    if payload.notify:
        # The booking is already committed, so a delivery failure is reported
        # alongside the confirmed meeting rather than failing the request.
        #
        # The owner is meeting this person, not Bobbie, and the event type says
        # so too — the thread must not label a human's booking as hers.
        host = (current_user.full_name or current_user.first_name or '').strip()
        try:
            service.send_and_store_message(
                session, conversation,
                calendar_service.confirmation_message(booking, host=host or None,
                                                     timezone_name=payload.timezone or current_user.timezone),
                'broker.booking', True)
            notified = True
        except service.SmsDeliveryError as error:
            note = f'The meeting is booked, but the confirmation text failed: {error}'
            logger.error('[followup] booking confirmation not delivered for conversation %s: %s',
                         conversation.id, error)

    logger.info('[followup] meeting booked for conversation %s at %s (notified=%s)',
                conversation.id, booking['start_at'], notified)
    return {
        'booking': booking,
        'notified': notified,
        'note': note,
        'followup': _serialize_one(session, conversation, current_user),
    }


# --------------------------------------------------------------------------
# Send to Lofty
# --------------------------------------------------------------------------
# Visibility is the same as every other Follow-ups action (_owned_conversation);
# on top of that the Lofty credential is limited to the brokerages configured
# for it (app.lofty.auth). The Lofty API key never leaves the server.


@router.get('/{conversation_id}/lofty')
def lofty_preview(conversation_id: int, current_user: User = Depends(get_current_user),
                  session: Session = Depends(get_db)):
    """What Send to Lofty would transfer, plus any earlier export's status. Changes nothing."""
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    return lofty_export.preview(session, conversation, current_user)


@router.post('/{conversation_id}/lofty/summary')
def lofty_summary(conversation_id: int, current_user: User = Depends(get_current_user),
                  session: Session = Depends(get_db)):
    """Draft the handoff summary with the configured AI provider. Nothing is sent."""
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    try:
        return {'summary': lofty_export.generate_summary(session, conversation, current_user)}
    except lofty_export.LoftyNotAvailable as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except lofty_export.SummaryUnavailable as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error


@router.post('/{conversation_id}/lofty')
def lofty_send(conversation_id: int, payload: LoftySendRequest,
               current_user: User = Depends(get_current_user),
               session: Session = Depends(get_db)):
    """Create or update the Lofty lead, mute Anna, and save the notes.

    Safe to repeat: a completed export is returned as is, and a failed one
    resumes at the step that failed.
    """
    _require_access(current_user)
    conversation = _owned_conversation(session, conversation_id, current_user)
    try:
        return lofty_export.send(session, conversation, current_user, summary=payload.summary,
                                 resync=payload.resync, lofty_lead_id=payload.lofty_lead_id)
    except lofty_export.LoftyNotAvailable as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except lofty_export.ExportInProgress as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except lofty_export.ExportRejected as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
