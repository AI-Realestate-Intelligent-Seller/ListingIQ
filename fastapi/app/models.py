from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    Float,
    ForeignKey,
    Index,
    UniqueConstraint,
    event,
    inspect,
)
from sqlalchemy.orm import relationship
from datetime import datetime, timezone
from .db import Base

class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(255))
    first_name = Column(String(255))
    last_name = Column(String(255))
    brokerage_name = Column(String(255))
    brokerage_id = Column(String(255), nullable=True)
    is_head_or_owner = Column(Boolean, default=False)
    is_verified = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    role = Column(String(50), default='user')
    timezone = Column(String(100),nullable=True,)
    # Agents are assigned to one Area Broker by the HOB who invites them.
    assigned_broker_id = Column(Integer, ForeignKey('users.id'), nullable=True, index=True)
    google_refresh_token = Column(Text, nullable=True)  # encrypted
    created_at = Column(DateTime, default=datetime.utcnow)
    assigned_broker = relationship('User', remote_side=[id], foreign_keys=[assigned_broker_id])


class FeatureFlag(Base):
    """A platform-owned product switch, optionally scoped to one brokerage."""
    __tablename__ = 'feature_flags'
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), nullable=False, index=True)
    description = Column(String(500), nullable=True)
    enabled = Column(Boolean, nullable=False, default=False)
    brokerage_id = Column(String(255), nullable=True, index=True)
    updated_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PlatformAuditLog(Base):
    """Append-only record of privileged internal actions."""
    __tablename__ = 'platform_audit_logs'
    id = Column(Integer, primary_key=True, index=True)
    actor_id = Column(Integer, ForeignKey('users.id'), nullable=True, index=True)
    action = Column(String(100), nullable=False, index=True)
    target_type = Column(String(50), nullable=False)
    target_id = Column(String(255), nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

class Invitation(Base):
    __tablename__ = 'invitations'
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), nullable=False, index=True)
    role = Column(String(50), nullable=False)
    brokerage_id = Column(String(255), nullable=False, index=True)
    brokerage_name = Column(String(255))
    invited_by = Column(Integer, ForeignKey('users.id'), nullable=False)
    assigned_broker_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    token_hash = Column(String(255), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime, nullable=False)
    status = Column(String(50), nullable=False, default='pending')
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    invited_by_user = relationship('User', foreign_keys=[invited_by])
    assigned_broker = relationship('User', foreign_keys=[assigned_broker_id])

class Conversation(Base):
    __tablename__ = 'conversations'
    id = Column(Integer, primary_key=True, index=True)
    contact = Column(String(50), index=True, nullable=False)
    user_id = Column(Integer, ForeignKey('users.id'))
    name = Column(String(255))
    property_address = Column(String(500))
    # Normalised form of property_address (see app.leads.address). Stored rather
    # than computed per query so the cross-brokerage property claim is one
    # indexed lookup instead of a scan.
    property_key = Column(String(500), nullable=True, index=True)
    # Bobbie autopilot. On by default for new outreach.
    ai_enabled = Column(Boolean, nullable=False, default=True)
    # Retained for existing rows; the simulated recipient has been removed.
    recipient_ai_enabled = Column(Boolean, nullable=False, default=False)
    # Who owns the next reply: 'bobbie' while she is driving, 'broker' once she
    # has stopped. A broker-owned thread never triggers an automatic reply.
    handled_by = Column(String(20), nullable=False, default='bobbie')
    # Approved lead facts Bobbie is allowed to ground her replies in (JSON text).
    lead_context = Column(Text, nullable=True)
    # The campaign that opened this thread, when one did. Null for a thread the
    # broker started by hand from the SMS tab.
    campaign_id = Column(Integer, ForeignKey('campaigns.id'), nullable=True, index=True)
    lead_status = Column(String(50), nullable=False, default='processing')
    queue_status = Column(String(50), nullable=False, default='idle')
    dnc_alert = Column(Boolean, nullable=False, default=False)
    meeting_booked = Column(Boolean, nullable=False, default=False)
    # The Follow-ups decision on a lead who replied: 'pending' until the
    # assignee accepts or declines it.
    followup_state = Column(String(20), nullable=False, default='pending')
    # Persisted Bobbie no-response cadence. A null due time means no proactive
    # follow-up is scheduled (owner replied, human takeover, or terminal state).
    followup_attempt_count = Column(Integer, nullable=False, default=0)
    # Provider submission retries for the currently due follow-up. This is
    # separate from followup_attempt_count, which counts accepted cadence texts.
    followup_retry_count = Column(Integer, nullable=False, default=0)
    followup_last_failure_code = Column(String(50), nullable=True)
    followup_last_http_status = Column(Integer, nullable=True)
    followup_last_failure_reason = Column(Text, nullable=True)
    followup_started_at = Column(DateTime, nullable=True)
    next_followup_at = Column(DateTime, nullable=True, index=True)
    final_followup_sent_at = Column(DateTime, nullable=True)
    dead_at = Column(DateTime, nullable=True)
    processed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship('User')

