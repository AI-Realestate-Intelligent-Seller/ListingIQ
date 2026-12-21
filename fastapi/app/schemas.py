from pydantic import BaseModel, EmailStr, Field, validator
from typing import List, Optional
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Roles a Head of Brokerage is allowed to hand out through an invitation.
INVITABLE_ROLES = ('broker', 'agent')

class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    full_name: Optional[str]
    timezone: Optional[str] = Field(default=None, max_length=100)

    @validator('timezone')
    def valid_timezone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError('Use a valid IANA timezone, such as Asia/Karachi.')
        return value

class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    first_name: str
    last_name: str
    brokerage_name: str
    is_head_or_owner: bool

class UserOut(BaseModel):
    id: int
    email: EmailStr
    full_name: Optional[str]
    first_name: Optional[str]
    last_name: Optional[str]
    brokerage_name: Optional[str]
    brokerage_id: Optional[str]
    is_head_or_owner: Optional[bool]
    is_verified: Optional[bool]
    is_active: Optional[bool]
    role: str
    created_at: Optional[datetime]
    timezone: Optional[str] = None

    class Config:
        orm_mode = True

class Token(BaseModel):
    access_token: str
    token_type: str = 'bearer'

class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = 'bearer'
    expires_in: int
    user: UserOut

class RefreshRequest(BaseModel):
    refresh_token: str

class ForgotPasswordRequest(BaseModel):
    email: EmailStr

class PasswordResetRequest(BaseModel):
    token: str = Field(min_length=1)
    password: str = Field(min_length=8)

class MessageResponse(BaseModel):
    message: str

class RegistrationResponse(BaseModel):
    message: str
    email: EmailStr

class InvitationCreate(BaseModel):
    email: EmailStr
    role: str
    broker_id: Optional[int] = None

    @validator('role')
    def role_must_be_invitable(cls, value: str) -> str:
        normalized = (value or '').strip().lower()
        if normalized not in INVITABLE_ROLES:
            raise ValueError('You can only invite an Area Broker or an Agent.')
        return normalized

class InvitationResponse(BaseModel):
    message: str

class DirectoryMemberResponse(BaseModel):
    id: int
    full_name: Optional[str]
    email: EmailStr
    role: str
    is_active: bool
    assigned_broker_id: Optional[int] = None

    class Config:
        orm_mode = True

class TeamDirectoryResponse(BaseModel):
    members: List[DirectoryMemberResponse]

class LeadAssignmentRequest(BaseModel):
    agent_id: Optional[int] = None

class LeadAssignmentStageRequest(BaseModel):
    stage: str

    @validator('stage')
    def stage_must_be_known(cls, value: str) -> str:
        normalized = (value or '').strip().lower().replace(' ', '_')
        allowed = {'new', 'processing', 'want_more_info', 'interested', 'ready_to_sell',
                   'location_discussion', 'not_interested', 'wrong_info', 'realtor', 'no_response', 'dnc'}
        if normalized not in allowed:
            raise ValueError('Choose New or a valid lead status.')
        return normalized

class InvitationValidationResponse(BaseModel):
    valid: bool
    email: Optional[EmailStr] = None
    role: Optional[str] = None
    role_label: Optional[str] = None
    brokerage_name: Optional[str] = None
    expires_at: Optional[datetime] = None
    message: Optional[str] = None

class InvitationAcceptRequest(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8)

    @validator('first_name', 'last_name')
    def name_must_not_be_blank(cls, value: str) -> str:
        cleaned = (value or '').strip()
        if not cleaned:
            raise ValueError('This field is required.')
        return cleaned

class InvitationAcceptResponse(AuthResponse):
    message: str

PHONE_PATTERN = r'^\+[1-9]\d{6,14}$'

class SmsConversationCreate(BaseModel):
    """Start a Bobbie outreach conversation for one property owner."""
    contact: str = Field(regex=PHONE_PATTERN, description='Owner phone number in E.164 format')
    name: str = Field(min_length=1, max_length=120)
    property_address: str = Field(min_length=1, max_length=300)
    outreach_reason: str = Field(min_length=1, max_length=300)
    # Bobbie sends the introduction and answers real inbound replies.
    ai_enabled: bool = True

class SmsConversationUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    property_address: Optional[str] = Field(None, max_length=300)
    ai_enabled: Optional[bool] = None

class SmsMessageOut(BaseModel):
    id: int
    direction: str
    from_number: Optional[str]
    to_number: Optional[str]
    text: Optional[str]
    status: Optional[str]
    failure_code: Optional[str] = None
    failure_reason: Optional[str] = None
    event_type: Optional[str]
    created_at: Optional[datetime]

    class Config:
        orm_mode = True

class SmsConversationOut(BaseModel):
    id: int
    # The lead pool row behind the thread, when it came from an import. Null for
    # a thread the broker started by hand, which has no property record to show.
    lead_id: Optional[int] = None
    contact: str
    name: Optional[str]
    property_address: Optional[str]
    ai_enabled: bool
    handled_by: str
    awaiting_broker_reply: bool
    lead_status: str
    queue_status: str
    dnc_alert: bool
    meeting_booked: bool
    sent_to_lofty: bool = False
    created_at: Optional[datetime]
    latest_message: Optional[str] = None
    latest_message_at: Optional[datetime] = None
    message_count: int = 0

    class Config:
        orm_mode = True

class SmsSendRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1600)

class SmsConversationCreated(BaseModel):
    conversation: SmsConversationOut
    started: bool
    text: Optional[str] = None

# Statuses the assignee may set by hand from the Follow-ups panel.
LEAD_STATUSES = ('processing', 'want_more_info', 'interested', 'ready_to_sell',
                 'location_discussion', 'not_interested', 'wrong_info', 'realtor', 'no_response', 'dnc')

# The decision recorded on a replied lead.
FOLLOWUP_STATES = ('pending', 'accepted', 'declined')

class FollowUpPropertyOut(BaseModel):
    lead_id: int
    address: Optional[str] = None
    area: Optional[str] = None
    campaign_id: Optional[int] = None
    campaign_name: Optional[str] = None
    signals: list[str] = Field(default_factory=list)

class FollowUpOut(BaseModel):
    """One conversation the owner has replied to, with the reason it is waiting."""
    id: int
    # The lead pool row behind the thread, for the property details panel.
    lead_id: Optional[int] = None
    # The campaign that opened this thread, when one did.
    campaign_id: Optional[int] = None
    campaign_name: Optional[str] = None
    contact: str
    name: Optional[str]
    property_address: Optional[str]
    area: Optional[str] = None
    properties: list[FollowUpPropertyOut] = Field(default_factory=list)
    has_multiple_properties: bool = False
    ai_enabled: bool
    handled_by: str
    awaiting_broker_reply: bool
    lead_status: str
    queue_status: str
    dnc_alert: bool
    meeting_booked: bool
    followup_state: str
    reason: str
    reason_label: str
    latest_outbound_status: Optional[str] = None
    latest_outbound_failure_reason: Optional[str] = None
    waiting_days: Optional[int] = None
    reply_count: int = 0
    message_count: int = 0
    first_reply_at: Optional[datetime] = None
    last_reply_at: Optional[datetime] = None
    latest_message: Optional[str] = None
    latest_message_at: Optional[datetime] = None
    created_at: Optional[datetime]

class FollowUpStateRequest(BaseModel):
    state: str

    @validator('state')
    def state_must_be_known(cls, value: str) -> str:
        normalized = (value or '').strip().lower()
        if normalized not in FOLLOWUP_STATES:
            raise ValueError(f"State must be one of: {', '.join(FOLLOWUP_STATES)}.")
        return normalized

class FollowUpStatusUpdate(BaseModel):
    lead_status: str

    @validator('lead_status')
    def status_must_be_known(cls, value: str) -> str:
        normalized = (value or '').strip().lower()
        if normalized not in LEAD_STATUSES:
            raise ValueError(f"Lead status must be one of: {', '.join(LEAD_STATUSES)}.")
        return normalized

