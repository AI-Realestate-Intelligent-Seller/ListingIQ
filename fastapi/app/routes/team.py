"""Team management: brokerage invitations issued by a Head of Brokerage (HOB).

Flow: an authenticated HOB invites an email address as `broker` or `agent`.
The invitee receives a one-time link, opens `/join?token=...`, and completes
registration. The role and brokerage always come from the stored invitation —
never from the request body.
"""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, not_
from sqlalchemy.orm import Session

from .. import cache
from ..auth import ACCESS_TOKEN_EXPIRE_MINUTES, create_access_token, hash_password
from ..core.email import EmailDeliveryError, build_invitation_url, send_invitation_email
from ..logger import get_logger
from ..dashboard_metrics import communication_totals
from ..leads import contact_lists
from ..leads import service as leads_service
from ..models import Booking, Campaign, Conversation, Invitation, Lead, Message, User
from ..reports import exporter as report_exporter
from ..schemas import (
    INVITABLE_ROLES,
    InvitationAcceptRequest,
    InvitationAcceptResponse,
    InvitationCreate,
    InvitationResponse,
    InvitationValidationResponse,
    TeamDirectoryResponse,
)
from ..tenancy import brokerage_user_ids
from .auth import get_current_user, get_db

router = APIRouter()
logger = get_logger(__name__)

INVITATION_TTL_HOURS = 48

ROLE_LABELS = {
    'hob': 'the Head of Brokerage',
    'broker': 'an Area Broker',
    'agent': 'an Agent',
}
ROLE_DISPLAY_NAMES = {
    'hob': 'Head of Brokerage',
    'broker': 'Area Broker',
    'agent': 'Agent',
}

INVALID_INVITATION_MESSAGE = 'This invitation is invalid or has expired.'