class Message(Base):
    __tablename__ = 'messages'
    __table_args__ = (
        Index('ix_messages_conversation_direction', 'conversation_id', 'direction'),
        Index('ix_messages_conversation_created', 'conversation_id', 'created_at', 'id'),
    )

    id = Column(Integer, primary_key=True, index=True)

    conversation_id = Column(
        Integer,
        ForeignKey('conversations.id'),
        index=True,
    )

    direction = Column(String(20))

    from_number = Column(String(50))
    to_number = Column(String(50))

    text = Column(Text)
    status = Column(String(50))
    event_type = Column(String(100), index=True)

    # NEW:
    # Exact human user who sent this message.
    # NULL for AI, customer, system and historical messages.
    sender_user_id = Column(
        Integer,
        ForeignKey('users.id'),
        nullable=True,
        index=True,
    )

    campaign_id = Column(
        Integer,
        ForeignKey('campaigns.id'),
        nullable=True,
        index=True,
    )

    property_key = Column(
        String(500),
        nullable=True,
        index=True,
    )

    telnyx_id = Column(
        String(128),
        nullable=True,
        index=True,
    )

    # Telnyx includes carrier error details on finalized delivery callbacks.
    # Keep them with the message so the UI can explain a failure instead of
    # incorrectly presenting the conversation as merely awaiting a reply.
    failure_code = Column(String(50), nullable=True)
    provider_http_status = Column(Integer, nullable=True)
    failure_reason = Column(Text, nullable=True)

    created_at = Column(
        DateTime,
        default=datetime.utcnow,
        index=True,
    )

    conversation = relationship('Conversation')

    sender_user = relationship(
        'User',
        foreign_keys=[sender_user_id],
    )


class InboundSmsEvent(Base):
    """One row per inbound Telnyx message, so a redelivered webhook is handled once.

    The unique key is the provider message ID together with the sender, so an
    unrelated message is never mistaken for a duplicate. ``status`` is
    ``processing`` while a request owns the event, ``failed`` when processing
    raised (a retry may take it over), and ``processed`` once every follow-up
    step has run. ``message_id`` has no foreign key so deleting a conversation's
    messages is never blocked.
    """

    __tablename__ = 'inbound_sms_events'
    __table_args__ = (
        UniqueConstraint(
            'provider_message_id',
            'from_number',
            name='uq_inbound_sms_events_provider_from',
        ),
    )

    id = Column(Integer, primary_key=True)
    provider_message_id = Column(String(128), nullable=False)
    from_number = Column(String(50), nullable=False)
    conversation_id = Column(Integer, nullable=True)
    message_id = Column(Integer, nullable=True)
    status = Column(String(20), nullable=False)
    attempts = Column(Integer, nullable=False, default=1)
    last_error = Column(String(500), nullable=True)
    claimed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    processed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Booking(Base):
    __tablename__ = 'bookings'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), index=True)
    phone = Column(String(50))
    name = Column(String(255), nullable=True)
    title = Column(String(255))
    location_address = Column(String(500), nullable=True)
    start_at = Column(DateTime)
    end_at = Column(DateTime)
    join_token = Column(String(128))
    created_at = Column(DateTime, default=datetime.utcnow)

