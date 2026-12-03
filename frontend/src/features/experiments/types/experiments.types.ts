export type ExperimentVariantInput = {
  label: string;
  message_template: string;
  lead_ids: number[];
  followup_enabled: boolean;
  followup_template: string | null;
  followup_delay_hours: number | null;
};

export type ExperimentDimension = "tone" | "length" | "reason" | "open_question" | "other";

export type ExperimentCreateInput = {
  name: string;
  goal_notes: string;
  /** Comma-separated selected dimensions; the API stores the experiment definition verbatim. */
  test_dimension: string;
  test_dimension_other: string;
  winner_metric: "reply_rate" | "positive_response_rate";
  allocation_mode: "balanced" | "random";
  timezone: string;
  scheduled_at: string | null;
  launch_now?: boolean;
  variants: ExperimentVariantInput[];
};

export type ExperimentVariant = Omit<ExperimentVariantInput, "lead_ids"> & {
  campaign_id: number;
  lead_count: number;
  color_index: number;
  followup_editable?: boolean;
  followup_scheduled_at?: string | null;
  followup_analytics?: FollowupAnalytics;
};

export type FollowupAnalytics = {
  sent: number;
  replied: number;
  positive: number;
  pending: number;
  reply_rate: number | null;
  positive_reply_rate?: number | null;
  area_outcomes?: {
    key: string;
    label: string;
    outreached: number;
    replied: number;
    positive_replies: number;
  }[];
  send_history?: {
    event_type: string;
    sent_at: string | null;
    last_sent_at: string | null;
    count: number;
  }[];
};

export type ExperimentNotContacted = {
  lead_id: number;
  owner_name: string | null;
  property_address: string | null;
  variant: string;
  reason: string;
};

export type ExperimentFollowupUpdate = Pick<ExperimentVariantInput,
  "followup_enabled" | "followup_template" | "followup_delay_hours"
> & { send_now: boolean };

export type ExperimentFollowupPreview = {
  available: boolean;
  reached_count: number;
  unreplied_count: number;
  lead_id: number | null;
  owner_name: string | null;
  property_address: string | null;
  rendered_message: string;
};

export type Experiment = Omit<ExperimentCreateInput, "variants" | "launch_now" | "scheduled_at"> & {
  id: number;
  scheduled_at: string;
  status: "scheduled" | "launching" | "running" | "cancelled" | "failed";
  variants: ExperimentVariant[];
  campaign_ids: number[];
  total_leads: number;
  outreach_conversations: number;
  /** Populated by the experiment detail endpoint. */
  outreached_leads?: number;
  /** Populated by the experiment detail endpoint. */
  not_contacted?: ExperimentNotContacted[];
  followup_analytics?: FollowupAnalytics;
  /** True once every variant campaign has finished sending its queued outreach. */
  outreach_complete: boolean;
  expected_max_cost: number;
  error: string;
  launched_at: string | null;
  cancelled_at: string | null;
  created_at: string;
};