@router.get('/overview')
def brokerage_overview(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Brokerage-wide operating metrics for the HOB Overview screen."""
    if current_user.role != 'hob':
        raise HTTPException(status_code=403, detail='Only a Head of Brokerage can view brokerage analytics.')
    return cache.get_or_load(
        'brokerage-overview-v4',
        cache.DASHBOARD_TABLES,
        {'user': current_user.id, 'brokerage': current_user.brokerage_id},
        lambda: _build_brokerage_overview(session, current_user),
    )


@router.get('/overview/report')
def brokerage_overview_report(
    format: str = Query('xlsx', pattern='^(csv|xlsx)$'),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Download the same brokerage metrics shown on the HOB Overview."""
    if current_user.role != 'hob':
        raise HTTPException(status_code=403, detail='Only a Head of Brokerage can view brokerage analytics.')
    metrics = _build_brokerage_overview(session, current_user)
    content = (report_exporter.overview_csv('hob', metrics) if format == 'csv'
               else report_exporter.overview_xlsx('hob', metrics))
    media_type = ('text/csv; charset=utf-8' if format == 'csv'
                  else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    return Response(content=content, media_type=media_type, headers={
        'Content-Disposition': f'attachment; filename="overview-report.{format}"',
    })


def _build_brokerage_overview(session: Session, current_user: User) -> dict:
    """HOB metrics. Each query selects only the columns a metric needs."""
    user_ids = brokerage_user_ids(session, current_user)
    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # Contact lists sit outside the pool, so they are not part of its totals.
    in_pool = not_(contact_lists.listed_filter())
    lead_phone_rows = session.query(Lead.phone).filter(Lead.user_id.in_(user_ids), in_pool).all()
    campaigns_sent = (session.query(Campaign)
                      .filter(Campaign.user_id.in_(user_ids),
                              Campaign.status == 'sent',
                              Campaign.sent_at >= month_start)
                      .count())

    conversations = (session.query(
        Conversation.id,
        Conversation.handled_by,
        Conversation.lead_status,
        Conversation.meeting_booked,
    )
                     .filter(Conversation.user_id.in_(user_ids)).all())
    conversation_ids = [row.id for row in conversations]
    messages = ([] if not conversation_ids else
                session.query(Message.conversation_id, Message.direction, Message.created_at)
                .filter(Message.conversation_id.in_(conversation_ids))
                .order_by(Message.conversation_id, Message.created_at, Message.id).all())
    grouped: dict[int, list] = {}
    for message in messages:
        grouped.setdefault(message.conversation_id, []).append(message)

    requiring_attention = sum(
        1 for conversation in conversations
        if grouped.get(conversation.id)
        and grouped[conversation.id][-1].direction == 'inbound'
        and conversation.handled_by == 'broker'
        and conversation.lead_status not in ('dnc', 'realtor', 'wrong_info', 'not_interested', 'no_response')
        and not conversation.meeting_booked
    )
    response_seconds = []
    for rows in grouped.values():
        # Walk each thread backwards so every inbound message is paired with the
        # first later outbound reply in one pass (was a rescan per message).
        next_reply_at = None
        paired = []
        for message in reversed(rows):
            if message.direction == 'outbound' and message.created_at:
                next_reply_at = message.created_at
            elif message.direction == 'inbound' and message.created_at and next_reply_at:
                paired.append(max((next_reply_at - message.created_at).total_seconds(), 0))
        response_seconds.extend(reversed(paired))

    bookings = (session.query(Booking.created_at, Booking.phone)
                .filter(Booking.user_id.in_(user_ids)).all())
    bookings_this_month = sum(1 for booking in bookings
                              if booking.created_at and booking.created_at >= month_start)
    lead_phones = {row.phone for row in lead_phone_rows if row.phone}
    booked_lead_phones = {booking.phone for booking in bookings if booking.phone in lead_phones}

    members = (session.query(User)
               .filter(User.id.in_(user_ids), User.role.in_(('hob', 'broker', 'agent')), User.is_active.is_(True))
               .order_by(User.role, User.full_name).all())
    # Two grouped counts for the whole team instead of one COUNT per member.
    agent_ids = [member.id for member in members if member.role == 'agent']
    owner_ids = [member.id for member in members if member.role != 'agent']
    assigned = dict(session.query(Lead.assigned_agent_id, func.count(Lead.id))
                    .filter(Lead.assigned_agent_id.in_(agent_ids))
                    .group_by(Lead.assigned_agent_id).all()) if agent_ids else {}
    owned = dict(session.query(Lead.user_id, func.count(Lead.id))
                 .filter(Lead.user_id.in_(owner_ids), in_pool)
                 .group_by(Lead.user_id).all()) if owner_ids else {}
    workload = [{'user_id': member.id, 'name': member.full_name or member.email,
                 'role': member.role,
                 'lead_count': (assigned if member.role == 'agent' else owned).get(member.id, 0)}
                for member in members]

    communication = communication_totals(session, user_ids)
    total_outreach = communication['total_leads_outreached']
    remaining_pool = leads_service.pool_total(session, current_user)
    total_leads = len(lead_phone_rows)
    other_leads = max(total_leads - total_outreach - remaining_pool, 0)
    confirmed_non_mobile = (session.query(Lead.id).filter(
        Lead.user_id.in_(user_ids),
        Lead.campaign_id.is_(None),
        Lead.phone.isnot(None),
        Lead.phone_line_type.isnot(None),
        func.lower(Lead.phone_line_type) != 'mobile',
        Lead.phone_lookup_number == Lead.phone,
    ).count())
    campaign_held = (session.query(Lead.id).filter(
        Lead.user_id.in_(user_ids),
        Lead.campaign_id.isnot(None),
    ).count())
    draft_held = (session.query(Lead.id).join(
        Campaign, Campaign.id == Lead.campaign_id,
    ).filter(
        Lead.user_id.in_(user_ids),
        Campaign.status == 'draft',
    ).count())
    # Keep the tooltip an exact partition of Other even when legacy records do
    # not have a one-to-one lead/conversation link.
    non_mobile_other = min(confirmed_non_mobile, other_leads)
    campaign_held_other = min(
        max(campaign_held - total_outreach, 0),
        max(other_leads - non_mobile_other, 0),
    )
    draft_held_other = min(draft_held, campaign_held_other)
    campaign_unsent_other = max(campaign_held_other - draft_held_other, 0)
    unavailable_other = max(other_leads - non_mobile_other - campaign_held_other, 0)
    replied = min(communication['total_leads_replied'], total_outreach)
    return {
        **communication,
        'total_leads': total_leads,
        'remaining_leads_in_pool': remaining_pool,
        'other_leads': other_leads,
        'other_lead_breakdown': {
            'confirmed_non_mobile': non_mobile_other,
            'reserved_in_draft_campaigns': draft_held_other,
            'campaign_send_not_accepted': campaign_unsent_other,
            'other_unavailable': unavailable_other,
        },
        'campaigns_sent_this_month': campaigns_sent,
        'campaign_conversations': total_outreach,
        'campaign_replied': replied,
        'campaign_reply_rate': round((replied / total_outreach * 100) if total_outreach else 0, 1),
        'replies_requiring_attention': requiring_attention,
        'appointments_booked_this_month': bookings_this_month,
        'booked_leads': len(booked_lead_phones),
        'lead_to_appointment_rate': round((len(booked_lead_phones) / len(lead_phones) * 100) if lead_phones else 0, 1),
        'average_response_seconds': round(sum(response_seconds) / len(response_seconds)) if response_seconds else None,
        'workload': workload,
    }


def hash_token(token: str) -> str:
    """Only the hash is persisted; the raw token lives solely in the invite URL."""
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def email_domain(email: str) -> str:
    _, _, domain = (email or '').partition('@')
    return domain.strip().lower()


def get_brokerage_domain(user: User) -> str:
    """The brokerage's email domain.

    There is no separate Brokerage table in this project — a brokerage is the
    set of users sharing a `brokerage_id`, and its domain is the email domain of
    the Head of Brokerage who registered it. The dashboard derives the domain the
    same way, so both sides agree.
    """
    return email_domain(user.email)


def get_invitation_by_token(session: Session, token: str) -> Optional[Invitation]:
    if not token:
        return None
    return (
        session.query(Invitation)
        .filter(Invitation.token_hash == hash_token(token))
        .first()
    )


def is_claimable(invitation: Optional[Invitation]) -> bool:
    return bool(
        invitation
        and invitation.status == 'pending'
        and invitation.expires_at
        and invitation.expires_at > datetime.utcnow()
    )


def expire_if_stale(session: Session, invitation: Invitation) -> None:
    """Flip a lapsed pending invitation to `expired` so its state stays truthful."""
    if (
        invitation.status == 'pending'
        and invitation.expires_at
        and invitation.expires_at <= datetime.utcnow()
    ):
        invitation.status = 'expired'
        session.commit()


@router.post('/invitations', response_model=InvitationResponse)
def create_invitation(
    invitation_in: InvitationCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    # Authorization: only a Head of Brokerage may invite, and only into their own
    # brokerage. Nothing about the brokerage is read from the request body.
    if current_user.role != 'hob':
        raise HTTPException(status_code=403, detail='Only a Head of Brokerage can invite team members.')

    role = invitation_in.role  # already normalized/validated to broker|agent
    if role not in INVITABLE_ROLES:
        raise HTTPException(status_code=400, detail='You can only invite an Area Broker or an Agent.')

    if not current_user.brokerage_id:
        raise HTTPException(status_code=400, detail='Your brokerage information is incomplete. Please contact support.')

    assigned_broker = None
    if role == 'agent':
        if invitation_in.broker_id is None:
            raise HTTPException(status_code=400, detail='Select an Area Broker for this agent.')
        assigned_broker = (
            session.query(User)
            .filter(
                User.id == invitation_in.broker_id,
                User.role == 'broker',
                User.brokerage_id == current_user.brokerage_id,
                User.is_active.is_(True),
            )
            .first()
        )
        if not assigned_broker:
            raise HTTPException(status_code=400, detail='Select an active Area Broker from your brokerage.')

    email = str(invitation_in.email).strip().lower()
    brokerage_domain = get_brokerage_domain(current_user)
    if not brokerage_domain:
        raise HTTPException(status_code=400, detail='Your brokerage information is incomplete. Please contact support.')

    if email_domain(email) != brokerage_domain:
        raise HTTPException(
            status_code=400,
            detail=f'Team members must use your brokerage domain (@{brokerage_domain}).',
        )

    if email == current_user.email.lower():
        raise HTTPException(status_code=400, detail='You cannot invite yourself.')

    existing_user = session.query(User).filter(User.email == email).first()
    if existing_user:
        if existing_user.brokerage_id == current_user.brokerage_id:
            raise HTTPException(status_code=400, detail='This user is already a member of your brokerage.')
        raise HTTPException(
            status_code=400,
            detail='This email address is already registered to another brokerage.',
        )

    now = datetime.utcnow()
    pending = (
        session.query(Invitation)
        .filter(
            Invitation.email == email,
            Invitation.brokerage_id == current_user.brokerage_id,
            Invitation.status == 'pending',
            Invitation.expires_at > now,
        )
        .order_by(Invitation.created_at.desc())
        .first()
    )

    # Invitation resending is intentionally unsupported. The original link
    # remains the only valid link until it is accepted or expires.
    if pending:
        raise HTTPException(
            status_code=409,
            detail='An active invitation already exists for this email address.',
        )

    token = generate_token()
    expires_at = now + timedelta(hours=INVITATION_TTL_HOURS)
    invitation = Invitation(
        email=email,
        role=role,
        brokerage_id=current_user.brokerage_id,
        brokerage_name=current_user.brokerage_name,
        invited_by=current_user.id,
        assigned_broker_id=assigned_broker.id if assigned_broker else None,
        token_hash=hash_token(token),
        expires_at=expires_at,
        status='pending',
        created_at=now,
    )
    session.add(invitation)
    session.flush()

    try:
        send_invitation_email(
            recipient_email=email,
            brokerage_name=current_user.brokerage_name or 'Your brokerage',
            role=ROLE_LABELS[role],
            invitation_url=build_invitation_url(token),
            expires_at=expires_at.strftime('%B %d, %Y at %I:%M %p UTC'),
        )
    except EmailDeliveryError:
        # Nothing is persisted if the invitation could not be delivered.
        session.rollback()
        raise HTTPException(
            status_code=502,
            detail='We could not send the invitation email. Please try again in a moment.',
        )
    except Exception:
        session.rollback()
        logger.exception('invitation_email_unexpected_failure')
        raise HTTPException(
            status_code=502,
            detail='We could not send the invitation email. Please try again in a moment.',
        )

    session.commit()
    logger.info('invitation_created role=%s brokerage_id=%s', role, current_user.brokerage_id)
    return {'message': 'Invitation sent successfully.'}


@router.get('/directory', response_model=TeamDirectoryResponse)
def get_team_directory(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    """Return active brokers and agents in the HOB's own brokerage."""
    if current_user.role != 'hob':
        raise HTTPException(status_code=403, detail='Only a Head of Brokerage can view the team directory.')
    if not current_user.brokerage_id:
        raise HTTPException(status_code=400, detail='Your brokerage information is incomplete. Please contact support.')

    members = (
        session.query(User)
        .filter(
            User.brokerage_id == current_user.brokerage_id,
            User.role.in_(INVITABLE_ROLES),
            User.is_active.is_(True),
        )
        .order_by(User.role.asc(), User.full_name.asc(), User.email.asc())
        .all()
    )
    return {'members': members}


@router.get('/invitations/{token}', response_model=InvitationValidationResponse)
def validate_invitation(token: str, session: Session = Depends(get_db)):
    """Public: the join page calls this before rendering the registration form."""
    invitation = get_invitation_by_token(session, token)
    if invitation:
        expire_if_stale(session, invitation)

    if not is_claimable(invitation):
        return {'valid': False, 'message': INVALID_INVITATION_MESSAGE}

    return {
        'valid': True,
        'email': invitation.email,
        'role': invitation.role,
        'role_label': ROLE_DISPLAY_NAMES.get(invitation.role, invitation.role),
        'brokerage_name': invitation.brokerage_name,
        'expires_at': invitation.expires_at,
    }


@router.post('/invitations/{token}/accept', response_model=InvitationAcceptResponse)
def accept_invitation(
    token: str,
    payload: InvitationAcceptRequest,
    session: Session = Depends(get_db),
):
    invitation = get_invitation_by_token(session, token)
    if invitation:
        expire_if_stale(session, invitation)

    if not is_claimable(invitation):
        raise HTTPException(status_code=400, detail=INVALID_INVITATION_MESSAGE)

    email = (invitation.email or '').strip().lower()
    if session.query(User).filter(User.email == email).first():
        raise HTTPException(
            status_code=400,
            detail='An account already exists for this email address. Please log in instead.',
        )

    # Claim the invitation atomically: the conditional UPDATE only matches while
    # the row is still pending, so a concurrent request cannot reuse the token.
    accepted_at = datetime.utcnow()
    claimed = (
        session.query(Invitation)
        .filter(Invitation.id == invitation.id, Invitation.status == 'pending')
        .update(
            {'status': 'accepted', 'accepted_at': accepted_at},
            synchronize_session=False,
        )
    )
    if claimed != 1:
        session.rollback()
        raise HTTPException(status_code=400, detail=INVALID_INVITATION_MESSAGE)

    first_name = payload.first_name.strip()
    last_name = payload.last_name.strip()
    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=f'{first_name} {last_name}',
        first_name=first_name,
        last_name=last_name,
        # Role and brokerage are taken from the invitation, never from the request.
        brokerage_name=invitation.brokerage_name,
        brokerage_id=invitation.brokerage_id,
        role=invitation.role,
        assigned_broker_id=invitation.assigned_broker_id,
        is_head_or_owner=invitation.role == 'hob',
        # Delivering the invitation to this mailbox already proved ownership.
        is_verified=True,
        is_active=True,
    )
    session.add(user)

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception('invitation_accept_failed')
        raise HTTPException(status_code=400, detail='We could not complete your registration. Please try again.')

    session.refresh(user)

    access_token = create_access_token({'user_id': user.id, 'role': user.role})
    refresh_token = create_access_token(
        {'user_id': user.id, 'role': user.role},
        expires_delta=timedelta(days=30),
    )
    return {
        'message': (
            f'Account created successfully. You are now a member of '
            f'{user.brokerage_name} as {ROLE_LABELS.get(user.role, user.role)}.'
        ),
        'access_token': access_token,
        'refresh_token': refresh_token,
        'token_type': 'bearer',
        'expires_in': ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        'user': user,
    }