class Campaign(Base):
    """A named batch of outreach: one message template sent to many leads.

    A campaign is drafted before it is sent. `create campaign` on a selection
    in the Lead Pool creates a draft holding those leads, and the broker names
    it and writes the opening message in the Campaigns tab. Sending renders the
    template once per lead and opens each conversation in user-handled mode.

    The template is the broker's own copy, with `{{token}}` placeholders that
    app.leads.template fills from the lead — the address and the reason differ
    per recipient, so the message cannot be a fixed string.
    """
    __tablename__ = 'campaigns'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    name = Column(String(200), nullable=False, default='')
    message_template = Column(Text, nullable=False, default='')
    # One reason for the whole batch, filling {{reason}} for every recipient.
    # Blank falls back to each lead's own signal, which is the right default
    # for a mixed selection but wrong for a set that shares one story.
    outreach_reason = Column(String(300), nullable=True)
    # Versioned JSON text for per-main-signal draft reasons. NULL identifies a
    # legacy campaign and preserves its established campaign-wide precedence.
    reason_groups = Column(Text, nullable=True)
    experiment_id = Column(Integer, ForeignKey('experiments.id'), nullable=True, index=True)
    experiment_variant = Column(String(80), nullable=True)
    # NULL for an ordinary campaign. 'individual' marks the one reserved
    # 'Individually contacted' bucket per brokerage, which collects every
    # message written to a single lead from the Lead Pool.
    kind = Column(String(24), nullable=True, index=True)
    followup_enabled = Column(Boolean, nullable=True)
    followup_template = Column(Text, nullable=True)
    followup_delay_hours = Column(Float, nullable=True)
    # 'draft' before enqueue, 'sending' while durable jobs run, 'sent' once all
    # jobs are terminal. A non-draft campaign never submits twice.
    status = Column(String(20), nullable=False, default='draft')
    sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship('User')


class Experiment(Base):
    """One A/B/n test whose variants are implemented by ordinary campaigns."""
    __tablename__ = 'experiments'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    goal_notes = Column(Text, nullable=True)
    test_dimension = Column(String(40), nullable=False)
    test_dimension_other = Column(String(200), nullable=True)
    winner_metric = Column(String(40), nullable=False)
    allocation_mode = Column(String(20), nullable=False, default='balanced')
    timezone = Column(String(100), nullable=False)
    scheduled_at = Column(DateTime, nullable=False, index=True)
    status = Column(String(24), nullable=False, default='scheduled', index=True)
    variant_config = Column(Text, nullable=False, default='[]')
    campaign_ids = Column(Text, nullable=False, default='[]')
    total_leads = Column(Integer, nullable=False, default=0)
    expected_max_cost = Column(Float, nullable=False, default=0)
    error = Column(Text, nullable=True)
    launched_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    user = relationship('User')


