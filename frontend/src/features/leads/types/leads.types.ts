/** A signal is why a property is worth a conversation (FSBO, probate, …). */
export type LeadSignal = {
  key: string;
  label: string;
};

/** Stages are derived by the backend; the broker never sets one by hand. */
export type LeadStage =
  | "dnc"
  | "in_campaign"
  | "needs_review"
  /** Telnyx confirmed the number is a landline or VoIP: it cannot be texted. */
  | "not_mobile"
  /** Confirmed non-mobile, but "fixed line or mobile" or with other numbers never checked. */
  | "maybe_mobile"
  /** Good number, but no property for the opening message to be about. */
  | "no_address"
  /** On a named contact list: reached by the team, never by a campaign. */
  | "direct_contact"
  | "ready";

/** One number an individual message was sent to, or could not be sent to. */
export type LeadMessageRecipient = {
  lead_id: number;
  phone: string;
  owner_name: string | null;
  conversation_id?: number;
  reason?: string;
};

export type LeadMessageResult = {
  campaign_id: number;
  campaign_name: string;
  text: string;
  started: LeadMessageRecipient[];
  skipped: LeadMessageRecipient[];
};

export type Lead = {
  id: number;
  owner_name: string | null;
  phone: string | null;
  phone_line_type?: string | null;
  phone_numbers: {
    phone: string;
    dnc: boolean;
    owner_name?: string;
    type?: string | null;
    carrier?: string | null;
    reachable?: boolean | null;
    lookup_status?: string;
    lookup_checked_at?: string | null;
  }[];
  property_address: string | null;
  area: string | null;
  latitude: number | null;
  longitude: number | null;
  geocoding_status: "pending" | "processing" | "success" | "failed" | "invalid_address";
  geocoding_provider: string | null;
  source: string;
  property_type: string | number | null;
  estimated_value: string | number | null;
  listing_price: string | number | null;
  signals: LeadSignal[];
  score: number;
  /** The reason shipped with the lead, if the import carried one. */
  outreach_reason: string | null;
  stage: LeadStage;
  last_activity_at: string | null;
  /** When Telnyx last checked the number's line type. */
  phone_lookup_at?: string | null;
  conversation_id: number | null;
  created_at: string | null;
};

/** The extra facts the details drawer shows on top of a pool row. */
export type LeadDetail = Lead & {
  refreshed_at: string | null;
  /** Property attributes from the import: beds, baths, price, … */
  details: Record<string, unknown>;
  score_breakdown: { label: string; points: number }[];
  conversation: {
    id: number;
    handled_by: "bobbie" | "broker";
    lead_status: string;
    meeting_booked: boolean;
    message_count: number;
    latest_message: string | null;
    latest_message_at: string | null;
  } | null;
};

/** One choice in the location filter, with how many leads it would show. */
export type LocationOption = {
  /** What the API expects back: "IL", "mattoon|IL", "61938". */
  key: string;
  label: string;
  /** Counted under the other two location filters, not this one's own. */
  count: number;
};

/** The location filter menu, rebuilt on every request as the filters narrow. */
export type LocationFacets = {
  states: LocationOption[];
  cities: LocationOption[];
  zips: LocationOption[];
};

export type LeadFacets = {
  total: number;
  signals: Record<string, number>;
  stages: Record<string, number>;
};

/** One row of a named contact list (GET /leads/contact-list). */
export type ContactListLead = {
  id: number;
  owner_name: string | null;
  phone: string | null;
  email: string | null;
  /** Buyer, Seller, … exactly as the imported file names it. */
  client_type: string | null;
  property_address: string | null;
  /** A listing the lead looked at, which is not their own property. */
  viewed_listing: string | null;
  area: string | null;
  briefing: string | null;
  /** Where the lead came in, e.g. a website form, as the file names it. */
  inquiry_source: string | null;
  dnc: boolean;
  /** Their text thread, when one exists. */
  conversation_id: number | null;
  last_activity_at: string | null;
  created_at: string | null;
  refreshed_at: string | null;
};

/** What the team may correct on a contact-list lead. */
export type ContactListEdit = Partial<Record<
  "owner_name" | "phone" | "email" | "client_type" | "property_address" | "area" | "briefing",
  string
>>;

export type LeadPoolResponse = {
  leads: Lead[];
  map: { mappable_count: number; pending_count: number; failed_count: number };
  facets: LeadFacets;
  /**
   * Counts for the Unreachable filters, which sit beside the pool, not in it.
   * Optional so a frontend deployed ahead of the API still renders.
   */
  unreachable?: { total: number; stages: Partial<Record<LeadStage, number>> };
  /** Named lists kept outside the pool. Optional for the same reason. */
  contact_lists?: { name: string; count: number }[];
  locations: LocationFacets;
  signal_catalog: LeadSignal[];
  stage_catalog: { key: LeadStage; label: string }[];
};

export type ImportPreview = {
  /** Identifies the file already staged on the server, so it uploads once. */
  token: string;
  /** Every column in the file, for the mapping dropdowns. */
  columns: string[];
  /** Which column was used for each field; null means none was found. */
  mapping: Record<string, string | null>;
  /** Columns treated as yes/no signal flags, keyed by signal. */
  signal_columns: Record<string, string>;
  /** Workbook sheets available for import; empty for CSV files. */
  worksheets: string[];
  /** The single worksheet currently represented by this preview. */
  selected_sheet: string | null;
  /** True when the file was read for a named contact list, not the pool. */
  contact_list?: boolean;
  total_rows: number;
  /** Readable rows remaining after existing and repeated phone numbers are removed. */
  importable: number;
  duplicate_count: number;
  warnings: string[];
  sample: {
    owner_name: string | null;
    phone: string | null;
    property_address: string | null;
    area: string | null;
    signals: string[];
    outreach_reason: string | null;
    details: Record<string, string>;
  }[];
};

export type LeadImportResult = {
  created: number;
  /** Set when the leads went to a contact list. */
  updated?: number;
  list_name?: string;
  total_rows: number;
  warnings: string[];
};

/** One entry in a lead's timeline — a stage move, assignment change, AI/agent
    ownership handoff, or notable activity. */
export type LeadEvent = {
  id: number;
  event_category: "stage" | "assignment" | "ownership" | "activity";
  event_type: string;
  actor_type: "system" | "broker" | "hob" | "agent" | "ai";
  actor_id: number | null;
  actor_name: string | null;
  target_id: number | null;
  target_name: string | null;
  from_value: string | null;
  to_value: string | null;
  reason: string | null;
  meta: Record<string, unknown> | null;
  created_at: string | null;
};

export type LeadHistory = {
  events: LeadEvent[];
};

export type LeadQuery = {
  search?: string;
  /** Street/address fragments entered through the place filter. */
  addresses?: string[];
  signals?: string[];
  stage?: string;
  /** USPS state codes. Each location filter narrows the pool on its own. */
  states?: string[];
  /** Town keys from the location facets, e.g. "mattoon|IL". */
  cities?: string[];
  zips?: string[];
  bounds?: MapBounds;
  polygon?: MapPoint[];
};

export type MapPoint = [latitude: number, longitude: number];

export type MapBounds = {
  north: number;
  south: number;
  east: number;
  west: number;
};

/** The real ZIP/city outline drawn on the map, as returned by /location/boundary. */
export type AreaGeometry =
  | { type: "Polygon"; coordinates: number[][][] }
  | { type: "MultiPolygon"; coordinates: number[][][][] };
