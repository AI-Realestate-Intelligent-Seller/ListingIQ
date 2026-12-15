"""Overall outreach timing — when messages go out and how each send day performs.

Every delivered campaign message (the initial outreach and each AI follow-up)
is placed in two calendar buckets, using the viewer's time zone:

* the weekday it was sent (Mon–Sun), and
* the week of the month it was sent (days 1–7 are week 1, 8–14 week 2, …,
  29–31 week 5).

A reply is credited to the outreach message it answers: the most recent
delivered outreach in that thread before the inbound text. Each outreach
message is credited at most once, so "replied / sent" is a true reply rate for
that send day. A credited reply also counts as positive when its conversation
currently has a positive outcome (same rule as the campaign analysis).

The top-level figures cover every message; `by_kind` repeats them for the
first outreach alone and for follow-ups alone. A reply to a follow-up counts
for the follow-up, not for the first message it followed.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..dashboard_metrics import POSITIVE_REPLY_STATUSES
from ..models import Conversation, LoftyExport, Message, User
from ..tenancy import brokerage_user_ids
from .campaign import NON_DELIVERED_STATUSES

WEEKDAY_LABELS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
WEEK_OF_MONTH_LABELS = ('Week 1', 'Week 2', 'Week 3', 'Week 4', 'Week 5')
WEEK_OF_MONTH_RANGES = ('Days 1–7', 'Days 8–14', 'Days 15–21', 'Days 22–28', 'Days 29–31')


def resolve_timezone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name) if name else ZoneInfo('UTC')
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo('UTC')


def _local(stamp: datetime, zone: ZoneInfo) -> datetime:
    # Stored timestamps are naive UTC (datetime.utcnow).
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(zone)


def _week_of_month(day: int) -> int:
    return min((day - 1) // 7, 4)


def _is_outreach(event_type: str | None) -> bool:
    return event_type == 'outreach.initial' or bool(event_type and event_type.startswith('ai.followup.'))


def _empty_bucket(key: int, label: str, detail: str = '') -> dict:
    return {
        'key': key, 'label': label, 'detail': detail,
        'sent': 0, 'initial': 0, 'followup': 0,
        'replied': 0, 'positive': 0, 'replies_received': 0,
    }


def _finish(bucket: dict) -> dict:
    sent = bucket['sent']
    bucket['reply_rate'] = bucket['replied'] / sent if sent else None
    bucket['positive_rate'] = bucket['positive'] / sent if sent else None
    return bucket


def timing_patterns(session: Session, user: User, timezone_name: str | None = None,
                    date_from: date | None = None, date_to: date | None = None) -> dict:
    zone = resolve_timezone(timezone_name)
    scope = brokerage_user_ids(session, user)

    campaign_threads = (
        session.query(Message.conversation_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .filter(
            Conversation.user_id.in_(scope),
            Message.campaign_id.isnot(None),
            Message.event_type == 'outreach.initial',
        )
        .distinct()
    )
    timeline = (
        session.query(Message.id, Message.conversation_id, Message.direction,
                      Message.event_type, Message.status, Message.created_at)
        .filter(Message.conversation_id.in_(campaign_threads.scalar_subquery()))
        .order_by(Message.conversation_id, Message.created_at, Message.id)
        .all()
    )

    def bucket_set() -> tuple[list[dict], list[dict]]:
        return (
            [_empty_bucket(index, label) for index, label in enumerate(WEEKDAY_LABELS)],
            [_empty_bucket(index + 1, label, WEEK_OF_MONTH_RANGES[index])
             for index, label in enumerate(WEEK_OF_MONTH_LABELS)],
        )

    # 'all' plus one set per message kind, so the UI can toggle between them.
    sets = {kind: bucket_set() for kind in ('all', 'initial', 'followup')}

    def bump(kind: str, day: int, week: int, field: str) -> None:
        for name in ('all', kind):
            weekdays, weeks = sets[name]
            weekdays[day][field] += 1
            weeks[week][field] += 1

    # outreach message id -> (kind, weekday index, week index); only for in-range sends.
    outreach_buckets: dict[int, tuple[str, int, int]] = {}
    # conversation -> the outreach message still waiting for a reply
    awaiting: dict[int, int] = {}
    # conversation -> outreach message ids that drew a reply, in order
    credited: dict[int, list[int]] = {}

    for message_id, conversation_id, direction, event_type, status, created_at in timeline:
        if created_at is None:
            continue
        if direction == 'outbound' and _is_outreach(event_type):
            if status in NON_DELIVERED_STATUSES:
                continue
            local = _local(created_at, zone)
            awaiting[conversation_id] = message_id
            if (date_from and local.date() < date_from) or (date_to and local.date() > date_to):
                continue
            kind = 'initial' if event_type == 'outreach.initial' else 'followup'
            day, week = local.weekday(), _week_of_month(local.day)
            outreach_buckets[message_id] = (kind, day, week)
            bump(kind, day, week, 'sent')
            bump(kind, day, week, kind)
        elif direction == 'inbound':
            answered = awaiting.pop(conversation_id, None)
            if answered is None or answered not in outreach_buckets:
                continue
            credited.setdefault(conversation_id, []).append(answered)
            kind, day, week = outreach_buckets[answered]
            bump(kind, day, week, 'replied')
            local = _local(created_at, zone)
            bump(kind, local.weekday(), _week_of_month(local.day), 'replies_received')

    if credited:
        completed_lofty = session.query(LoftyExport.conversation_id).filter(
            LoftyExport.status == 'completed',
        )
        positive_ids = {row[0] for row in session.query(Conversation.id).filter(
            Conversation.id.in_(credited),
            Conversation.lead_status != 'dnc',
            or_(
                Conversation.lead_status.in_(POSITIVE_REPLY_STATUSES),
                Conversation.meeting_booked.is_(True),
                Conversation.id.in_(completed_lofty),
            ),
        ).all()}
        # A positive conversation is credited once, to the send that first drew a reply.
        for conversation_id in positive_ids:
            kind, day, week = outreach_buckets[credited[conversation_id][0]]
            bump(kind, day, week, 'positive')

    def summary(name: str) -> dict:
        weekdays, weeks = sets[name]
        totals = {key: sum(bucket[key] for bucket in weekdays)
                  for key in ('sent', 'initial', 'followup', 'replied', 'positive', 'replies_received')}
        return {
            'totals': _finish(totals),
            'weekdays': [_finish(bucket) for bucket in weekdays],
            'weeks_of_month': [_finish(bucket) for bucket in weeks],
        }

    overall = summary('all')
    return {
        'timezone': zone.key,
        **overall,
        'by_kind': {'initial': summary('initial'), 'followup': summary('followup')},
    }