class OutboundSmsJob(Base):
    """Durable hand-off between campaign validation and provider submission."""
    __tablename__ = 'outbound_sms_jobs'
    __table_args__ = (
        Index('ix_outbound_sms_jobs_ready', 'status', 'available_at'),
    )

    id = Column(Integer, primary_key=True)
    # One campaign may enqueue a lead only once, even if an HTTP request is
    # repeated or two API instances race.
    job_key = Column(String(160), nullable=False, unique=True, index=True)
    campaign_id = Column(Integer, ForeignKey('campaigns.id'), nullable=False, index=True)
    # Campaign finalization deletes generated provider-contact leads, and a
    # broker may delete a thread's messages; PostgreSQL enforces both keys.
    lead_id = Column(Integer, ForeignKey('leads.id', ondelete='CASCADE'),
                     nullable=False, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    message_id = Column(Integer, ForeignKey('messages.id', ondelete='SET NULL'),
                        nullable=True, unique=True)
    to_number = Column(String(50), nullable=False)
    property_key = Column(String(500), nullable=True)
    text = Column(Text, nullable=False, default='')
    # awaiting_lookup -> queued -> submitting -> accepted. Terminal alternatives
    # are skipped, failed, and uncertain (an ambiguous network timeout).
    status = Column(String(32), nullable=False, default='queued', index=True)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    claimed_at = Column(DateTime, nullable=True)
    worker_id = Column(String(80), nullable=True)
    telnyx_id = Column(String(128), nullable=True, index=True)
    last_error = Column(Text, nullable=True)
    error_code = Column(String(50), nullable=True)
    error_http_status = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class Lead(Base):
    """One prospect in a broker's lead pool, imported from a CSV.

    Owner and property come from the import; signals, score, stage and last
    activity are maintained by the system. A lead becomes a conversation when
    the broker adds it to a campaign, and `conversation_id` links the two.
    """
    __tablename__ = 'leads'
    __table_args__ = (
        Index('ix_leads_coordinates', 'latitude', 'longitude'),
        Index('ix_leads_campaign_main_signal', 'campaign_id', 'main_signal'),
        Index('ix_leads_user_campaign', 'user_id', 'campaign_id'),
    )
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    owner_name = Column(String(255))
    phone = Column(String(50), index=True)
    property_address = Column(String(500))
    area = Column(String(120))
    # Coordinates are populated asynchronously by app.location.worker.  They
    # belong to the lead (rather than a transient map response), so map views
    # never need to geocode while rendering.
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    geocoding_status = Column(String(24), nullable=False, default='pending', index=True)
    geocoding_provider = Column(String(50), nullable=True)
    geocoded_at = Column(DateTime, nullable=True)
    geocoding_error = Column(String(500), nullable=True)
    geocoding_retry_count = Column(Integer, nullable=False, default=0)
    normalized_address = Column(String(700), nullable=True)
    # Canonical signal keys, comma separated (see app.leads.catalog).
    signals = Column(String(500), nullable=False, default='')
    # One explicitly justified signal for campaign grouping. It never replaces
    # or reorders `signals`, which remains the Lead Pool's category contract.
    main_signal = Column(String(64), nullable=True)
    # single_signal, source_verified, or broker_selected.
    main_signal_basis = Column(String(24), nullable=True)
    # The vendor's own words for why this owner is being contacted. Bobbie uses
    # it verbatim rather than inventing a reason.
    outreach_reason = Column(String(300), nullable=True)
    # Property attributes from the import (JSON text): beds, baths, price, …
    details = Column(Text, nullable=True)
    score = Column(Integer, nullable=False, default=0)
    # Where this lead came from: 'csv_import' today; a future provider
    # integration (BatchData, PropertyRadar, DealMachine, ...) sets its own
    # value here rather than this being a fixed enum.
    source = Column(String(50), nullable=False, default='csv_import')
    # Set once the owner opts out anywhere; the lead can never be campaigned again.
    dnc = Column(Boolean, nullable=False, default=False)
    # Telnyx-verified line type (mobile, landline, voip, ...) of the number in
    # `phone_lookup_number`. A confirmed non-mobile number cannot get campaign
    # SMS, so the lead stays out of the pool until its phone changes.
    phone_line_type = Column(String(30), nullable=True)
    phone_lookup_number = Column(String(50), nullable=True)
    phone_lookup_at = Column(DateTime, nullable=True)
    conversation_id = Column(Integer, ForeignKey('conversations.id'), nullable=True, index=True)
    # The campaign this lead was last added to, draft or sent. A lead already
    # in a sent campaign is blocked from joining another, so in practice this
    # is the one campaign it belongs to.
    campaign_id = Column(Integer, ForeignKey('campaigns.id'), nullable=True, index=True)
    # A replied lead may be handed by its broker to one of that broker's agents.
    assigned_agent_id = Column(Integer, ForeignKey('users.id'), nullable=True, index=True)
    assignment_stage = Column(String(20), nullable=False, default='new')
    assignment_stage_changed_at = Column(DateTime, nullable=True)
    assignment_stage_seconds = Column(Text, nullable=False, default='{}')
    # When the broker last reached this lead from the SMS workspace.
    last_activity_at = Column(DateTime, nullable=True)
    refreshed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship('User', foreign_keys=[user_id])
    conversation = relationship('Conversation')
    assigned_agent = relationship('User', foreign_keys=[assigned_agent_id])


@event.listens_for(Lead, 'before_insert')
def _queue_new_lead_for_geocoding(_mapper, _connection, lead):
    from .location.queue import prepare_lead

    prepare_lead(lead)


@event.listens_for(Lead, 'before_update')
def _requeue_changed_lead_address(_mapper, _connection, lead):
    state = inspect(lead)
    if state.attrs.property_address.history.has_changes() or state.attrs.area.history.has_changes():
        from .location.queue import prepare_lead

        prepare_lead(lead)


class LeadEvent(Base):
    """One entry in a lead's history: a stage move, an assignment change, an
    AI/agent ownership handoff, or a notable activity (e.g. a meeting booked).

    Everything the timeline shows is a row here — there is no separate stage
    history table, so a lead visiting "assigned" twice (revoke, reassign)
    just adds two rows rather than overwriting one.
    """
    __tablename__ = 'lead_events'
    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey('leads.id'), nullable=False, index=True)
    # 'stage' | 'assignment' | 'ownership' | 'activity' — lets the UI pick an
    # icon/lane without parsing event_type.
    event_category = Column(String(20), nullable=False)
    # e.g. 'attached_to_campaign', 'assigned', 'revoked', 'reassigned',
    # 'stage_changed', 'handover_to_ai', 'handover_to_agent', 'meeting_booked'.
    event_type = Column(String(50), nullable=False)
    # Who caused it: 'system' | 'broker' | 'hob' | 'agent' | 'ai'.
    actor_type = Column(String(20), nullable=False, default='system')
    actor_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    # For assignment/reassignment: who the lead went to.
    target_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    from_value = Column(String(100), nullable=True)
    to_value = Column(String(100), nullable=True)
    reason = Column(Text, nullable=True)
    # Free-form JSON text for anything else worth keeping (e.g. campaign name).
    meta = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    lead = relationship('Lead')
    actor = relationship('User', foreign_keys=[actor_id])
    target = relationship('User', foreign_keys=[target_id])