class FollowUpAppointmentRequest(BaseModel):
    """Book one of the broker's open slots for this owner."""
    start_at: datetime
    end_at: datetime
    title: Optional[str] = Field(None, max_length=200)
    address: str = Field(..., min_length=5, max_length=500)
    # Text the owner the confirmation and the appointment map link.
    notify: bool = True
    # The booker's IANA timezone, so the owner's text matches the time they picked.
    timezone: Optional[str] = Field(None, max_length=64)

class FollowUpAppointmentResult(BaseModel):
    booking: dict
    notified: bool
    note: Optional[str] = None
    followup: FollowUpOut

class LeadDeleteRequest(BaseModel):
    """Remove one or more leads from the broker's pool.

    The ceiling is a guard against a runaway request, not a product limit:
    "select all" on a large pool must go through in one call. The service
    chunks the ids before they reach the database.
    """
    lead_ids: List[int] = Field(min_items=1, max_items=100_000)

class LeadCampaignRequest(BaseModel):
    """Hand a selection of leads to Bobbie as one outreach batch.

    The high request ceiling protects the API from a runaway payload; it is
    not a user-facing campaign-size limit.
    """
    lead_ids: List[int] = Field(min_items=1, max_items=100_000)
    # Optional: when blank, each lead's own signals supply the reason.
    outreach_reason: Optional[str] = Field(None, max_length=300)

class ContactListLeadUpdate(BaseModel):
    """Corrections to one lead on a contact list. Only the fields sent change."""
    owner_name: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    email: Optional[str] = Field(None, max_length=255)
    client_type: Optional[str] = Field(None, max_length=60)
    property_address: Optional[str] = Field(None, max_length=500)
    area: Optional[str] = Field(None, max_length=120)
    briefing: Optional[str] = Field(None, max_length=4000)

class LeadIndividualMessageRequest(BaseModel):
    """Text one lead directly from the Lead Pool, outside any campaign batch.

    `phones` chooses which of the lead's numbers to text; left out, every
    contactable number on the lead is messaged.
    """
    text: str = Field(min_length=1, max_length=1600)
    phones: Optional[List[str]] = Field(None, max_items=25)

class LeadIndividualMessageResult(BaseModel):
    campaign_id: int
    campaign_name: str
    text: str
    started: List[dict] = Field(default_factory=list)
    skipped: List[dict] = Field(default_factory=list)

class CampaignDraftRequest(BaseModel):
    """Turn a selection in the Lead Pool into a draft campaign to compose.

    The high request ceiling protects the API from a runaway payload; it is
    not a user-facing campaign-size limit.
    """
    lead_ids: List[int] = Field(min_items=1, max_items=100_000)
    name: Optional[str] = Field(None, max_length=200)
    message_template: Optional[str] = Field(None, max_length=1600)

class CampaignRandomDraftRequest(BaseModel):
    """Start a draft from a random sample of the current Lead Pool."""
    count: int = Field(ge=1, le=10_000)

class ExperimentVariantCreate(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    message_template: str = Field(min_length=1, max_length=1600)
    lead_ids: List[int] = Field(min_items=1, max_items=100_000)
    followup_enabled: bool = False
    followup_template: Optional[str] = Field(None, max_length=1600)
    followup_delay_hours: Optional[float] = Field(None, ge=1, le=720)

class ExperimentCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    goal_notes: Optional[str] = Field(None, max_length=4000)
    test_dimension: str = Field(min_length=1, max_length=40)
    test_dimension_other: Optional[str] = Field(None, max_length=200)
    winner_metric: str = Field(min_length=1, max_length=40)
    allocation_mode: str = Field(default='balanced', max_length=20)
    timezone: str = Field(min_length=1, max_length=100)
    scheduled_at: Optional[datetime] = None
    launch_now: bool = False
    variants: List[ExperimentVariantCreate] = Field(min_items=2, max_items=8)


class ExperimentFollowupUpdate(BaseModel):
    followup_enabled: bool
    followup_template: Optional[str] = Field(None, max_length=1600)
    followup_delay_hours: float = Field(default=48, ge=1, le=720)
    send_now: bool = False


class ExperimentFollowupPreviewRequest(BaseModel):
    followup_template: str = Field(min_length=1, max_length=1600)


class ExperimentFollowupPreview(BaseModel):
    available: bool
    reached_count: int = 0
    unreplied_count: int = 0
    lead_id: Optional[int] = None
    owner_name: Optional[str] = None
    property_address: Optional[str] = None
    rendered_message: str = ''


class ExperimentRandomLeadAdd(BaseModel):
    count: int = Field(ge=1, le=10_000)


class ExperimentRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)

