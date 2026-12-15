"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { DateField } from "@/components/forms/date-field";
import { PopoverSelect } from "@/components/forms/popover-select";
import { RetrievalProgress } from "@/components/loading/retrieval-progress";
import { exportCampaignAnalysisReport, fetchCampaignAudienceAnalysis, listCampaignsWithProgress } from "@/features/campaigns/api/campaigns-api";
import type { Campaign, CampaignAudienceDistribution } from "@/features/campaigns/types/campaigns.types";
import { getBrokerageOverview } from "@/features/auth/api/auth-api";
import { readAuthSession } from "@/features/auth/lib/auth-storage";
import { endSession } from "@/features/auth/lib/session-guard";
import type { DashboardCommunicationTotals } from "@/features/auth/types/auth.types";
import { getBrokerOverview } from "@/features/assignments/api/assignments-api";
import { NotificationBell } from "@/features/dashboard/components/notification-bell";
import { dashboardPath } from "@/features/dashboard/components/dashboard-routes";
import { listExperiments } from "@/features/experiments/api/experiments-api";
import { ExperimentWorkspace } from "@/features/experiments/components/experiment-workspace";
import { ExperimentDetailMenu } from "@/features/experiments/components/experiment-detail-menu";
import { ExperimentFollowupEditor } from "@/features/experiments/components/experiment-followup-editor";
import { ExperimentRandomLeadEditor } from "@/features/experiments/components/experiment-random-lead-editor";
import { EXPERIMENT_STAGE_FILTERS, EXPERIMENT_STAGE_LABELS, experimentStage, experimentStageDescription, formatInTimeZone, parseServerDate, type ExperimentStage } from "@/features/experiments/lib/experiment-status";
import type { Experiment, FollowupAnalytics } from "@/features/experiments/types/experiments.types";
import { ApiRequestError } from "@/lib/api/http-client";
import type { QueryProgress } from "@/lib/api/query-progress";
import { downloadBlobFile } from "@/lib/download-file";

import { niceAxis, tickStyle } from "../lib/chart-axis";
import { OverallAnalysisPanel } from "./overall-analysis";
import { campaignMetrics, groupCampaignsByExperiment, type AnalysisMetrics, type TemplateVariant } from "../lib/campaign-analysis";

type AreaOutcome = { key: string; label: string; audience: number; outreached: number; replied: number; positive_replies: number };
type ComparisonItem = { title: string; message: string; campaigns: Campaign[]; timezone: string };
type DetailMode = "initial" | "followup";
type DetailChartMode = "overall" | "area";
type OutcomeSeries = { title: string; outreached: number; replied: number; positive: number };
type MessageHistoryItem = { label: string; sentAt: string | null; lastSentAt: string | null; count: number };
type VariantMessageHistory = { label: string; items: MessageHistoryItem[] };
type OutcomeFilter = "all" | "positive" | "replied" | "no_reply";
const CAMPAIGNS_PER_PAGE = 3;
const CHART_COLORS = ["#1f5c4d", "#b8863b", "#4d73a4", "#955f82", "#6f8248", "#b75d4d"];
const OUTCOME_FILTER_OPTIONS: ReadonlyArray<readonly [OutcomeFilter, string]> = [
  ["all", "All results"],
  ["positive", "Has positive replies"],
  ["replied", "Has any replies"],
  ["no_reply", "Outreached, no replies"],
];

function percent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function dateValue(value: string | null): Date | null {
  if (!value) return null;
  const stamp = new Date(/[Z+]/.test(value) ? value : `${value}Z`);
  return Number.isNaN(stamp.getTime()) ? null : stamp;
}