class LoftyExport(Base):
    """One conversation's hand-off to Lofty CRM, and how far it got.

    One row per conversation (unique), so repeated clicks and retries resume
    the same export instead of creating another Lofty lead. ``lofty_lead_id`` is
    saved the moment Lofty returns it; a later mute or note failure resumes from
    ``step`` without touching the lead again. ``note_parts`` freezes the exact
    note texts on the first notes attempt so a retry sends identical parts, and
    ``note_ids`` records which parts Lofty has already stored.
    """
    __tablename__ = 'lofty_exports'
    __table_args__ = (
        UniqueConstraint('conversation_id', name='uq_lofty_exports_conversation'),
    )

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey('conversations.id', ondelete='CASCADE'),
                             nullable=False)
    lead_id = Column(Integer, nullable=True)  # ListingIQ lead behind the thread
    brokerage_id = Column(String(255), nullable=True, index=True)
    requested_by = Column(Integer, ForeignKey('users.id'), nullable=True)
    # e.g. 'api_key:spacematch' today, 'oauth:<agent>' once OAuth exists.
    connection_ref = Column(String(120), nullable=True)
    lofty_lead_id = Column(String(40), nullable=True, index=True)
    lead_action = Column(String(20), nullable=True)  # created | existing
    # pending | in_progress | completed | failed | needs_review
    status = Column(String(20), nullable=False, default='in_progress')
    # lead -> mute -> notes -> done
    step = Column(String(20), nullable=False, default='lead')
    revision = Column(Integer, nullable=False, default=1)
    mute_verified = Column(Boolean, nullable=False, default=False)
    summary = Column(Text, nullable=True)
    last_message_id = Column(Integer, nullable=True)
    note_parts = Column(Text, nullable=True)  # JSON list[str]
    note_ids = Column(Text, nullable=True)  # JSON list[str | None]
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    claimed_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class AiRun(Base):
    __tablename__ = 'ai_runs'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'))
    model = Column(String(255))
    prompt = Column(Text)
    result = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True)

    user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    device_id = Column(
        String(100),
        nullable=False,
        index=True,
    )

    endpoint = Column(
        Text,
        nullable=False,
        unique=True,
    )

    p256dh = Column(Text, nullable=False)
    auth = Column(Text, nullable=False)

    is_active = Column(
        Boolean,
        default=True,
        nullable=False,
    )
