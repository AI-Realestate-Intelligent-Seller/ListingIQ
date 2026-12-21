/** A campaign is either still being written or already out the door. */
export type CampaignStatus = "draft" | "sending" | "sent";

/** One campaign with the numbers the overview reports on. */
export type Campaign = {
  id: number;
  name: string;
  message_template: string;
  /** One reason for the whole batch. Blank falls back to each lead's own signal. */
  outreach_reason: string;
  group_reason_mode: boolean;
  /**
   * "individual" marks the brokerage's one "Individually contacted" bucket,
   * which collects every message written to a single lead from the pool.
   * Absent or "" on an ordinary campaign.
   */
  kind?: string;
  status: CampaignStatus;
  sent_at: string | null;
  created_at: string | null;
  /** Unique property addresses held by the campaign. */
  recipients: number;
  /** Unique property addresses reached by an opening message. */
  delivered: number;
  /** Of those property addresses, the ones with an owner reply. */
  replied: number;
  /** Replied properties currently classified as interested or otherwise positive. */
  positive_replies: number;
  /** Selected property addresses still without a reply. */
  no_reply: number;
  /** Selected property addresses the send could not reach. */
  not_sent: number;
  broker_id: number | null;
  broker_name: string | null;
  broker_email: string | null;
  broker_role: string | null;
};

export type CampaignDistributionBucket = {
  key: string;
  label: string;
  count: number;
  share: number;
};

export type CampaignAudienceDistribution = {
  campaign_id: number;
  recipients: number;
  signals: CampaignDistributionBucket[];
  areas: CampaignDistributionBucket[];
  score_bands: CampaignDistributionBucket[];
  sources: CampaignDistributionBucket[];
  area_outcomes: {
    key: string;
    label: string;
    audience: number;
    outreached: number;
    replied: number;
    positive_replies: number;
  }[];
};

/** One weekday or week-of-month bucket of delivered campaign messages. */
export type CampaignTimingBucket = {
  key: number;
  label: string;
  detail: string;
  sent: number;
  initial: number;
  followup: number;
  /** Sends in this bucket that drew a reply. */
  replied: number;
  positive: number;
  /** Replies that arrived during this bucket, whichever day they answered. */
  replies_received: number;
  reply_rate: number | null;
  positive_rate: number | null;
};

export type CampaignTimingSummary = {
  totals: Omit<CampaignTimingBucket, "key" | "label" | "detail">;
  weekdays: CampaignTimingBucket[];
  weeks_of_month: CampaignTimingBucket[];
};

/** Top level covers every message; `by_kind` splits first outreach from follow-ups. */
export type CampaignTimingAnalysis = CampaignTimingSummary & {
  timezone: string;
  by_kind: { initial: CampaignTimingSummary; followup: CampaignTimingSummary };
};

/** One recipient of a draft, with the message they would actually receive. */
export type CampaignRecipient = {
  lead_id: number;
  owner_name: string | null;
  phone: string | null;
  property_address: string | null;
  area: string | null;
  /** Same shape the Lead Pool table renders. */
  signals: { key: string; label: string }[];
  /** Buyer, Seller… for a lead from a contact list. */
  client_type: string | null;
  main_signal: string | null;
  main_signal_basis: "single_signal" | "source_verified" | "broker_selected" | null;
  reason_source: "legacy" | "confirmed_group" | "vendor" | "catalog" | "needs_review" | null;
  needs_review: boolean;
  score: number;
  stage: string | null;
  last_activity_at: string | null;
  text: string;
  /** Past two SMS segments, so the composer can warn about the cost. */
  is_long: boolean;
  /** Set once sent: these leads are no longer in the pool, so open them here. */
  conversation_id: number | null;
  replied: boolean;
  delivery_status: string | null;
  delivery_failure_reason: string | null;
};

export type CampaignSkip = {
  lead_id: number;
  owner_name: string | null;
  reason: string;
};

export type CampaignPreview = {
  campaign_id: number;
  recipients: CampaignRecipient[];
  skipped: CampaignSkip[];
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  unresolved_main_signal_count: number;
  needs_review_count: number;
  reason_groups: CampaignReasonGroup[];
  /** Every valid Lead.signals category represented anywhere in this campaign. */
  signal_options: { key: string; label: string }[];
  /** Every client type in this campaign, from its contact-list leads. */
  client_types: string[];
  /** Set when the template will not render; Send stays disabled while it is. */
  template_error: string;
  /** Placeholder name → what it becomes, for the token help beside the editor. */
  tokens: Record<string, string>;
};

export type CampaignReasonGroup = {
  key: string;
  label: string;
  count: number;
  reason: string;
  confirmed: boolean;
};

export type CampaignFilters = {
  signals?: string[];
  no_signal?: boolean;
  client_type?: string;
  main_signal?: string;
  area?: string;
  search?: string;
};

export type CampaignSelection =
  | { mode: "ids"; lead_ids: number[]; filters?: never }
  | { mode: "filtered"; lead_ids?: never; filters: CampaignFilters }
  | { mode: "unresolved"; lead_ids?: never; filters?: never };

/** How much of a campaign carries one signal. */
export type CampaignSignalShare = {
  key: string;
  label: string;
  count: number;
  /** 0–1. A signal at or above 0.5 is what the set is about. */
  share: number;
};

export type CampaignReasonSuggestions = {
  signals: CampaignSignalShare[];
  suggestions: string[];
  /** Structured form; optional so older API deployments remain readable. */
  options?: {
    text: string;
    source: "preferred" | "ai" | "catalog";
  }[];
  /** "ai" when the configured provider phrased them, "catalog" for built-ins. */
  source: "ai" | "catalog";
  /** Why the catalog was used, when it was. Empty on the happy path. */
  note: string;
};

export type CampaignDetail = Campaign & {
  preview: CampaignPreview;
};

export type CampaignDraftResult = {
  campaign: CampaignDetail;
  /** Selected leads the draft could not take, each with the reason. */
  not_added: CampaignSkip[];
};

export type CampaignSendResult = {
  campaign_id: number;
  queued: number;
  started: { lead_id: number; owner_name: string | null; conversation_id: number; text: string }[];
  skipped: CampaignSkip[];
};