function formatSentAt(value: string | null, timezone: string): string {
  const stamp = dateValue(value);
  if (!stamp) return "Not sent";
  return stamp.toLocaleString([], { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit", timeZone: timezone });
}

function exampleMessage(template: string): string {
  const values: Record<string, string> = {
    first_name: "Alex", owner_name: "Alex Morgan", address: "123 Main Street", area: "Chicago",
    reason: "your property may be a good fit for a quick conversation.",
    brokerage: "Example Realty", agent_name: "Jordan Lee",
  };
  return template
    .replace(/\{\{\s*([A-Za-z_]+)\s*\}\}/g, (_match, token: string) => values[token.toLowerCase()] ?? "")
    .replace(/[ \t]+/g, " ")
    .replace(/\s+([,.?!])/g, "$1")
    .trim();
}

function toggleValue<T>(values: T[], value: T): T[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
}

function normalizedAreaLabel(label: string): string {
  const compact = label.trim().replace(/\s+/g, " ");
  if (!compact || compact !== compact.toUpperCase()) return compact;
  return compact.toLowerCase().replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
}

function areaOutcomes(campaignIds: number[], audienceByCampaign: Map<number, CampaignAudienceDistribution>): AreaOutcome[] {
  const combined = new Map<string, AreaOutcome>();
  for (const campaignId of campaignIds) {
    for (const area of audienceByCampaign.get(campaignId)?.area_outcomes ?? []) {
      const label = normalizedAreaLabel(area.label);
      const key = label.toLocaleLowerCase();
      const current = combined.get(key) ?? { key, label, audience: 0, outreached: 0, replied: 0, positive_replies: 0 };
      current.audience += area.audience;
      current.outreached += area.outreached;
      current.replied += area.replied;
      current.positive_replies += area.positive_replies;
      combined.set(key, current);
    }
  }
  const sorted = [...combined.values()].sort((a, b) => b.outreached - a.outreached || a.label.localeCompare(b.label));
  if (sorted.length <= 6) return sorted;
  const other = sorted.slice(5).reduce<AreaOutcome>((total, area) => ({
    ...total,
    audience: total.audience + area.audience,
    outreached: total.outreached + area.outreached,
    replied: total.replied + area.replied,
    positive_replies: total.positive_replies + area.positive_replies,
  }), { key: "__other__", label: "Other areas", audience: 0, outreached: 0, replied: 0, positive_replies: 0 });
  return [...sorted.slice(0, 5), other];
}

function combinedAreaOutcomes(rows: Array<Omit<AreaOutcome, "audience"> & { audience?: number }>): AreaOutcome[] {
  const combined = new Map<string, AreaOutcome>();
  for (const row of rows) {
    const label = normalizedAreaLabel(row.label);
    const key = label.toLocaleLowerCase();
    const current = combined.get(key) ?? { key, label, audience: 0, outreached: 0, replied: 0, positive_replies: 0 };
    current.audience += row.audience ?? row.outreached;
    current.outreached += row.outreached;
    current.replied += row.replied;
    current.positive_replies += row.positive_replies;
    combined.set(key, current);
  }
  const sorted = [...combined.values()].sort((a, b) => b.outreached - a.outreached || a.label.localeCompare(b.label));
  if (sorted.length <= 6) return sorted;
  const other = sorted.slice(5).reduce<AreaOutcome>((total, area) => ({
    ...total,
    audience: total.audience + area.audience,
    outreached: total.outreached + area.outreached,
    replied: total.replied + area.replied,
    positive_replies: total.positive_replies + area.positive_replies,
  }), { key: "__other__", label: "Other areas", audience: 0, outreached: 0, replied: 0, positive_replies: 0 });
  return [...sorted.slice(0, 5), other];
}

function MetricStrip({ metrics }: { metrics: AnalysisMetrics }) {
  return <div className="analysis-metric-strip">
    <div><span>Outreached</span><strong>{metrics.delivered.toLocaleString()}</strong></div>
    <div><span>Replied</span><strong>{metrics.replied.toLocaleString()}</strong></div>
    <div><span>Not replied</span><strong>{Math.max(metrics.delivered - metrics.replied, 0).toLocaleString()}</strong></div>
    <div><span>Positive</span><strong>{metrics.positiveReplies.toLocaleString()}</strong></div>
    <div><span>Reply rate</span><strong>{percent(metrics.replyRate)}</strong></div>
    <div><span>Positive reply rate</span><strong>{percent(metrics.positiveReplyRate)}</strong></div>
  </div>;
}

const EMPTY_FOLLOWUP_ANALYTICS: FollowupAnalytics = {
  sent: 0, replied: 0, positive: 0, pending: 0, reply_rate: null,
};

function OutcomeMetricStrip({ outreached, replied, positive }: Omit<OutcomeSeries, "title">) {
  return <div className="analysis-metric-strip">
    <div><span>Outreached</span><strong>{outreached.toLocaleString()}</strong></div>
    <div><span>Replied</span><strong>{replied.toLocaleString()}</strong></div>
    <div><span>Not replied</span><strong>{Math.max(outreached - replied, 0).toLocaleString()}</strong></div>
    <div><span>Positive</span><strong>{positive.toLocaleString()}</strong></div>
    <div><span>Reply rate</span><strong>{percent(outreached ? replied / outreached : null)}</strong></div>
    <div><span>Positive reply rate</span><strong>{percent(outreached ? positive / outreached : null)}</strong></div>
  </div>;
}

function followupHistoryLabel(eventType: string): string {
  const attempt = eventType.match(/^ai\.followup\.(\d+)$/)?.[1];
  return attempt ? `Follow-up ${attempt}` : "Follow-up";
}

function MessageHistory({ kind, variants, timezone }: { kind: DetailMode; variants: VariantMessageHistory[]; timezone: string }) {
  return <section className="analysis-message-history" aria-label={`${kind === "initial" ? "Initial" : "Follow-up"} message history`}>
    <header><span>MESSAGE HISTORY</span><h3>When {kind === "initial" ? "initial" : "follow-up"} messages were sent</h3></header>
    <div>{variants.map((variant) => <article key={variant.label}><strong>{variant.label}</strong>{variant.items.length ? <ul>{variant.items.map((item, index) => {
      const first = formatSentAt(item.sentAt, timezone);
      const last = formatSentAt(item.lastSentAt, timezone);
      return <li key={`${item.label}-${item.sentAt ?? index}`}><div><b>{item.label}</b><small>{item.count.toLocaleString()} {item.count === 1 ? "message" : "messages"}</small></div><p>{first === last ? `Sent ${first}` : `Started ${first} · Last sent ${last}`}</p></li>;
    })}</ul> : <p>No sent-message history yet.</p>}</article>)}</div>
  </section>;
}

function AreaGroupedBarChart({ areas }: { areas: AreaOutcome[] }) {
  const series = [
    { key: "outreached", label: "Outreached", color: "#1f5c4d" },
    { key: "replied", label: "Replied", color: "#b8863b" },
    { key: "positive_replies", label: "Positive", color: "#955f82" },
  ] as const;
  const maximum = Math.max(1, ...areas.map((area) => area.outreached));
  const axis = niceAxis(maximum);
  const axisMaximum = axis.max;
  return <figure className="analysis-area-chart" aria-label="Grouped area results">
    <figcaption>{series.map((item) => <span key={item.key}><i style={{ background: item.color }} /><b>{item.label}</b></span>)}</figcaption>
    <div className="analysis-area-chart-body">
      <div className="analysis-area-chart-axis chart-axis" aria-hidden="true">{axis.ticks.map((tick) => <span key={tick.share} style={tickStyle(tick.share)}>{tick.label}</span>)}</div>
      <div className="analysis-area-chart-scroll">
        <div className="analysis-area-chart-plot" style={{ gridTemplateColumns: `repeat(${areas.length}, minmax(112px, 1fr))`, "--areas": areas.length } as CSSProperties}>
          {areas.map((area) => <div className="analysis-area-chart-cluster" key={area.key}>
            <div className="analysis-area-chart-bars">{series.map((item) => {
              const value = area[item.key];
              return <div className="analysis-area-chart-bar" key={item.key} aria-label={`${area.label}, ${item.label}: ${value.toLocaleString()}`}>
                <span>{value.toLocaleString()}</span><i style={{ height: `${(value / axisMaximum) * 100}%`, background: item.color }} />
              </div>;
            })}</div>
            <strong>{area.label}</strong>
          </div>)}
        </div>
      </div>
    </div>
  </figure>;
}

function VariantOutcomeChart({ series }: { series: OutcomeSeries[] }) {
  const categories = ["Outreached", "Replied", "Not replied", "Positive"];
  const values = series.map((item, index) => ({
    ...item,
    values: [item.outreached, item.replied, Math.max(item.outreached - item.replied, 0), item.positive],
    color: CHART_COLORS[index % CHART_COLORS.length],
  }));
  const maximum = Math.max(1, ...values.flatMap((item) => item.values));
  const axis = niceAxis(maximum);
  const axisMaximum = axis.max;
  return <figure className="analysis-clustered-chart" aria-label="Variant outcome comparison">
    <figcaption>{values.map((item) => <span key={item.title}><i style={{ background: item.color }} /><b>{item.title}</b><small>{percent(item.outreached ? item.replied / item.outreached : null)} reply · {percent(item.outreached ? item.positive / item.outreached : null)} positive</small></span>)}</figcaption>
    <div className="analysis-chart-body">
      <div className="analysis-chart-axis chart-axis" aria-hidden="true">{axis.ticks.map((tick) => <span key={tick.share} style={tickStyle(tick.share)}>{tick.label}</span>)}</div>
      <div className="analysis-chart-plot">
        {categories.map((category, categoryIndex) => <div className="analysis-chart-cluster" key={category}>
          <div className="analysis-chart-bars">{values.map((item) => {
            const value = item.values[categoryIndex];
            return <div className="analysis-chart-bar-wrap" key={item.title} aria-label={`${item.title}, ${category}: ${value.toLocaleString()}`}><span>{value.toLocaleString()}</span><i style={{ height: `${(value / axisMaximum) * 100}%`, background: item.color }} /></div>;
          })}</div>
          <strong>{category}</strong>
        </div>)}
      </div>
    </div>
  </figure>;
}

function comparisonValues(campaigns: Campaign[]) {
  const metrics = campaignMetrics(campaigns.filter((campaign) => campaign.status !== "draft"));
  return {
    metrics,
    values: [metrics.delivered, metrics.replied, Math.max(metrics.delivered - metrics.replied, 0), metrics.positiveReplies],
  };
}

function ClusteredBarChart({ items }: { items: ComparisonItem[] }) {
  const categories = ["Outreached", "Replied", "Not replied", "Positive"];
  const series = items.map((item, index) => ({ ...item, ...comparisonValues(item.campaigns), color: CHART_COLORS[index % CHART_COLORS.length] }));
  const maximum = Math.max(1, ...series.flatMap((item) => item.values));
  const axis = niceAxis(maximum);
  const axisMaximum = axis.max;
  return <figure className="analysis-clustered-chart" aria-label="Grouped outcome comparison">
    <figcaption>
      {series.map((item) => <span key={item.title}><i style={{ background: item.color }} /><b>{item.title}</b><small>{percent(item.metrics.replyRate)} reply rate</small></span>)}
    </figcaption>
    <div className="analysis-chart-body">
      <div className="analysis-chart-axis chart-axis" aria-hidden="true">{axis.ticks.map((tick) => <span key={tick.share} style={tickStyle(tick.share)}>{tick.label}</span>)}</div>
      <div className="analysis-chart-plot">
        {categories.map((category, categoryIndex) => <div className="analysis-chart-cluster" key={category}>
          <div className="analysis-chart-bars">
            {series.map((item) => {
              const value = item.values[categoryIndex];
              return <div className="analysis-chart-bar-wrap" key={item.title} aria-label={`${item.title}, ${category}: ${value.toLocaleString()}`}>
                <span>{value.toLocaleString()}</span>
                <i style={{ height: `${(value / axisMaximum) * 100}%`, background: item.color }} />
              </div>;
            })}
          </div>
          <strong>{category}</strong>
        </div>)}
      </div>
    </div>
  </figure>;
}

function ComparisonCard({ title, message, campaigns, timezone }: ComparisonItem) {
  return <article className="analysis-comparison-card">
    <div><span>{title}</span><small>{campaigns.length} campaign {campaigns.length === 1 ? "run" : "runs"}</small></div>
    <pre>{message}</pre>
    <p><b>Time zone:</b> {timezone}</p>
  </article>;
}

/**
 * A variant has a follow-up when one is configured or was already sent
 * (a follow-up can be switched off after it went out).
 */
function variantHasFollowup(variant: Experiment["variants"][number]): boolean {
  return variant.followup_enabled || (variant.followup_analytics?.sent ?? 0) > 0;
}

/** Narrowing set by clicking a performance card, separate from the page filters. */
type ListFocus = "outreached" | "positive" | "followups" | "followup_sent" | "followup_positive";
const LIST_FOCUS_LABELS: Record<ListFocus, string> = {
  outreached: "Experiments with outreach",
  positive: "Experiments with positive responses",
  followups: "Experiments with follow-ups",
  followup_sent: "Experiments with follow-ups sent",
  followup_positive: "Positive responses after follow-up",
};

/** An experiment with no delivered outreach yet still gets a list row and a detail card. */
function pendingExperimentEntry(experiment: Experiment): TemplateVariant {
  const messages = experiment.variants.map((variant) => ({ label: variant.label, template: variant.message_template, campaignId: variant.campaign_id }));
  return {
    key: `experiment:${experiment.id}`,
    experimentId: experiment.id,
    name: experiment.name,
    template: messages[0]?.template ?? "No message template yet",
    messages,
    campaigns: [],
    testedCampaigns: [],
    draftCampaigns: [],
    metrics: campaignMetrics([]),
    latestAt: (parseServerDate(experiment.launched_at) ?? parseServerDate(experiment.scheduled_at) ?? parseServerDate(experiment.created_at))?.getTime() ?? 0,
  };
}

function PendingExperimentDetail({ experiment }: { experiment: Experiment }) {
  const stage = experimentStage(experiment);
  const facts: [string, string][] = [
    [stage === "scheduled" ? "Launches" : "Launched", formatInTimeZone(experiment.launched_at ?? experiment.scheduled_at, experiment.timezone)],
    ["Groups", String(experiment.variants.length)],
    ["Leads selected", experiment.total_leads.toLocaleString()],
    ["Expected max cost", `$${experiment.expected_max_cost.toFixed(2)}`],
  ];
  return <>
    <section className={`analysis-pending-status ${stage}`} aria-label="Experiment status">
      <span className={`experiment-status ${stage}`}>{EXPERIMENT_STAGE_LABELS[stage]}</span>
      <p>{experimentStageDescription(experiment)}</p>
      {stage === "processing" || stage === "in_progress" ? <i className="analysis-pending-pulse" aria-hidden="true" /> : null}
    </section>
    <dl className="analysis-pending-facts">{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {experiment.goal_notes.trim() ? <section className="analysis-experiment-goal" aria-label="Experiment goal and notes"><span>GOAL / NOTES</span><p>{experiment.goal_notes}</p></section> : null}
    <section className="analysis-message-story">
      {experiment.variants.map((variant) => <div key={variant.campaign_id}>
        <span>{variant.label.toUpperCase()} · {variant.lead_count.toLocaleString()} {variant.lead_count === 1 ? "LEAD" : "LEADS"}</span>
        <pre>{variant.message_template}</pre>
        <small>Follow-up</small>
        <pre>{variant.followup_enabled && variant.followup_template?.trim() ? `After ${variant.followup_delay_hours ?? 48} hours without a reply: ${variant.followup_template}` : "No follow-up"}</pre>
      </div>)}
    </section>
    <p className="analysis-empty-note">Results, charts and campaign runs appear here once the first opening message is delivered.</p>
  </>;
}

export function AnalysisView() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const session = useMemo(() => readAuthSession(), []);
  const token = session?.access_token ?? "";
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [experiments, setExperiments] = useState<Experiment[]>([]);
  const [audiences, setAudiences] = useState<CampaignAudienceDistribution[]>([]);
  const [communicationTotals, setCommunicationTotals] = useState<DashboardCommunicationTotals | null>(null);
  const [activeTemplateKey, setActiveTemplateKey] = useState("");
  const [templateSelection, setTemplateSelection] = useState<string[]>([]);
  const [campaignSelection, setCampaignSelection] = useState<number[]>([]);
  const [campaignPage, setCampaignPage] = useState(1);
  const [compareMode, setCompareMode] = useState<"templates" | "campaigns">("templates");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>("all");
  const [isOutcomeFilterOpen, setIsOutcomeFilterOpen] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [draftCount, setDraftCount] = useState(0);
  const [performanceMode, setPerformanceMode] = useState<DetailMode>("initial");
  const [listFocus, setListFocus] = useState<ListFocus | null>(null);
  const browserRef = useRef<HTMLDivElement | null>(null);
  const [stageFilter, setStageFilter] = useState<ExperimentStage | "all">("all");
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");
  const [reportFormat, setReportFormat] = useState<"csv" | "xlsx" | null>(null);
  const [loadProgress, setLoadProgress] = useState<QueryProgress<Campaign[]> | null>(null);
  const [followupEditorExperimentId, setFollowupEditorExperimentId] = useState<number | null>(null);
  const [randomLeadEditorExperimentId, setRandomLeadEditorExperimentId] = useState<number | null>(null);
  const [detailMode, setDetailMode] = useState<DetailMode>("initial");
  const [detailChartMode, setDetailChartMode] = useState<DetailChartMode>("overall");
  const [detailPanelHeight, setDetailPanelHeight] = useState<number | null>(null);
  const outcomeFilterRef = useRef<HTMLDivElement | null>(null);
  const detailPanelRef = useRef<HTMLElement | null>(null);
  const analysisBase = pathname.match(/^(.*\/analysis)(?:\/|$)/)?.[1] ?? pathname;
  const analysisTail = pathname.slice(analysisBase.length).replace(/^\//, "").split("/").filter(Boolean);
  const routeSection = analysisTail[0];
  const routeId = analysisTail[1] ? decodeURIComponent(analysisTail[1]) : undefined;
  const comparisonType = routeSection === "comparison" && (analysisTail[1] === "campaigns" || analysisTail[1] === "experiments") ? analysisTail[1] : undefined;
  const comparisonIds = useMemo(() => (searchParams.get("ids") ?? "").split(",").map(Number).filter((id) => Number.isSafeInteger(id) && id > 0), [searchParams]);

  const showOverall = routeSection === "overall";
  const toggleOverall = useCallback(() => {
    router.push(showOverall ? analysisBase : `${analysisBase}/overall`, { scroll: false });
  }, [analysisBase, router, showOverall]);
  const handleUnauthorized = useCallback(() => {
    endSession();
    router.replace("/login?expired=1");
  }, [router]);

  const showDrafts = routeSection === "drafted";
  const openManagementRoute = useCallback((section: "drafted", id?: string) => {
    const suffix = id === undefined ? "" : `/${encodeURIComponent(id)}`;
    router.push(`${analysisBase}/${section}${suffix}`, { scroll: false });
  }, [analysisBase, router]);
  const closeDrafts = useCallback(() => {
    router.push(analysisBase, { scroll: false });
  }, [analysisBase, router]);
  const openExperimentDetail = useCallback((id: number) => {
    setDetailMode("initial");
    setDetailChartMode("overall");
    setStageFilter("all");
    router.push(`${analysisBase}/experiments/${id}`, { scroll: false });
  }, [analysisBase, router]);

  const load = useCallback(async () => {
    if (!token) return;
    setIsLoading(true);
    try {
      const overviewRequest = session?.user.role === "hob"
        ? getBrokerageOverview(token)
        : session?.user.role === "broker"
          ? getBrokerOverview(token)
          : Promise.resolve(null);
      const [campaignRows, audienceRows, experimentRows, overview] = await Promise.all([
        listCampaignsWithProgress(token, setLoadProgress), fetchCampaignAudienceAnalysis(token), listExperiments(token), overviewRequest,
      ]);
      setCampaigns(campaignRows);
      setAudiences(audienceRows);
      setExperiments(experimentRows);
      setCommunicationTotals(overview);
      setErrorMessage("");
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 401) {
        endSession();
        router.replace("/login?expired=1");
        return;
      }
      setErrorMessage(error instanceof Error ? error.message : "Could not load campaign analysis.");
    } finally {
      setIsLoading(false);
    }
  }, [router, session?.user.role, token]);

  useEffect(() => {
    // Mounting this workspace starts the same remote campaign query used by Campaigns.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  /** Re-reads campaign results in the background, without the loading screen. */
  const refreshCampaigns = useCallback(async () => {
    if (!token) return;
    try {
      const [campaignRows, audienceRows] = await Promise.all([listCampaignsWithProgress(token, () => undefined), fetchCampaignAudienceAnalysis(token)]);
      setCampaigns(campaignRows);
      setAudiences(audienceRows);
    } catch {
      // A failed background refresh keeps the results already on screen.
    }
  }, [token]);
  const experimentsRef = useRef<Experiment[]>([]);
  useEffect(() => { experimentsRef.current = experiments; }, [experiments]);
  const lastCampaignRefreshRef = useRef(0);
  const handleExperimentsChange = useCallback((items: Experiment[]) => {
    const previous = new Map(experimentsRef.current.map((item) => [item.id, item]));
    setExperiments(items);
    // Launch progress moves experiments from "pending" into real results, so
    // results are refreshed on each stage change and, while sending, at most twice a minute.
    const stageChanged = items.some((item) => { const before = previous.get(item.id); return before !== undefined && experimentStage(before) !== experimentStage(item); });
    const sending = items.some((item) => { const before = previous.get(item.id); return before !== undefined && before.outreach_conversations !== item.outreach_conversations; });
    const now = Date.now();
    if (stageChanged || (sending && now - lastCampaignRefreshRef.current > 30_000)) {
      lastCampaignRefreshRef.current = now;
      void refreshCampaigns();
    }
  }, [refreshCampaigns]);

  useEffect(() => {
    const detail = detailPanelRef.current;
    if (!detail) {
      setDetailPanelHeight(null);
      return;
    }
    const updateHeight = () => {
      const height = Math.ceil(detail.getBoundingClientRect().height);
      if (height > 0) setDetailPanelHeight(height);
    };
    updateHeight();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(updateHeight);
    observer?.observe(detail);
    window.addEventListener("resize", updateHeight);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", updateHeight);
    };
  }, [activeTemplateKey]);

  // Analysis starts only after real outreach. Drafts and zero-delivery runs stay in Campaigns.
  const analyzedCampaigns = useMemo(
    () => campaigns.filter((campaign) => campaign.delivered > 0),
    [campaigns],
  );
  const filteredCampaigns = useMemo(() => analyzedCampaigns.filter((campaign) => {
    const sentAt = dateValue(campaign.sent_at);
    if (dateFrom && (!sentAt || sentAt < new Date(`${dateFrom}T00:00:00`))) return false;
    if (dateTo && (!sentAt || sentAt > new Date(`${dateTo}T23:59:59.999`))) return false;
    if (outcomeFilter === "positive" && campaign.positive_replies === 0) return false;
    if (outcomeFilter === "replied" && campaign.replied === 0) return false;
    if (outcomeFilter === "no_reply" && campaign.replied > 0) return false;
    return true;
  }), [analyzedCampaigns, dateFrom, dateTo, outcomeFilter]);
  const filtersActive = Boolean(dateFrom || dateTo || outcomeFilter !== "all");
  const allVariants = useMemo(() => groupCampaignsByExperiment(analyzedCampaigns, experiments), [analyzedCampaigns, experiments]);
  const experimentById = useMemo(() => new Map(experiments.map((experiment) => [experiment.id, experiment])), [experiments]);
  // Launched experiments without delivered outreach (scheduled, processing, failed, just started).
  const pendingEntries = useMemo(() => {
    const analyzedKeys = new Set(allVariants.map((variant) => variant.key));
    return experiments
      .filter((experiment) => experiment.status !== "cancelled" && !analyzedKeys.has(`experiment:${experiment.id}`))
      .map(pendingExperimentEntry);
  }, [allVariants, experiments]);
  const experimentNumberByKey = useMemo(() => {
    const result = new Map<string, number>();
    const entries = [...allVariants, ...pendingEntries];
    let legacyNumber = Math.max(0, ...entries.map((variant) => variant.experimentId ?? 0)) + 1;
    [...entries].sort((a, b) => a.latestAt - b.latestAt).forEach((variant) => {
      result.set(variant.key, variant.experimentId ?? legacyNumber++);
    });
    return result;
  }, [allVariants, pendingEntries]);
  const variants = useMemo(() => groupCampaignsByExperiment(filteredCampaigns, experiments), [filteredCampaigns, experiments]);
  const filteredPending = useMemo(() => pendingEntries.filter((entry) => {
    // Nothing has been delivered yet, so any reply-result filter excludes these.
    if (outcomeFilter !== "all") return false;
    const experiment = entry.experimentId ? experimentById.get(entry.experimentId) : undefined;
    const when = parseServerDate(experiment?.launched_at ?? experiment?.scheduled_at);
    if (dateFrom && (!when || when < new Date(`${dateFrom}T00:00:00`))) return false;
    if (dateTo && (!when || when > new Date(`${dateTo}T23:59:59.999`))) return false;
    return true;
  }), [dateFrom, dateTo, experimentById, outcomeFilter, pendingEntries]);
  const stageOf = useCallback((entry: TemplateVariant): ExperimentStage | null => {
    const experiment = entry.experimentId ? experimentById.get(entry.experimentId) : undefined;
    return experiment ? experimentStage(experiment) : null;
  }, [experimentById]);
  const unfilteredEntryCount = variants.length + filteredPending.length;
  const listEntries = useMemo(() => [...variants, ...filteredPending]
    .filter((entry) => stageFilter === "all" || stageOf(entry) === stageFilter)
    .filter((entry) => {
      if (!listFocus) return true;
      if (listFocus === "outreached") return entry.metrics.delivered > 0;
      if (listFocus === "positive") return entry.metrics.positiveReplies > 0;
      const experiment = entry.experimentId ? experimentById.get(entry.experimentId) : undefined;
      if (!experiment) return false;
      // Only the campaign runs matching the page filters count, like the card totals.
      const campaignIds = new Set(entry.campaigns.map((campaign) => campaign.id));
      const groups = experiment.variants.filter((variant) => campaignIds.has(variant.campaign_id));
      if (listFocus === "followups") return groups.some(variantHasFollowup);
      if (listFocus === "followup_sent") return groups.some((variant) => (variant.followup_analytics?.sent ?? 0) > 0);
      return groups.some((variant) => (variant.followup_analytics?.positive ?? 0) > 0);
    })
    .sort((a, b) => b.latestAt - a.latestAt || a.key.localeCompare(b.key)), [experimentById, filteredPending, listFocus, stageFilter, stageOf, variants]);
  const audienceByCampaign = useMemo(() => new Map(audiences.map((audience) => [audience.campaign_id, audience])), [audiences]);
  const localTimezone = useMemo(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", []);
  const timezoneByCampaign = useMemo(() => {
    const result = new Map<number, string>();
    for (const experiment of experiments) {
      for (const campaignId of experiment.campaign_ids) result.set(campaignId, experiment.timezone);
    }
    return result;
  }, [experiments]);
  // "/launched/:id" links from before the list merge open the same detail card.
  const routedExperimentId = routeSection === "experiments" || routeSection === "launched" ? Number(routeId) : 0;
  const routedVariant = Number.isSafeInteger(routedExperimentId) && routedExperimentId > 0
    ? listEntries.find((variant) => experimentNumberByKey.get(variant.key) === routedExperimentId)
    : undefined;
  // A tap selects immediately; the URL follows a moment later and wins again on back/forward.
  const activeVariant = listEntries.find((variant) => variant.key === activeTemplateKey) ?? routedVariant ?? listEntries[0];
  const activeIsPending = Boolean(activeVariant && activeVariant.campaigns.length === 0);
  const activeStage = activeVariant ? stageOf(activeVariant) : null;
  const activeExperiment = activeVariant?.experimentId
    ? experiments.find((experiment) => experiment.id === activeVariant.experimentId)
    : undefined;
  const activeDetailMode: DetailMode = activeExperiment ? detailMode : "initial";
  const activeAreas = activeVariant ? areaOutcomes(activeVariant.campaigns.map((campaign) => campaign.id), audienceByCampaign) : [];
  const initialVariantSeries = activeExperiment?.variants.map((variant) => {
    const metrics = campaignMetrics(activeVariant?.campaigns.filter((campaign) => campaign.id === variant.campaign_id) ?? []);
    return { title: variant.label, outreached: metrics.delivered, replied: metrics.replied, positive: metrics.positiveReplies };
  }) ?? [];
  const followupVariantSeries = activeExperiment?.variants.map((variant) => {
    const metrics = variant.followup_analytics ?? EMPTY_FOLLOWUP_ANALYTICS;
    return { title: variant.label, outreached: metrics.sent, replied: metrics.replied, positive: metrics.positive };
  }) ?? [];
  const activeFollowupMetrics = activeExperiment?.followup_analytics ?? EMPTY_FOLLOWUP_ANALYTICS;
  const initialMessageHistory: VariantMessageHistory[] = activeExperiment?.variants.map((variant) => {
    const campaign = activeVariant?.campaigns.find((item) => item.id === variant.campaign_id);
    return { label: variant.label, items: campaign?.sent_at ? [{ label: "Initial outreach", sentAt: campaign.sent_at, lastSentAt: campaign.sent_at, count: campaign.delivered }] : [] };
  }) ?? [];
  const followupMessageHistory: VariantMessageHistory[] = activeExperiment?.variants.map((variant) => ({
    label: variant.label,
    items: (variant.followup_analytics?.send_history ?? []).map((item) => ({
      label: followupHistoryLabel(item.event_type), sentAt: item.sent_at,
      lastSentAt: item.last_sent_at, count: item.count,
    })),
  })) ?? [];
  const followupAreas = combinedAreaOutcomes(activeExperiment?.followup_analytics?.area_outcomes ?? []);

  const routedKey = routedVariant?.key;
  useEffect(() => {
    // Browser navigation to another experiment URL replaces the tapped selection.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (routedKey) setActiveTemplateKey(routedKey);
  }, [routedKey]);
  useEffect(() => {
    if ((routeSection !== "experiments" && routeSection !== "launched") || !routedVariant) return;
    detailPanelRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [routeSection, routedExperimentId, routedVariant]);
  const campaignPages = Math.max(1, Math.ceil((activeVariant?.campaigns.length ?? 0) / CAMPAIGNS_PER_PAGE));
  const currentCampaignPage = Math.min(campaignPage, campaignPages);
  const visibleCampaigns = activeVariant?.campaigns.slice(
    (currentCampaignPage - 1) * CAMPAIGNS_PER_PAGE,
    currentCampaignPage * CAMPAIGNS_PER_PAGE,
  ) ?? [];
  const testedCampaigns = filteredCampaigns;
  const overall = campaignMetrics(testedCampaigns);
  const followupOverview = useMemo(() => {
    const includedCampaigns = new Set(filteredCampaigns.map((campaign) => campaign.id));
    const hasFollowup = variantHasFollowup;
    const followupVariants = experiments.flatMap((experiment) => experiment.variants)
      .filter((variant) => includedCampaigns.has(variant.campaign_id) && hasFollowup(variant));
    const experimentCount = experiments.filter((experiment) => experiment.variants.some((variant) => includedCampaigns.has(variant.campaign_id) && hasFollowup(variant))).length;
    const totals = followupVariants
      .reduce((sum, variant) => {
        const metrics = variant.followup_analytics ?? EMPTY_FOLLOWUP_ANALYTICS;
        sum.sent += metrics.sent;
        sum.replied += metrics.replied;
        sum.positive += metrics.positive;
        sum.pending += metrics.pending;
        return sum;
      }, { sent: 0, replied: 0, positive: 0, pending: 0 });
    return {
      ...totals,
      experiments: experimentCount,
      campaigns: followupVariants.length,
      reply_rate: totals.sent ? totals.replied / totals.sent : null,
      positive_reply_rate: totals.sent ? totals.positive / totals.sent : null,
      area_outcomes: [],
    };
  }, [experiments, filteredCampaigns]);
  const dashboardSummary = filtersActive ? null : communicationTotals;
  const summaryCampaigns = dashboardSummary?.total_campaigns ?? filteredCampaigns.length;
  const summaryOutreached = dashboardSummary?.total_leads_outreached ?? overall.delivered;
  const summaryReplied = dashboardSummary?.total_leads_replied ?? overall.replied;
  const summaryPositive = dashboardSummary?.total_positive_leads ?? overall.positiveReplies;
  const summaryReplyRate = summaryOutreached ? summaryReplied / summaryOutreached : null;
  const comparedTemplates = templateSelection.map((key) => variants.find((variant) => variant.key === key)).filter((variant): variant is TemplateVariant => Boolean(variant));
  const comparedCampaigns = campaignSelection.map((id) => filteredCampaigns.find((campaign) => campaign.id === id)).filter((campaign): campaign is Campaign => Boolean(campaign));
  const templateComparisonItems = comparedTemplates.map((variant) => ({
    title: variant.name, message: variant.messages.map((item) => `${item.label}: ${item.template}`).join("\n\n"), campaigns: variant.campaigns,
    timezone: variant.campaigns.map((campaign) => timezoneByCampaign.get(campaign.id)).find(Boolean) ?? localTimezone,
  }));
  const campaignComparisonItems = comparedCampaigns.map((campaign) => ({
    title: campaign.name, message: campaign.message_template, campaigns: [campaign],
    timezone: timezoneByCampaign.get(campaign.id) ?? localTimezone,
  }));

  useEffect(() => {
    if (!comparisonType) return;
    if (comparisonType === "experiments") {
      const keys = variants
        .filter((variant) => comparisonIds.includes(experimentNumberByKey.get(variant.key) ?? 0))
        .map((variant) => variant.key);
      // The comparison URL is the source of truth after refresh/back/forward.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setCompareMode("templates");
      setTemplateSelection(keys);
    } else {
      setCompareMode("campaigns");
      setCampaignSelection(comparisonIds.filter((id) => filteredCampaigns.some((campaign) => campaign.id === id)));
    }
  }, [comparisonIds, comparisonType, experimentNumberByKey, filteredCampaigns, variants]);

  useEffect(() => {
    if (!isOutcomeFilterOpen) return;
    const close = (event: PointerEvent) => {
      if (!outcomeFilterRef.current?.contains(event.target as Node)) setIsOutcomeFilterOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setIsOutcomeFilterOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [isOutcomeFilterOpen]);

  function recordComparison(mode: "templates" | "campaigns", templateKeys = templateSelection, campaignIds = campaignSelection) {
    const ids = mode === "templates"
      ? templateKeys.map((key) => experimentNumberByKey.get(key)).filter((id): id is number => Boolean(id))
      : campaignIds;
    const query = ids.length ? `?ids=${ids.join(",")}` : "";
    router.replace(`${analysisBase}/comparison/${mode === "templates" ? "experiments" : "campaigns"}${query}`, { scroll: false });
  }

  /** A performance card narrows the experiment list to what it counted and brings the list into view. */
  function focusList(focus: ListFocus | null, mode: DetailMode) {
    setListFocus(focus);
    setStageFilter("all");
    setDetailMode(mode);
    setDetailChartMode("overall");
    setCampaignPage(1);
    // The routed experiment would otherwise stay open even when the card excludes it.
    if (routeSection === "experiments" || routeSection === "launched") router.push(analysisBase, { scroll: false });
    requestAnimationFrame(() => browserRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }

  async function downloadReport(format: "csv" | "xlsx"): Promise<void> {
    if (reportFormat) return;
    setReportFormat(format);
    try {
      const file = await exportCampaignAnalysisReport({ dateFrom, dateTo, outcome: outcomeFilter }, format, token);
      downloadBlobFile(file, `campaign-analytics-report.${format}`);
      setErrorMessage("");
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "Could not download the campaign analytics report.");
    } finally {
      setReportFormat(null);
    }
  }

  return <section className="analysis-view">
    <header className="analysis-header">
      <div><span className="sms-eyebrow">A/B/N TESTING</span><h1 className="view-title">Analysis</h1><p>See which message was sent, who received it, and what happened next.</p></div>
      <div className="analysis-header-actions">
        <div className="report-actions" aria-label="Campaign analytics report"><span>Report</span><button type="button" onClick={() => void downloadReport("csv")} disabled={isLoading || !analyzedCampaigns.length || reportFormat !== null}>{reportFormat === "csv" ? "Preparing…" : "CSV"}</button><button type="button" onClick={() => void downloadReport("xlsx")} disabled={isLoading || !analyzedCampaigns.length || reportFormat !== null}>{reportFormat === "xlsx" ? "Preparing…" : "XLSX"}</button></div>
        <button type="button" className={`analysis-overall-button${showOverall ? " active" : ""}`} aria-pressed={showOverall} onClick={toggleOverall} disabled={isLoading || !analyzedCampaigns.length}>Overall analysis</button><button type="button" className={`analysis-overall-button analysis-drafts-button${showDrafts ? " active" : ""}`} aria-pressed={showDrafts} onClick={() => (showDrafts ? closeDrafts() : openManagementRoute("drafted"))}>Drafts <b>{draftCount}</b></button><button type="button" className="button" onClick={() => { setShowCreate(true); openManagementRoute("drafted", "new"); }}>+ New experiment</button><NotificationBell />
      </div>
    </header>

    <section className="analysis-general-filters" aria-label="Filter experiments">
      <div className="analysis-filter-intro"><span>FILTER EXPERIMENTS</span><strong>Apply to experiment results, campaign runs, comparisons, and scheduled experiments</strong></div>
      <DateField label="From" value={dateFrom} max={dateTo || undefined} onChange={setDateFrom} />
      <DateField label="To" value={dateTo} min={dateFrom || undefined} onChange={setDateTo} />
      <div className="analysis-result-filter" ref={outcomeFilterRef}><span id="analysis-result-filter-label">Reply result</span><button type="button" className="analysis-result-filter-trigger" aria-labelledby="analysis-result-filter-label analysis-result-filter-value" aria-haspopup="listbox" aria-expanded={isOutcomeFilterOpen} onClick={() => setIsOutcomeFilterOpen((open) => !open)}><span id="analysis-result-filter-value">{OUTCOME_FILTER_OPTIONS.find(([value]) => value === outcomeFilter)?.[1] ?? "All results"}</span><i aria-hidden="true" /></button>{isOutcomeFilterOpen ? <div className="analysis-result-filter-menu" role="listbox" aria-labelledby="analysis-result-filter-label">{OUTCOME_FILTER_OPTIONS.map(([value, label]) => <button type="button" role="option" aria-selected={outcomeFilter === value} className={outcomeFilter === value ? "selected" : ""} key={value} onClick={() => { setOutcomeFilter(value); setIsOutcomeFilterOpen(false); }}><span>{label}</span>{outcomeFilter === value ? <b aria-hidden="true">✓</b> : null}</button>)}</div> : null}</div>
      {filtersActive ? <button type="button" onClick={() => { setDateFrom(""); setDateTo(""); setOutcomeFilter("all"); setIsOutcomeFilterOpen(false); }}>Clear filters</button> : null}
    </section>

    <ExperimentWorkspace token={token} routeSection={showDrafts ? "drafted" : undefined} routeId={routeId} onRouteChange={openManagementRoute} onOpenDetail={openExperimentDetail} onExperimentsChange={handleExperimentsChange} onDraftCountChange={setDraftCount} onCloseDrafts={closeDrafts} open={showCreate} onClose={() => setShowCreate(false)} onUnauthorized={handleUnauthorized} />

    {errorMessage ? <div className="analysis-error" role="alert"><span>{errorMessage}</span><button type="button" onClick={() => void load()}>Retry</button></div> : null}
    {isLoading ? <RetrievalProgress eyebrow="ANALYSIS" title="Building your campaign story" description="Grouping matching messages and calculating their outcomes." status="Retrieving campaign results" detail="Loading templates, campaigns, areas, and replies" ariaLabel="Loading campaign analysis" progress={loadProgress} progressUnit="campaigns" /> : null}

    {!isLoading && (analyzedCampaigns.length > 0 || pendingEntries.length > 0) ? <div className="analysis-scroll-area">
      <section className="analysis-performance" aria-label="Performance overview">
        <header>
          <div><span>PERFORMANCE</span><h2>{performanceMode === "initial" ? "First outreach results" : "Performance after the first message"}</h2><p>{performanceMode === "initial" ? "Opening messages across every experiment matching the filters." : "Replies count only when they arrived after a persisted follow-up."}</p></div>
          <div className="analysis-detail-toggle" role="group" aria-label="Performance type"><button type="button" className={performanceMode === "initial" ? "active" : undefined} aria-pressed={performanceMode === "initial"} onClick={() => setPerformanceMode("initial")}>First outreach</button><button type="button" className={performanceMode === "followup" ? "active" : undefined} aria-pressed={performanceMode === "followup"} onClick={() => setPerformanceMode("followup")}>Follow-up performance</button></div>
        </header>
        {performanceMode === "initial" ? <div className="analysis-summary" aria-label="Analysis totals">
          <button type="button" className="analysis-summary-card" onClick={() => focusList(null, "initial")}><span>Experiments</span><strong>{unfilteredEntryCount}</strong><small>Variant campaigns stay grouped under their experiment</small></button>
          <button type="button" className="analysis-summary-card" onClick={() => focusList(null, "initial")}><span>Total campaigns</span><strong>{summaryCampaigns.toLocaleString()}</strong><small>{dashboardSummary ? "Matches the Overview lifetime total" : "Only campaigns matching the current filters are included"}</small></button>
          <button type="button" className={`analysis-summary-card${listFocus === "outreached" ? " active" : ""}`} aria-pressed={listFocus === "outreached"} onClick={() => focusList("outreached", "initial")}><span>Leads outreached</span><strong>{summaryOutreached.toLocaleString()}</strong><small>{summaryReplied.toLocaleString()} replied</small></button>
          <button type="button" className={`analysis-summary-card${listFocus === "positive" ? " active" : ""}`} aria-pressed={listFocus === "positive"} onClick={() => focusList("positive", "initial")}><span>Positive responses</span><strong>{summaryPositive.toLocaleString()}</strong><small>{percent(summaryReplyRate)} overall reply rate</small></button>
        </div> : <div className="analysis-summary" aria-label="Follow-up analytics overview">
          <button type="button" className={`analysis-summary-card${listFocus === "followups" ? " active" : ""}`} aria-pressed={listFocus === "followups"} onClick={() => focusList("followups", "followup")}><span>Experiments with follow-ups</span><strong>{followupOverview.experiments.toLocaleString()}</strong><small>At least one group has a follow-up message</small></button>
          <button type="button" className={`analysis-summary-card${listFocus === "followups" ? " active" : ""}`} aria-pressed={listFocus === "followups"} onClick={() => focusList("followups", "followup")}><span>Total campaigns</span><strong>{followupOverview.campaigns.toLocaleString()}</strong><small>Variant campaigns with a follow-up</small></button>
          <button type="button" className={`analysis-summary-card${listFocus === "followup_sent" ? " active" : ""}`} aria-pressed={listFocus === "followup_sent"} onClick={() => focusList("followup_sent", "followup")}><span>Leads follow-up sent</span><strong>{followupOverview.sent.toLocaleString()}</strong><small>{followupOverview.replied.toLocaleString()} replied{followupOverview.pending ? ` · ${followupOverview.pending.toLocaleString()} pending` : ""}</small></button>
          <button type="button" className={`analysis-summary-card${listFocus === "followup_positive" ? " active" : ""}`} aria-pressed={listFocus === "followup_positive"} onClick={() => focusList("followup_positive", "followup")}><span>Positive responses</span><strong>{followupOverview.positive.toLocaleString()}</strong><small>{percent(followupOverview.reply_rate)} follow-up reply rate</small></button>
        </div>}
      </section>

      {unfilteredEntryCount ? <>{filteredCampaigns.length ? <section className="analysis-compare-toolbar">
        <div><span>COMPARE</span><strong>Select two or more experiments or campaign runs</strong></div>
        <div role="group" aria-label="Comparison type">
          <button type="button" className={compareMode === "templates" ? "active" : undefined} onClick={() => { setCompareMode("templates"); recordComparison("templates"); }}>Experiments <b>{comparedTemplates.length}</b></button>
          <button type="button" className={compareMode === "campaigns" ? "active" : undefined} onClick={() => { setCompareMode("campaigns"); recordComparison("campaigns"); }}>Campaigns <b>{comparedCampaigns.length}</b></button>
        </div>
      </section> : null}

      <div className="analysis-browser" ref={browserRef}>
        <aside className="analysis-template-list" aria-label="Experiments" style={detailPanelHeight ? { maxHeight: detailPanelHeight } : undefined}>
          <div className="analysis-template-list-header"><span>EXPERIMENTS</span><small>{listEntries.length} {stageFilter === "all" && !listFocus ? "unique" : "shown"}</small></div>
          {listFocus ? <div className="analysis-list-focus"><span>{LIST_FOCUS_LABELS[listFocus]}</span><button type="button" aria-label="Show all experiments" onClick={() => setListFocus(null)}>×</button></div> : null}
          <PopoverSelect className="analysis-stage-filter" label="Status" value={stageFilter} options={EXPERIMENT_STAGE_FILTERS} onChange={setStageFilter} />
          <div className="analysis-template-list-scroll">
            {listEntries.map((variant) => { const stage = stageOf(variant); const pending = variant.campaigns.length === 0; const experiment = variant.experimentId ? experimentById.get(variant.experimentId) : undefined; return <button key={variant.key} type="button" className={variant.key === activeVariant?.key ? "active" : undefined} onClick={() => { setActiveTemplateKey(variant.key); setCampaignPage(1); const experimentId = experimentNumberByKey.get(variant.key); if (experimentId) router.push(`${analysisBase}/experiments/${experimentId}`, { scroll: false }); }}>
              <span className="analysis-template-list-title"><strong>{variant.name}</strong><small>Experiment #{experimentNumberByKey.get(variant.key)}</small></span>
              <span className="analysis-template-list-meta">{stage ? <span className={`experiment-status ${stage}`}>{EXPERIMENT_STAGE_LABELS[stage]}</span> : <small>{variant.messages.length} message {variant.messages.length === 1 ? "variant" : "variants"}</small>}<small>{pending ? `${experiment?.total_leads.toLocaleString() ?? 0} leads` : `${variant.campaigns.length} campaign ${variant.campaigns.length === 1 ? "run" : "runs"}`}</small></span>
              <span className="analysis-template-list-results">{pending && experiment ? <em>{stage === "scheduled" ? `Launches ${formatInTimeZone(experiment.scheduled_at, experiment.timezone)}` : stage === "failed" ? "Launch failed" : "Awaiting first delivery"}</em> : <><em>{variant.metrics.delivered.toLocaleString()} outreached</em><em>{variant.metrics.replied.toLocaleString()} replied</em></>}</span>
            </button>; })}
            {!listEntries.length ? <p className="analysis-template-list-empty">No experiments match this view.</p> : null}
          </div>
        </aside>

        {activeVariant ? <article className="analysis-template-detail" ref={detailPanelRef}>
          <header>
            <div><span>EXPERIMENT DETAIL{activeStage ? <b className={`experiment-status ${activeStage}`}>{EXPERIMENT_STAGE_LABELS[activeStage]}</b> : null}</span><h2>{activeVariant.name}</h2><p>Experiment #{experimentNumberByKey.get(activeVariant.key)} · {activeIsPending ? `${activeVariant.messages.length} ${activeVariant.messages.length === 1 ? "group" : "groups"} · not yet outreached` : `${activeVariant.campaigns.length} campaign runs · ${activeVariant.messages.length} message variants`}</p></div>
            <div className={`analysis-detail-actions${activeIsPending ? " only-menu" : ""}`}>{activeExperiment && !activeIsPending ? <div className="analysis-detail-toggle" role="group" aria-label="Experiment detail type"><button type="button" className={detailMode === "initial" ? "active" : undefined} aria-pressed={detailMode === "initial"} onClick={() => setDetailMode("initial")}>Initial</button><button type="button" className={detailMode === "followup" ? "active" : undefined} aria-pressed={detailMode === "followup"} onClick={() => setDetailMode("followup")}>Follow-up</button></div> : null}{activeIsPending ? null : <><a className="analysis-conversation-link" href={dashboardPath(session?.user.role ?? "broker", { view: "followups", campaign_ids: activeVariant.campaigns.map((campaign) => campaign.id).sort((a, b) => a - b) })}>View all conversations</a><label className="analysis-compare-check"><input type="checkbox" checked={templateSelection.includes(activeVariant.key)} onChange={() => { const next = toggleValue(templateSelection, activeVariant.key); setTemplateSelection(next); setCompareMode("templates"); recordComparison("templates", next); }} /> Select experiment to compare</label></>}{activeExperiment ? <ExperimentDetailMenu experiment={activeExperiment} token={token} onEditFollowup={() => { setRandomLeadEditorExperimentId(null); setFollowupEditorExperimentId(activeExperiment.id); }} onAddRandomLeads={() => { setFollowupEditorExperimentId(null); setRandomLeadEditorExperimentId(activeExperiment.id); }} onUpdated={(updated) => setExperiments((rows) => rows.map((row) => row.id === updated.id ? updated : row))} onError={setErrorMessage} /> : null}</div>
          </header>

          {activeIsPending && activeExperiment ? <PendingExperimentDetail experiment={activeExperiment} /> : null}
          {activeIsPending ? null : <>
          {activeDetailMode === "initial" && activeExperiment?.goal_notes.trim() ? <section className="analysis-experiment-goal" aria-label="Experiment goal and notes">
            <span>GOAL / NOTES</span>
            <p>{activeExperiment.goal_notes}</p>
          </section> : null}

          {activeDetailMode === "initial" ? <><section className="analysis-message-story">
            {activeVariant.messages.map((message) => <div key={`${message.campaignId}-${message.label}`}><span>{message.label.toUpperCase()}</span><pre>{message.template}</pre><small>Example</small><pre>{exampleMessage(message.template)}</pre></div>)}
          </section>

          <MetricStrip metrics={activeVariant.metrics} />
          {activeExperiment ? <MessageHistory kind="initial" variants={initialMessageHistory} timezone={activeExperiment.timezone} /> : null}
          </> : null}

          {activeDetailMode === "followup" && activeExperiment ? <section className="analysis-followup-detail" aria-label="Follow-up details">
            <div className="analysis-followup-examples" aria-label="Follow-up messages and examples">{activeExperiment.variants.map((variant) => {
              const template = variant.followup_enabled && variant.followup_template?.trim() ? variant.followup_template : "";
              return <article className="analysis-followup-example" key={variant.campaign_id}><span>{variant.label.toUpperCase()}</span><pre>{template || "No follow-up message configured."}</pre>{template ? <><small>Example</small><pre>{exampleMessage(template)}</pre></> : null}</article>;
            })}</div>
            <OutcomeMetricStrip outreached={activeFollowupMetrics.sent} replied={activeFollowupMetrics.replied} positive={activeFollowupMetrics.positive} />
            <MessageHistory kind="followup" variants={followupMessageHistory} timezone={activeExperiment.timezone} />
          </section> : null}

          </>}
          {activeExperiment && followupEditorExperimentId === activeExperiment.id ? <ExperimentFollowupEditor experiment={activeExperiment} token={token} onSaved={(updated) => setExperiments((rows) => rows.map((row) => row.id === updated.id ? updated : row))} onError={setErrorMessage} onClose={() => setFollowupEditorExperimentId(null)} /> : null}
          {activeExperiment && randomLeadEditorExperimentId === activeExperiment.id ? <ExperimentRandomLeadEditor experiment={activeExperiment} token={token} onSaved={(updated) => setExperiments((rows) => rows.map((row) => row.id === updated.id ? updated : row))} onError={setErrorMessage} onClose={() => setRandomLeadEditorExperimentId(null)} /> : null}

          {activeIsPending ? null : <>
          <section className="analysis-outcome-section" aria-label={activeDetailMode === "initial" ? "Initial results comparison" : "Follow-up results comparison"}>
            <header><div><span>{activeDetailMode === "initial" ? "INITIAL RESULTS" : "FOLLOW-UP RESULTS"}</span><h3>{detailChartMode === "overall" ? "Variant performance" : "Outreach and responses by area"}</h3></div><div className="analysis-chart-toggle" role="group" aria-label={`${activeDetailMode === "initial" ? "Initial" : "Follow-up"} graph comparison`}><button type="button" className={detailChartMode === "overall" ? "active" : undefined} aria-pressed={detailChartMode === "overall"} onClick={() => setDetailChartMode("overall")}>Overall</button><button type="button" className={detailChartMode === "area" ? "active" : undefined} aria-pressed={detailChartMode === "area"} onClick={() => setDetailChartMode("area")}>Area wise</button></div></header>
            {detailChartMode === "overall" ? <VariantOutcomeChart series={activeDetailMode === "initial" ? initialVariantSeries : followupVariantSeries} /> : (activeDetailMode === "initial" ? activeAreas : followupAreas).length ? <AreaGroupedBarChart areas={activeDetailMode === "initial" ? activeAreas : followupAreas} /> : <p className="analysis-empty-note">No area outcome data is available yet.</p>}
          </section>

          {activeDetailMode === "initial" ? <section className="analysis-runs">
            <div><span>CAMPAIGN RUNS</span><h3>Variants and campaign runs</h3></div>
            <div className="analysis-run-list">{visibleCampaigns.map((campaign) => {
              const metrics = campaignMetrics(campaign.status === "draft" ? [] : [campaign]);
              return <article key={campaign.id}>
                <label><input type="checkbox" checked={campaignSelection.includes(campaign.id)} onChange={() => { const next = toggleValue(campaignSelection, campaign.id); setCampaignSelection(next); setCompareMode("campaigns"); recordComparison("campaigns", templateSelection, next); }} /><span><strong>{campaign.name}</strong><small>{campaign.broker_name ?? "Campaign owner"}</small></span></label>
                <div><span>{formatSentAt(campaign.sent_at, timezoneByCampaign.get(campaign.id) ?? localTimezone)}</span><small>{timezoneByCampaign.get(campaign.id) ?? localTimezone}</small></div>
                <dl><div><dt>Outreached</dt><dd>{metrics.delivered}</dd></div><div><dt>Replied</dt><dd>{metrics.replied}</dd></div><div><dt>Positive</dt><dd>{metrics.positiveReplies}</dd></div></dl>
                <a className="analysis-conversation-link" href={dashboardPath(session?.user.role ?? "broker", { view: "followups", campaign_id: campaign.id })}>View conversations</a>
              </article>;
            })}</div>
            {campaignPages > 1 ? <nav className="analysis-run-pagination" aria-label="Campaign run pages">
              <button type="button" disabled={currentCampaignPage === 1} onClick={() => setCampaignPage(currentCampaignPage - 1)}>Previous</button>
              <span>Page {currentCampaignPage} of {campaignPages}</span>
              <button type="button" disabled={currentCampaignPage === campaignPages} onClick={() => setCampaignPage(currentCampaignPage + 1)}>Next</button>
            </nav> : null}
          </section> : null}
          </>}
        </article> : null}
      </div>

      {compareMode === "templates" && comparedTemplates.length >= 2 ? <section className="analysis-comparison">
        <header><div><span>EXPERIMENT COMPARISON</span></div><button type="button" onClick={() => { setTemplateSelection([]); recordComparison("templates", []); }}>Clear selection</button></header>
        <ClusteredBarChart items={templateComparisonItems} />
        <div className="analysis-comparison-messages">{templateComparisonItems.map((item) => <ComparisonCard key={item.title} {...item} />)}</div>
      </section> : null}
      {compareMode === "campaigns" && comparedCampaigns.length >= 2 ? <section className="analysis-comparison">
        <header><div><span>CAMPAIGN COMPARISON</span><h2>Selected campaign runs side by side</h2></div><button type="button" onClick={() => { setCampaignSelection([]); recordComparison("campaigns", templateSelection, []); }}>Clear selection</button></header>
        <ClusteredBarChart items={campaignComparisonItems} />
        <div className="analysis-comparison-messages">{campaignComparisonItems.map((item) => <ComparisonCard key={item.title} {...item} />)}</div>
      </section> : null}
      {((compareMode === "templates" && comparedTemplates.length === 1) || (compareMode === "campaigns" && comparedCampaigns.length === 1)) ? <p className="analysis-selection-hint">Select one more {compareMode === "templates" ? "experiment" : "campaign"} to open the comparison.</p> : null}</> : <div className="analysis-filter-empty"><strong>No experiments match these filters</strong><p>Change the date range or reply result to see more experiments.</p></div>}
    </div> : null}

    {showOverall ? <OverallAnalysisPanel token={token} dateFrom={dateFrom} dateTo={dateTo} onClose={toggleOverall} onUnauthorized={handleUnauthorized} /> : null}
    {!isLoading && analyzedCampaigns.length === 0 && pendingEntries.length === 0 && !errorMessage ? <div className="dashboard-empty"><div>⌁</div><h3>No outreach to analyze yet</h3><p>Experiments appear here after at least one underlying campaign has outreach.</p><button type="button" className="button" onClick={() => setShowCreate(true)}>+ New experiment</button></div> : null}
  </section>;
}