class BookingReminder(Base):
    __tablename__ = "booking_reminders"

    id = Column(
        Integer,
        primary_key=True,
    )

    # Keep
    booking_id = Column(
        Integer,
        ForeignKey(
            "bookings.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    # Keep
    user_id = Column(
        Integer,
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    reminder_type = Column(
        String(50),
        nullable=False,
    )

    # REMOVE individual index=True
    scheduled_for = Column(
        DateTime,
        nullable=False,
    )

    # REMOVE individual index=True
    status = Column(
        String(20),
        nullable=False,
        default="pending",
    )

    sent_at = Column(
        DateTime,
        nullable=True,
    )

    created_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    booking = relationship("Booking")
    user = relationship("User")

    # IMPORTANT INDEX FOR YOUR SCHEDULER QUERY
    __table_args__ = (
        Index(
            "ix_booking_reminders_status_scheduled_for",
            "status",
            "scheduled_for",
        ),
    )


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index('ix_notifications_user_read', 'user_id', 'is_read'),
    )

    # Primary key already indexed.
    id = Column(
        Integer,
        primary_key=True,
    )

    # Keep: useful for getting a user's notifications
    user_id = Column(
        Integer,
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    # Keep if notifications are looked up by booking
    booking_id = Column(
        Integer,
        ForeignKey(
            "bookings.id",
            ondelete="CASCADE",
        ),
        nullable=True,
        index=True,
    )

    reminder_id = Column(
        Integer,
        ForeignKey(
            "booking_reminders.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        unique=True,
    )

    type = Column(
        String(50),
        nullable=False,
    )

    title = Column(
        String(255),
        nullable=False,
    )

    message = Column(
        Text,
        nullable=False,
    )

    # Keep for now because you may query unread notifications.
    is_read = Column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
    )

    read_at = Column(
        DateTime,
        nullable=True,
    )

    action_url = Column(
        String(500),
        nullable=True,
    )
    conversation_id = Column(
    Integer,
    ForeignKey("conversations.id"),
    nullable=True,
    )

    unread_count = Column(
    Integer,
    nullable=False,
    default=1,
     )

    # Keep if notification history is ordered by created time.
    created_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )

    user = relationship("User")
    booking = relationship("Booking")
    reminder = relationship("BookingReminder")


# Register the bounded Persona models on the shared SQLAlchemy metadata. The
# import is intentionally last so the existing User model is already defined.
from .personas import models as persona_models  # noqa: F401