class ExperimentOut(BaseModel):
    id: int
    name: str
    goal_notes: str = ''
    test_dimension: str
    test_dimension_other: str = ''
    winner_metric: str
    allocation_mode: str
    timezone: str
    scheduled_at: datetime
    status: str
    variants: List[dict] = Field(default_factory=list)
    campaign_ids: List[int] = Field(default_factory=list)
    total_leads: int = 0
    outreach_conversations: int = 0
    outreached_leads: int = 0
    not_contacted: List[dict] = Field(default_factory=list)
    followup_analytics: dict = Field(default_factory=dict)
    outreach_complete: bool = False
    expected_max_cost: float = 0
    error: str = ''
    launched_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    created_at: datetime

class CampaignReasonGroupUpdate(BaseModel):
    signal: str = Field(min_length=1, max_length=64)
    reason: str = Field(default='', max_length=300)
    confirmed: bool = False

class CampaignUpdateRequest(BaseModel):
    """Rename a campaign, rewrite its message or its reason, or all three."""
    name: Optional[str] = Field(None, max_length=200)
    message_template: Optional[str] = Field(None, max_length=1600)
    # Empty string is meaningful: it hands {{reason}} back to each lead's signal.
    outreach_reason: Optional[str] = Field(None, max_length=300)
    reason_group: Optional[CampaignReasonGroupUpdate] = None

class CampaignRecipientFilters(BaseModel):
    signals: List[str] = []
    no_signal: bool = False
    client_type: Optional[str] = Field(None, max_length=60)
    main_signal: Optional[str] = Field(None, max_length=64)
    area: Optional[str] = Field(None, max_length=120)
    search: Optional[str] = Field(None, max_length=200)

class CampaignRecipientSelection(BaseModel):
    mode: str
    lead_ids: List[int] = Field(default_factory=list, max_items=100_000)
    filters: CampaignRecipientFilters = CampaignRecipientFilters()

class CampaignMainSignalRequest(BaseModel):
    main_signal: str = Field(min_length=1, max_length=64)
    selection: CampaignRecipientSelection

class CampaignRemoveRecipientsRequest(BaseModel):
    selection: CampaignRecipientSelection

class CampaignReasonSuggestionRequest(BaseModel):
    signal: Optional[str] = Field(None, max_length=64)

class CampaignSignalShare(BaseModel):
    """How much of the campaign carries one signal."""
    key: str
    label: str
    count: int
    share: float

class CampaignReasonSuggestionOption(BaseModel):
    text: str
    source: str

class CampaignReasonSuggestions(BaseModel):
    """Reason wordings that fit what this set of leads has in common."""
    signals: List[CampaignSignalShare] = []
    suggestions: List[str] = []
    # Backward-compatible structured form for distinguishing curated and AI copy.
    options: List[CampaignReasonSuggestionOption] = []
    # 'ai' when the configured provider phrased them, 'catalog' for built-ins.
    source: str = 'catalog'
    # Why the catalog was used, when it was. Empty on the happy path.
    note: str = ''

class ReplySuggestions(BaseModel):
    """Draft next replies for a thread, grounded in its message history."""
    suggestions: List[str] = []
    # 'ai' when the configured provider drafted them, 'template' for built-ins.
    source: str = 'template'
    # Why the templates were used, when they were. Empty on the happy path.
    note: str = ''

class CampaignRecipient(BaseModel):
    """One lead of a campaign: what it would receive, or what it did receive.

    Carries the same fields the lead pool shows, because a campaigned lead is
    listed here instead of there and the table is the same table.
    """
    lead_id: int
    owner_name: Optional[str]
    phone: Optional[str]
    property_address: Optional[str]
    area: Optional[str] = None
    signals: List[dict] = []
    # Buyer, Seller... for a lead from a contact list.
    client_type: Optional[str] = None
    main_signal: Optional[str] = None
    main_signal_basis: Optional[str] = None
    reason_source: Optional[str] = None
    needs_review: bool = False
    score: int = 0
    stage: Optional[str] = None
    last_activity_at: Optional[datetime] = None
    text: str
    is_long: bool = False
    # Set once the campaign has been sent, so its leads can be opened from here
    # — they no longer appear in the lead pool.
    conversation_id: Optional[int] = None
    replied: bool = False
    delivery_status: Optional[str] = None
    delivery_failure_reason: Optional[str] = None

class CampaignSkip(BaseModel):
    lead_id: int
    owner_name: Optional[str]
    reason: str

class CampaignPreview(BaseModel):
    campaign_id: int
    recipients: List[CampaignRecipient]
    skipped: List[CampaignSkip]
    page: int = 1
    page_size: int = 20
    total_items: int = 0
    total_pages: int = 1
    unresolved_main_signal_count: int = 0
    needs_review_count: int = 0
    reason_groups: List[dict] = []
    signal_options: List[dict] = []
    client_types: List[str] = []
    # Set when the template will not render; the composer shows it and blocks Send.
    template_error: str = ''
    tokens: dict = {}

class CampaignOut(BaseModel):
    """A campaign and how its outreach is going."""
    id: int
    name: str
    message_template: str
    outreach_reason: str = ''
    group_reason_mode: bool = False
    kind: str = ''
    status: str
    sent_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    recipients: int = 0
    delivered: int = 0
    replied: int = 0
    positive_replies: int = 0
    no_reply: int = 0
    not_sent: int = 0
    broker_id: Optional[int] = None
    broker_name: Optional[str] = None
    broker_email: Optional[EmailStr] = None
    broker_role: Optional[str] = None

class CampaignDistributionBucket(BaseModel):
    key: str
    label: str
    count: int
    share: float

class CampaignAreaOutcome(BaseModel):
    key: str
    label: str
    audience: int = 0
    outreached: int = 0
    replied: int = 0
    positive_replies: int = 0

class CampaignAudienceDistribution(BaseModel):
    """The recipient mix behind one campaign experiment run."""
    campaign_id: int
    recipients: int = 0
    signals: List[CampaignDistributionBucket] = Field(default_factory=list)
    areas: List[CampaignDistributionBucket] = Field(default_factory=list)
    score_bands: List[CampaignDistributionBucket] = Field(default_factory=list)
    sources: List[CampaignDistributionBucket] = Field(default_factory=list)
    area_outcomes: List[CampaignAreaOutcome] = Field(default_factory=list)

class CampaignDetail(CampaignOut):
    preview: CampaignPreview

class CampaignDraftResult(BaseModel):
    # Campaign detail with the first 20-recipient preview page.
    campaign: CampaignDetail
    # Selected leads the draft could not take, each with the reason.
    not_added: List[CampaignSkip] = []

class TokenData(BaseModel):
    user_id: Optional[int]
    role: Optional[str]


class LoftySendRequest(BaseModel):
    """Send to Lofty: the reviewed (and possibly edited) summary.

    ``resync`` re-sends an already completed export as a new set of notes on the
    same Lofty lead. ``lofty_lead_id`` resolves an ambiguous match and must be
    one of the Lofty leads matching the owner's phone or email.
    """
    summary: Optional[str] = Field(None, max_length=20000)
    resync: bool = False
    lofty_lead_id: Optional[str] = Field(None, max_length=40, regex=r'^\d+$')
