"use client";

import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Brand } from "@/components/brand/brand";
import { RetrievalProgress } from "@/components/loading/retrieval-progress";
import type { QueryProgress } from "@/lib/api/query-progress";
import {
  clearAuthSession,
  readAuthSession,
} from "@/features/auth/lib/auth-storage";
import { endSession, markActivity, watchSession } from "@/features/auth/lib/session-guard";
import type { AuthUser, BrokerageOverview, DirectoryMember, InvitableRole } from "@/features/auth/types/auth.types";
import { createInvitation, exportBrokerageOverviewReport, getBrokerageOverview, getTeamDirectory } from "@/features/auth/api/auth-api";
import { CampaignsView } from "@/features/campaigns/components/campaigns-view";
import { AnalysisView } from "@/features/analysis/components/analysis-view";
import { FollowUpsBoard } from "@/features/followups/components/followups-board";
import type { FollowUpCategory } from "@/features/followups/components/followups-board";
import { LeadPool } from "@/features/leads/components/lead-pool";
import { AssignmentsView } from "@/features/assignments/components/assignments-view";
import { AgentLeadsView } from "@/features/assignments/components/agent-leads-view";
import { exportAgentOverviewReport, exportBrokerOverviewReport, getAgentOverview, getBrokerOverviewWithProgress, getMyBroker } from "@/features/assignments/api/assignments-api";
import type { AgentOverview, BrokerOverview, DashboardCommunicationTotals } from "@/features/assignments/types/assignments.types";
import { downloadBlobFile } from "@/lib/download-file";
import { CalendarContainer } from "@/features/calendar/calendar-container";
import { PersonaView, UnsavedChangesDialog } from "@/features/personas/components/persona-view";
import { NotificationBell} from "./notification-bell";
import { UpcomingEvents } from "./upcoming-events";
import {RealtimeProvider} from"../realtimeProvider/realtimeProvider"
import { NotificationProvider} from "./notification-provider"
import { actionFromUrl, parseNotificationAction, type DashboardTab, type NotificationAction } from "./notification-action";
import {
  actionFromDashboardPath,
  dashboardPath,
  isAddressableAnalysisPath,
  legacyActionFromSearch,
  pathForRole,
  resolveDestination,
} from "./dashboard-routes";

type InviteDropdownProps = {
  name: string;
  label: string;
  value: string;
  placeholder?: string;
  options: { value: string; label: string }[];
  disabled?: boolean;
  required?: boolean;
  onChange: (value: string) => void;
};

function InviteDropdown({ name, label, value, placeholder = "Select", options,
  disabled = false, required = false, onChange }: InviteDropdownProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const selected = options.find((option) => option.value === value);

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [open]);

  return (
    <div className={`invite-dropdown${open ? " open" : ""}`} ref={rootRef}>
      <input type="hidden" name={name} value={value} required={required} />
      <button
        type="button"
        className="invite-dropdown-trigger"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
      >
        <span className={selected ? "" : "placeholder"}>{selected?.label ?? placeholder}</span>
        <span aria-hidden="true">⌄</span>
      </button>
      {open ? (
        <div className="invite-dropdown-menu" role="listbox" aria-label={label}>
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              role="option"
              aria-selected={option.value === value}
              className={option.value === value ? "active" : ""}
              onClick={() => { onChange(option.value); setOpen(false); }}
            >
              <span>{option.label}</span>
              {option.value === value ? <span aria-hidden="true">✓</span> : null}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function formatResponseTime(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${Math.round(seconds)} sec`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} hr`;
}


function assignmentDonut(overview: AgentOverview): string {
  if (!overview.assigned_leads) return "conic-gradient(#e5e7e2 0 100%)";
  const newEnd = (overview.new_assignments / overview.assigned_leads) * 100;
  const progressEnd = newEnd + (overview.in_progress_leads / overview.assigned_leads) * 100;
  return `conic-gradient(#b8863b 0 ${newEnd}%, #5c9789 ${newEnd}% ${progressEnd}%, var(--blue) ${progressEnd}% 100%)`;
}

function CommunicationSummaryCards({
  totals,
  onOpenPositiveLeads,
}: {
  totals: DashboardCommunicationTotals;
  onOpenPositiveLeads: () => void;
}) {
  const cards = [
    ["Total campaigns", totals.total_campaigns],
    ["Leads outreached", totals.total_leads_outreached],
    ["Leads replied", totals.total_leads_replied],
    ["Leads opted out", totals.total_leads_opted_out],
  ] as const;

  return (
    <section className="dashboard-summary-metrics" aria-label="Communication totals">
      {cards.map(([label, value]) => (
        <article key={label}>
          <span>{label}</span>
          <strong>{value.toLocaleString()}</strong>
        </article>
      ))}
      <article className="dashboard-summary-outcomes">
        <span>Positive replies</span>
        <button
          type="button"
          className="dashboard-summary-value-button"
          aria-label={`Open ${totals.total_positive_leads.toLocaleString()} positive leads in Follow-ups`}
          onClick={onOpenPositiveLeads}
        >
          <span>{totals.total_positive_leads.toLocaleString()}</span>
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="M4 10h11M11 6l4 4-4 4" />
          </svg>
        </button>
        <small>Sent to Lofty · Appointment to confirm</small>
      </article>
      <article>
        <span>Other replies</span>
        <strong>{totals.total_other_reply_leads.toLocaleString()}</strong>
        <small>Other, wrong info, or realtor replies</small>
      </article>
    </section>
  );
}

function LeadConversionRate({ overview }: { overview: BrokerageOverview }) {
  const total = overview.total_leads;
  const replied = Math.min(overview.campaign_replied, total);
  const positive = Math.min(overview.total_positive_leads, replied);
  const used = Math.min(overview.total_leads_outreached, total);
  const remaining = overview.remaining_leads_in_pool;
  const other = overview.other_leads;
  const rate = used ? (positive / used) * 100 : 0;

  return (
    <section className="hob-performance-section hob-conversion-card">
      <div><span>LEAD CONVERSION</span><h3>Pipeline outcomes</h3></div>
      <div className="hob-conversion-rate">
        <strong>{rate.toFixed(1)}%</strong>
        <span>lead-to-positive-outcome rate</span>
      </div>
      <dl className="hob-conversion-totals">
        <div><dt>Total leads</dt><dd>{total.toLocaleString()}</dd></div>
        <div><dt>Used</dt><dd>{used.toLocaleString()}</dd></div>
        <div><dt>Remaining in pool</dt><dd>{remaining.toLocaleString()}</dd></div>
        <div>
          <dt>
            Other
            <span className="metric-info" tabIndex={0} aria-label="Show Other leads breakdown">
              i
              <span className="metric-info-tooltip" role="tooltip">
                <b>Other leads</b>
                <span>Confirmed non-mobile <strong>{overview.other_lead_breakdown.confirmed_non_mobile.toLocaleString()}</strong></span>
                <span>Reserved in draft campaigns <strong>{overview.other_lead_breakdown.reserved_in_draft_campaigns.toLocaleString()}</strong></span>
                <span>Campaign send not accepted <strong>{overview.other_lead_breakdown.campaign_send_not_accepted.toLocaleString()}</strong></span>
                <span>Other unavailable <strong>{overview.other_lead_breakdown.other_unavailable.toLocaleString()}</strong></span>
              </span>
            </span>
          </dt>
          <dd>{other.toLocaleString()}</dd>
        </div>
      </dl>
    </section>
  );
}

const ROLE_LABELS: Record<InvitableRole, string> = {
  broker: "Area Broker",
  agent: "Agent",
};

function TeamDirectory() {
  const [members, setMembers] = useState<DirectoryMember[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const session = readAuthSession();
    if (!session) return;

    getTeamDirectory(session.access_token, controller.signal)
      .then((response) => setMembers(response.members))
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setError(reason instanceof Error ? reason.message : "We could not load your directory.");
      })
      .finally(() => setIsLoading(false));

    return () => controller.abort();
  }, []);

  return (
    <section className="dashboard-panel directory-panel" aria-labelledby="directory-title">
      <div className="directory-heading">
        <div>
          <span>TEAM MANAGEMENT</span>
          <h1 className="view-title" id="directory-title">Team Management</h1>
          <p>Agents and area brokers who have joined your brokerage.</p>
        </div>
        {!isLoading && !error ? <strong>{members.length} {members.length === 1 ? "member" : "members"}</strong> : null}
      </div>

      {isLoading ? <div className="directory-state" role="status">Loading team directory…</div> : null}
      {error ? <div className="directory-state directory-error" role="alert">{error}</div> : null}
      {!isLoading && !error && members.length === 0 ? (
        <div className="directory-state">
          <h2>No team members yet</h2>
          <p>Accepted agent and area broker invitations will appear here.</p>
        </div>
      ) : null}
      {!isLoading && !error && members.length > 0 ? (
        <div className="directory-table-wrap">
          <table className="directory-table">
            <thead><tr><th>Name</th><th>Role</th><th>Email</th></tr></thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.id}>
                  <td><strong>{member.full_name || "Unnamed member"}</strong></td>
                  <td><span className={`directory-role directory-role-${member.role}`}>{ROLE_LABELS[member.role]}</span></td>
                  <td><a href={`mailto:${member.email}`}>{member.email}</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}

/**
 * Shared by /dashboard and /dashboard/[role]. Both routes render this component
 * rather than re-exporting one page from the other: Turbopack cannot resolve a
 * client component's default export through a route-to-route re-export, which
 * fails at runtime with "Could not find the module … in the React Client Manifest".
 */
export function DashboardView() {
  const router = useRouter();
  const params = useParams<{ role?: string }>();
  const pathname = usePathname();
  const search = useSearchParams().toString();
  /** The URL the visible section was opened at; anything else is back/forward or a typed URL. */
  const appliedPathRef = useRef<string | null>(null);
  /** True between our own router.push/replace and the URL actually changing. */
  const awaitingUrlRef = useRef(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [view, setView] = useState<DashboardTab>("overview");
  const personaDirtyRef = useRef(false);
  const [pendingPersonaNavigation, setPendingPersonaNavigation] = useState<NotificationAction | null>(null);
  const [isInviting, setIsInviting] = useState(false);
  const [inviteSuccess, setInviteSuccess] = useState("");
  const [inviteError, setInviteError] = useState("");
  const [inviteRole, setInviteRole] = useState<InvitableRole>("agent");
  const [inviteBrokerId, setInviteBrokerId] = useState("");
  const [inviteBrokers, setInviteBrokers] = useState<DirectoryMember[]>([]);
  const [agentBrokerName, setAgentBrokerName] = useState("");
  const [isLoadingBrokers, setIsLoadingBrokers] = useState(false);
  /** Mobile only: the sidebar is an off-canvas drawer behind the ☰ toggle. */
  const [isNavOpen, setIsNavOpen] = useState(false);
  /** Set when the Lead Pool sends the broker to a particular SMS thread. */
  const [focusConversationId, setFocusConversationId] = useState<number | null>(null);
  const [focusBookingId, setFocusBookingId] = useState<number | null>(null);
  const [focusLeadId, setFocusLeadId] = useState<number | null>(null);
  const [notificationNavigationId, setNotificationNavigationId] = useState(0);
  /** The draft the Lead Pool just created, waiting to be composed in Campaigns. */
  const [draftCampaignId, setDraftCampaignId] = useState<number | null>(null);
  /** Set when Campaigns sends the broker to one campaign's replies. */
  const [followUpCampaignId, setFollowUpCampaignId] = useState<number | null>(null);
  /** Variant campaign ids when Follow-ups was opened from an experiment. */
  const [followUpCampaignIds, setFollowUpCampaignIds] = useState<number[]>([]);
  const [followUpCategory, setFollowUpCategory] = useState<FollowUpCategory>("replied");
  const [hobOverview, setHobOverview] = useState<BrokerageOverview | null>(null);
  const [hobOverviewError, setHobOverviewError] = useState("");
  const [agentOverview, setAgentOverview] = useState<AgentOverview | null>(null);
  const [agentOverviewError, setAgentOverviewError] = useState("");
  const [brokerOverview, setBrokerOverview] = useState<BrokerOverview | null>(null);
  const [brokerOverviewError, setBrokerOverviewError] = useState("");
  const [brokerOverviewProgress, setBrokerOverviewProgress] = useState<QueryProgress<BrokerOverview> | null>(null);
  const [overviewReportFormat, setOverviewReportFormat] = useState<"csv" | "xlsx" | null>(null);
  const [overviewReportError, setOverviewReportError] = useState("");

  useEffect(() => {
    const session = readAuthSession();
    if (!session) {
      const action = actionFromDashboardPath(window.location.pathname, window.location.search)
        ?? actionFromUrl(window.location.pathname + window.location.search);
      if (action) sessionStorage.setItem("listingiq-pending-notification", JSON.stringify(action));
      router.replace("/login");
      return;
    }
    if (session.user.role === "platform_admin") {
      router.replace("/platform-admin");
      return;
    }
    // Every dashboard URL is scoped to the signed-in role; /dashboard and other
    // roles' URLs move to the same place under the user's own role.
    if (params.role !== session.user.role) {
      router.replace(pathForRole(window.location.pathname, session.user.role) + window.location.search);
      return;
    }
    markActivity();
    // Browser storage is an external system and is only available after mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setUser(session.user);
  }, [params.role, router]);

  useEffect(() => {
    if (user?.role !== "hob") return;
    const session = readAuthSession();
    if (!session) return;
    const controller = new AbortController();
    // The request state is reset when the signed-in user changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setIsLoadingBrokers(true);
    getTeamDirectory(session.access_token, controller.signal)
      .then((response) => setInviteBrokers(response.members.filter((member) => member.role === "broker")))
      .catch(() => setInviteBrokers([]))
      .finally(() => setIsLoadingBrokers(false));
    return () => controller.abort();
  }, [user?.role]);

  useEffect(() => {
    if (user?.role !== "broker") return;
    const session = readAuthSession();
    if (!session) return;
    const controller = new AbortController();
    getBrokerOverviewWithProgress(session.access_token, setBrokerOverviewProgress, controller.signal)
      .then((response) => {
        setBrokerOverview(response);
        setBrokerOverviewError("");
      })
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setBrokerOverviewError(reason instanceof Error ? reason.message : "Could not load your brokerage metrics.");
      });
    return () => controller.abort();
  }, [user?.role]);

  useEffect(() => {
    if (user?.role !== "hob") return;
    const session = readAuthSession();
    if (!session) return;
    const controller = new AbortController();
    getBrokerageOverview(session.access_token, controller.signal)
      .then((response) => {
        setHobOverview(response);
        setHobOverviewError("");
      })
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setHobOverviewError(reason instanceof Error ? reason.message : "Could not load brokerage analytics.");
      });
    return () => controller.abort();
  }, [user?.role]);

  useEffect(() => {
    if (user?.role !== "agent") return;
    const session = readAuthSession();
    if (!session) return;
    const controller = new AbortController();
    getMyBroker(session.access_token, controller.signal)
      .then((response) => setAgentBrokerName(response.broker?.full_name || response.broker?.email || ""))
      .catch(() => setAgentBrokerName(""));
    return () => controller.abort();
  }, [user?.role]);

  useEffect(() => {
    if (user?.role !== "agent") return;
    const session = readAuthSession();
    if (!session) return;
    const controller = new AbortController();
    getAgentOverview(session.access_token, controller.signal)
      .then((response) => {
        setAgentOverview(response);
        setAgentOverviewError("");
      })
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setAgentOverviewError(reason instanceof Error ? reason.message : "Could not load your assignment analytics.");
      });
    return () => controller.abort();
  }, [user?.role]);
useEffect(() => {
  if (user?.role !== "agent") return;

  const refreshUpcomingEvents = () => {
    const session = readAuthSession();

    if (!session) return;

    getAgentOverview(
      session.access_token
    )
      .then((response) => {
        setAgentOverview(response);
        setAgentOverviewError("");
      })
      .catch((reason: unknown) => {
        setAgentOverviewError(
          reason instanceof Error
            ? reason.message
            : "Could not refresh upcoming events."
        );
      });
  };

  window.addEventListener(
    "listingiq-calendar-event",
    refreshUpcomingEvents
  );

  return () => {
    window.removeEventListener(
      "listingiq-calendar-event",
      refreshUpcomingEvents
    );
  };
}, [user?.role]);
  // End the session after 8 hours of inactivity, refreshing the access token
  // silently for as long as the user keeps working.
  useEffect(() => {
    return watchSession(() => {
      endSession();
      router.replace("/login?expired=1");
    });
  }, [router]);

  async function inviteTeamMember(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isInviting) return;

    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const email = String(form.get("email") ?? "").trim();
    const role: InvitableRole = form.get("role") === "broker" ? "broker" : "agent";
    const brokerIdValue = String(form.get("brokerId") ?? "");
    const brokerId = role === "agent" ? Number(brokerIdValue) : undefined;

    setInviteError("");
    setInviteSuccess("");

    const session = readAuthSession();
    if (!session) {
      router.replace("/login");
      return;
    }

    const brokerageDomain = session.user.email.split("@")[1] ?? "";
    if (!email.toLowerCase().endsWith(`@${brokerageDomain.toLowerCase()}`)) {
      setInviteError(`Team members must use your brokerage domain (@${brokerageDomain}).`);
      return;
    }
    if (role === "agent" && (!brokerIdValue || !Number.isInteger(brokerId))) {
      setInviteError("Select an Area Broker for this agent.");
      return;
    }

    setIsInviting(true);
    try {
      const response = await createInvitation(email, role, session.access_token, brokerId);
      setInviteSuccess(
        `${response.message} ${email} was invited as ${ROLE_LABELS[role]} and has 48 hours to accept.`,
      );
      formElement.reset();
      setInviteBrokerId("");
    } catch (error) {
      setInviteError(
        error instanceof Error
          ? error.message
          : "We could not send the invitation. Please try again.",
      );
    } finally {
      setIsInviting(false);
    }
  }

  // Escape closes the mobile navigation drawer.
  useEffect(() => {
    if (!isNavOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setIsNavOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isNavOpen]);

  /** Choosing a tab closes the drawer so the phone lands on the content. */
  function openTab(tab: DashboardTab): void {
    if (tab === "followups") setFollowUpCategory("replied");
    navigateDashboard({ view: tab });
  }

  /**
   * Follow-ups is the primary conversation workspace. The legacy SMS tab stays
   * available, but no cross-page action depends on it.
   */
  function openConversation(conversationId: number): void {
    navigateDashboard({ view: "followups", conversation_id: conversationId });
  }

  // The ref intentionally keeps this navigation callback stable for push and
  // storage listeners while still consulting the latest Persona edit state.
  // eslint-disable-next-line react-hooks/preserve-manual-memoization
  const navigateDashboard = useCallback((action: NotificationAction, history: "push" | "replace" = "push") => {
    // Any navigation, including re-opening My AI Persona, would discard unsaved Persona edits.
    if (personaDirtyRef.current) {
      setPendingPersonaNavigation(action);
      return;
    }
    const session = readAuthSession();
    const role = session?.user.role;
    const destination = resolveDestination(action, role);
    setFocusConversationId(action.conversation_id ?? null);
    setFocusBookingId(action.booking_id ?? null);
    setFocusLeadId(action.lead_id ?? null);
    setFollowUpCampaignId(action.view === "followups" ? action.campaign_id ?? null : null);
    setFollowUpCampaignIds(action.view === "followups" ? [...(action.campaign_ids ?? [])] : []);
    setDraftCampaignId(action.view === "campaigns" ? action.campaign_id ?? null : null);
    setNotificationNavigationId((current) => current + 1);
    setView(destination.view);
    setIsNavOpen(false);
    try {
      if (session) sessionStorage.setItem(`listingiq-dashboard:${session.user.id}`, JSON.stringify(destination));
    } catch { /* Navigation still works when browser storage is unavailable. */ }
    if (!session) return;
    // Record the section in the URL so back/forward, refresh and shared links work.
    const path = dashboardPath(session.user.role, destination);
    appliedPathRef.current = path;
    if (path === window.location.pathname + window.location.search) {
      awaitingUrlRef.current = false;
      return;
    }
    awaitingUrlRef.current = true;
    if (history === "replace") router.replace(path, { scroll: false });
    else router.push(path, { scroll: false });
  }, [router]);

  /**
   * Follow-ups reports the chat the user opened so the URL carries it
   * (?conversation_id=…) and can be shared. The board is already showing it, so
   * this only rewrites the address — no remount, no new history entry.
   */
  const recordFollowUpConversation = useCallback((conversationId: number | null) => {
    const session = readAuthSession();
    if (!session) return;
    const current = actionFromDashboardPath(window.location.pathname, window.location.search);
    if (current?.view !== "followups") return;
    const destination: NotificationAction = { ...current };
    if (conversationId === null) delete destination.conversation_id;
    else destination.conversation_id = conversationId;
    const path = dashboardPath(session.user.role, destination);
    if (path === window.location.pathname + window.location.search) return;
    appliedPathRef.current = path;
    awaitingUrlRef.current = true;
    try {
      sessionStorage.setItem(`listingiq-dashboard:${session.user.id}`, JSON.stringify(destination));
    } catch { /* The URL still records the chat when browser storage is unavailable. */ }
    router.replace(path, { scroll: false });
  }, [router]);

  const handlePersonaDirty = useCallback((dirty: boolean) => {
    personaDirtyRef.current = dirty;
  }, []);

  useEffect(() => {
    if (!user) return;
    let pendingAction: NotificationAction | null = null;
    let savedAction: NotificationAction | null = null;
    try {
      pendingAction = parseNotificationAction(JSON.parse(sessionStorage.getItem("listingiq-pending-notification") || "null"));
      sessionStorage.removeItem("listingiq-pending-notification");
      savedAction = parseNotificationAction(JSON.parse(sessionStorage.getItem(`listingiq-dashboard:${user.id}`) || "null"));
    } catch { /* Ignore expired or malformed navigation state. */ }
    const { pathname: initialPath, search: initialSearch } = window.location;
    // The URL wins (a section path, or a legacy ?view= push link), then a link
    // saved before login, then the section this browser tab last used.
    const initialAction = actionFromDashboardPath(initialPath, initialSearch)
      ?? legacyActionFromSearch(initialPath, initialSearch)
      ?? pendingAction ?? savedAction ?? { view: "overview" as const };
    // Analysis owns its nested draft/launch/comparison path. Preserve it rather
    // than normalizing a copied deep link back to the section root.
    if (initialAction.view === "analysis" && isAddressableAnalysisPath(initialPath)) {
      const current = initialPath + initialSearch;
      // Hydrate the persistent dashboard shell from the external browser URL.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setView("analysis");
      appliedPathRef.current = current;
      awaitingUrlRef.current = false;
      try {
        sessionStorage.setItem(`listingiq-dashboard:${user.id}`, JSON.stringify(initialAction));
      } catch { /* The URL remains the source of truth. */ }
    } else {
      // Hydrate navigation from browser URL/storage after authentication.
      navigateDashboard(initialAction, "replace");
    }
    const handlePushNavigation = (event: MessageEvent) => {
      if (event.data?.type !== "NOTIFICATION_NAVIGATE") return;
      const action = parseNotificationAction(event.data.action) ?? actionFromUrl(event.data.url);
      if (action) {
        navigateDashboard(action);
        event.ports[0]?.postMessage({ handled: true });
      }
    };
    navigator.serviceWorker?.addEventListener("message", handlePushNavigation);
    return () => navigator.serviceWorker?.removeEventListener("message", handlePushNavigation);
  }, [user, navigateDashboard]);

  // Browser back/forward (or a typed URL) changed the section underneath us.
  useEffect(() => {
    if (!user || appliedPathRef.current === null) return;
    const current = pathname + (search ? `?${search}` : "");
    if (current === appliedPathRef.current) {
      awaitingUrlRef.current = false;
      return;
    }
    // Our own navigation has not reached the URL yet; nothing to sync.
    if (awaitingUrlRef.current) return;
    const action = actionFromDashboardPath(pathname, search)
      ?? (pathname === `/dashboard/${user.role}` ? { view: "overview" as const } : null);
    if (!action) return;
    if (personaDirtyRef.current) {
      // Keep the Persona editor on screen and ask first, exactly like a sidebar click.
      awaitingUrlRef.current = true;
      router.push(appliedPathRef.current, { scroll: false });
      setPendingPersonaNavigation(action);
      return;
    }
    if (action.view === "analysis" && isAddressableAnalysisPath(pathname)) {
      // Browser back/forward is an external navigation source for this shell.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setView("analysis");
      appliedPathRef.current = current;
      awaitingUrlRef.current = false;
      try {
        sessionStorage.setItem(`listingiq-dashboard:${user.id}`, JSON.stringify(action));
      } catch { /* The URL remains the source of truth. */ }
      return;
    }
    navigateDashboard(action, "replace");
  }, [user, pathname, search, navigateDashboard, router]);

  function logout(): void {
    clearAuthSession();
    router.replace("/login");
  }

  async function downloadOverviewReport(format: "csv" | "xlsx"): Promise<void> {
    const session = readAuthSession();
    if (!session || overviewReportFormat) return;
    setOverviewReportFormat(format);
    try {
      const request = session.user.role === "hob"
        ? exportBrokerageOverviewReport
        : session.user.role === "broker"
          ? exportBrokerOverviewReport
          : exportAgentOverviewReport;
      const file = await request(format, session.access_token);
      downloadBlobFile(file, `overview-report.${format}`);
      setOverviewReportError("");
    } catch (error) {
      setOverviewReportError(error instanceof Error ? error.message : "Could not download the overview report.");
    } finally {
      setOverviewReportFormat(null);
    }
  }

  if (!user) return null;

  const brokerageDomain = user.email.split("@")[1];
  const tabHref = (tab: DashboardTab) => dashboardPath(user.role, { view: tab });
  const openSidebarLink = (event: React.MouseEvent<HTMLAnchorElement>, tab: DashboardTab) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    openTab(tab);
  };

  return (
    <RealtimeProvider>
      <NotificationProvider onNavigate={navigateDashboard}>
    <main className={`dashboard-shell${isNavOpen ? " nav-open" : ""}`}>
      {/* Phone only: a bar that holds the drawer toggle above the content. */}
      <header className="dashboard-topbar">
        <button
          type="button"
          className="dashboard-nav-toggle"
          onClick={() => setIsNavOpen(true)}
          aria-label="Open navigation"
          aria-expanded={isNavOpen}
          aria-controls="dashboard-nav"
        >
          ☰
        </button>
        <Brand />
      </header>
      <div
        className="dashboard-nav-scrim"
        role="presentation"
        onClick={() => setIsNavOpen(false)}
      />

      <aside className="dashboard-sidebar" id="dashboard-nav">
        <Brand />
        <button
          type="button"
          className="dashboard-nav-close"
          onClick={() => setIsNavOpen(false)}
          aria-label="Close navigation"
        >
          ✕
        </button>
        <nav className="dashboard-nav-list" role="tablist" aria-label="Dashboard sections">
          <a
            href={tabHref("overview")}
            role="tab"
            aria-selected={view === "overview"}
            className={view === "overview" ? "active" : undefined}
            onClick={(event) => openSidebarLink(event, "overview")}
          >
            <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
              <rect x="2.5" y="2.5" width="6.5" height="6.5" rx="1.3" />
              <rect x="11" y="2.5" width="6.5" height="4.5" rx="1.3" />
              <rect x="11" y="9.5" width="6.5" height="8" rx="1.3" />
              <rect x="2.5" y="11.5" width="6.5" height="6" rx="1.3" />
            </svg>
            <span>Overview</span>
          </a>
          <a
            href={tabHref("leads")}
            role="tab"
            aria-selected={view === "leads"}
            className={view === "leads" ? "active" : undefined}
            onClick={(event) => openSidebarLink(event, "leads")}
          >
            <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M3 4h14l-5.5 6.5v5L8.5 17v-6.5L3 4z" />
            </svg>
            <span>{user.role === "agent" ? "Leads" : "Lead Pool"}</span>
          </a>
          {user.role !== "agent" ? <a
            href={tabHref("campaigns")}
            role="tab"
            aria-selected={view === "campaigns"}
            className={view === "campaigns" ? "active" : undefined}
            onClick={(event) => openSidebarLink(event, "campaigns")}
          >
            <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
              <rect x="2.5" y="4" width="15" height="12" rx="2" />
              <path d="M3 6l7 5 7-5" />
            </svg>
            <span>Campaigns</span>
          </a> : null}
          {user.role !== "agent" ? <a
            href={tabHref("analysis")}
            role="tab"
            aria-selected={view === "analysis"}
            className={view === "analysis" ? "active" : undefined}
            onClick={(event) => openSidebarLink(event, "analysis")}
          >
            <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M3 16.5V12h3v4.5M8.5 16.5V7h3v9.5M14 16.5V3.5h3v13" />
              <path d="M2.5 16.5h15" />
            </svg>
            <span>Analysis</span>
          </a> : null}
          {user.role === "broker" ? (
            <a
              href={tabHref("assignments")}
              role="tab"
              aria-selected={view === "assignments"}
              className={view === "assignments" ? "active" : undefined}
              onClick={(event) => openSidebarLink(event, "assignments")}
            >
              <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
                <path d="M3 5.5h9M3 10h7M3 14.5h5M13 12l2 2 3-4" />
              </svg>
              <span>Assignments</span>
            </a>
          ) : null}
          <a
            href={tabHref("followups")}
            role="tab"
            aria-selected={view === "followups"}
            className={view === "followups" ? "active" : undefined}
            onClick={(event) => openSidebarLink(event, "followups")}
          >
            <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M3 4.5h14v9H8l-3.5 3v-3H3v-9z" />
            </svg>
            <span>Follow-ups</span>
          </a>
          {user.role === "hob" ? (
            <a
              href={tabHref("directory")}
              role="tab"
              aria-selected={view === "directory"}
              className={view === "directory" ? "active" : undefined}
              onClick={(event) => openSidebarLink(event, "directory")}
            >
              <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
                <circle cx="7" cy="6" r="2.5" />
                <circle cx="14" cy="7" r="2" />
                <path d="M2.5 16c.4-3.2 2-4.8 4.5-4.8s4.1 1.6 4.5 4.8M11.5 12c2.8-.7 5.2.7 5.8 3.5" />
              </svg>
              <span>Team Management</span>
            </a>
          ) : null}

   {user.role === "agent" ? (
  <a
    href={tabHref("calendar")}
    role="tab"
    aria-selected={view === "calendar"}
    className={view === "calendar" ? "active" : undefined}
    onClick={(event) => openSidebarLink(event, "calendar")}
  >
    <svg
      className="dashboard-nav-icon"
      viewBox="0 0 20 20"
      aria-hidden="true"
    >
      <rect x="3" y="4.5" width="14" height="13" rx="2" />
      <path d="M6.5 2.5v4M13.5 2.5v4M3 8.5h14" />
    </svg>

    <span>Calendar</span>
  </a>
) : null}
          <a
            href={tabHref("persona")}
            role="tab"
            aria-selected={view === "persona"}
            className={view === "persona" ? "active" : undefined}
            onClick={(event) => openSidebarLink(event, "persona")}
          >
            <svg className="dashboard-nav-icon" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M10 2.5l1.5 4 4 1.5-4 1.5-1.5 4-1.5-4-4-1.5 4-1.5 1.5-4zM15.5 13l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7.7-1.8z" />
            </svg>
            <span>My AI Persona</span>
          </a>
        </nav>
        <button type="button" onClick={logout}>Log out</button>
      </aside>

      <section className={`dashboard-main dashboard-main-${view}`} id="overview">
        {/* The greeting belongs to Overview. Lead Pool and SMS are working
            screens that carry their own headings and need the vertical space. */}
        {view === "overview" ? (
          <header className="dashboard-header">

            <div>
              <span>{user.role.toUpperCase()} WORKSPACE</span>
              <h1 className="view-title">Good to see you, {user.first_name}.</h1>
              <p>
                {user.brokerage_name}
                {user.role === "agent" ? ` · Area Broker: ${agentBrokerName || "Not assigned"}` : ""}
              </p>
            </div>

            <div className="dashboard-header-actions">
              <div className="report-actions" aria-label="Overview report">
                <span>Report</span>
                <button type="button" onClick={() => void downloadOverviewReport("csv")} disabled={overviewReportFormat !== null || !(hobOverview || brokerOverview || agentOverview)}>{overviewReportFormat === "csv" ? "Preparing…" : "CSV"}</button>
                <button type="button" onClick={() => void downloadOverviewReport("xlsx")} disabled={overviewReportFormat !== null || !(hobOverview || brokerOverview || agentOverview)}>{overviewReportFormat === "xlsx" ? "Preparing…" : "XLSX"}</button>
              </div>
              <NotificationBell />
              <div className="dashboard-avatar" aria-label={user.full_name}>
                {user.first_name.charAt(0)}{user.last_name.charAt(0)}
              </div>
            </div>
          </header>
        ) : null}

        {view === "leads" && user.role === "agent" ? <AgentLeadsView key={notificationNavigationId} focusLeadId={focusLeadId} /> : null}

        {view === "leads" && user.role !== "agent" ? (
          <LeadPool
            onDraftCampaign={(campaignId) => {
              navigateDashboard({ view: "campaigns", campaign_id: campaignId });
            }}
            onOpenConversation={openConversation}
          />
        ) : null}

        {view === "directory" && user.role === "hob" ? (
          <>
            <section className="dashboard-panel invite-panel">
              <div>
                <span>TEAM MANAGEMENT</span>
                <h2>Invite a broker or agent</h2>
                <p className="invite-domain-note">
                  Team members must use your brokerage domain: <strong>@{brokerageDomain}</strong>
                </p>
              </div>
              <form onSubmit={inviteTeamMember} noValidate={false}>
                <input
                  name="email"
                  type="email"
                  aria-label="Team member email"
                  placeholder={`name@${brokerageDomain}`}
                  pattern={`[^@\\s]+@${brokerageDomain.replaceAll(".", "\\.")}`}
                  title={`Use an @${brokerageDomain} email address`}
                  disabled={isInviting}
                  required
                />
                <InviteDropdown
                  name="role"
                  label="Role"
                  value={inviteRole}
                  onChange={(value) => {
                    setInviteRole(value === "broker" ? "broker" : "agent");
                    setInviteBrokerId("");
                  }}
                  disabled={isInviting}
                  options={[
                    { value: "broker", label: "Area Broker" },
                    { value: "agent", label: "Agent" },
                  ]}
                />
                {inviteRole === "agent" ? (
                  <InviteDropdown
                    name="brokerId"
                    label="Assigned Area Broker"
                    value={inviteBrokerId}
                    disabled={isInviting || isLoadingBrokers || inviteBrokers.length === 0}
                    required
                    placeholder={isLoadingBrokers ? "Loading brokers…" : inviteBrokers.length ? "Assign an Area Broker" : "Invite a broker first"}
                    options={inviteBrokers.map((broker) => ({
                      value: String(broker.id),
                      label: broker.full_name || broker.email,
                    }))}
                    onChange={setInviteBrokerId}
                  />
                ) : null}
                <button className="button" type="submit" disabled={isInviting}>
                  {isInviting ? "Sending…" : "Send Invitation"}
                </button>
              </form>
              {inviteError ? <p className="invite-error" role="alert">{inviteError}</p> : null}
              {inviteSuccess ? (
                <div className="invite-result" role="status">
                  <strong>✓ Invitation sent successfully</strong>
                  <p>{inviteSuccess}</p>
                </div>
              ) : null}
            </section>
            <TeamDirectory />
          </>
        ) : null}
        {view === "assignments" && user.role === "broker" ? <AssignmentsView /> : null}

        {view === "campaigns" ? (
          <CampaignsView
            draftId={draftCampaignId}
            onDraftHandled={() => setDraftCampaignId(null)}
            onOpenFollowUps={(campaignId) => {
              navigateDashboard({ view: "followups", campaign_id: campaignId });
            }}
            onOpenConversation={openConversation}
          />
        ) : null}

        {view === "analysis" ? (
          <AnalysisView />
        ) : null}

        {view === "followups" ? (
          <FollowUpsBoard
            key={notificationNavigationId}
            focusConversationId={focusConversationId}
            campaignId={followUpCampaignId}
            campaignIds={followUpCampaignIds}
            initialCategory={followUpCategory}
            onConversationChange={recordFollowUpConversation}
          />
        ) : null}

      {view === "calendar" ? <CalendarContainer key={notificationNavigationId} focusBookingId={focusBookingId} /> : null}
        {view === "persona" ? <PersonaView key={notificationNavigationId} user={user} onDirtyChange={handlePersonaDirty} onExit={() => openTab("overview")} /> : null}
        {pendingPersonaNavigation ? <UnsavedChangesDialog onStay={() => setPendingPersonaNavigation(null)} onDiscard={() => { const action = pendingPersonaNavigation; personaDirtyRef.current = false; setPendingPersonaNavigation(null); navigateDashboard(action); }} /> : null}
        {view === "overview" ? (
        <>
        {overviewReportError ? <p className="sms-toast error" role="alert">{overviewReportError}</p> : null}
        {user.role === "hob" && hobOverview ? <CommunicationSummaryCards totals={hobOverview} onOpenPositiveLeads={() => { setFollowUpCategory("leads"); navigateDashboard({ view: "followups" }); }} /> : null}
        {user.role === "broker" && brokerOverview ? <CommunicationSummaryCards totals={brokerOverview} onOpenPositiveLeads={() => { setFollowUpCategory("leads"); navigateDashboard({ view: "followups" }); }} /> : null}
        <section className="dashboard-panel">
          {user.role === "agent" ? (
            <div>
              <span>RECENT ACTIVITY</span>
              <h2>Your assigned tasks</h2>
            </div>
          ) : null}
          {user.role === "hob" && hobOverview ? (
            <div className="hob-analytics-grid">
              <article className="hob-analytics-card hob-combined-performance-card">
                <section className="hob-performance-section hob-campaign-chart">
                  <div><span>CAMPAIGN PERFORMANCE</span><h3>Replies</h3></div>
                  <div className="hob-reply-rate">
                    <strong>{hobOverview.campaign_reply_rate}%</strong>
                    <span>reply rate</span>
                  </div>
                  <dl className="hob-reply-totals">
                    <div><dt>Replied</dt><dd>{hobOverview.campaign_replied}</dd></div>
                    <div><dt>No reply</dt><dd>{Math.max(hobOverview.campaign_conversations - hobOverview.campaign_replied, 0)}</dd></div>
                  </dl>
                </section>
                <LeadConversionRate overview={hobOverview} />
              </article>

            </div>
          ) : null}
          {user.role === "hob" && !hobOverview && !hobOverviewError ? (
            <RetrievalProgress
              eyebrow="OVERVIEW"
              title="Retrieving your overview"
              description="Preparing your latest brokerage activity and performance."
              status="Fetching your overview"
              detail="Loading campaigns, leads, appointments, and team activity"
              ariaLabel="Loading brokerage overview"
            />
          ) : null}
          {user.role === "hob" && hobOverviewError ? <p className="sms-toast error" role="alert">{hobOverviewError}</p> : null}
          {user.role === "agent" && agentOverview ? (
            <div className="agent-analytics-grid">
              <article className="agent-analytics-card agent-pipeline-card">
                <div><span>ASSIGNMENT PIPELINE</span><h3>Current workload</h3></div>
                <div className="agent-donut-row">
                  <div className="agent-donut" style={{ background: assignmentDonut(agentOverview) }}>
                    <div><strong>{agentOverview.assigned_leads}</strong><small>assigned</small></div>
                  </div>
                  <dl>
                    <div className="stage-new"><dt>New</dt><dd>{agentOverview.new_assignments}</dd></div>
                    <div className="stage-progress"><dt>In progress</dt><dd>{agentOverview.in_progress_leads}</dd></div>
                    <div className="stage-done"><dt>Completed</dt><dd>{agentOverview.completed_leads}</dd></div>
                  </dl>
                </div>
              </article>

              <article className="agent-analytics-card">
                <div><span>PERFORMANCE</span><h3>Assignment efficiency</h3></div>
                <div className="agent-paired-metrics">
                  <div><strong>{agentOverview.completion_rate}%</strong><small>Completion rate</small></div>
                  <div><strong>{formatResponseTime(agentOverview.average_handling_seconds)}</strong><small>Average handling time</small></div>
                </div>
              </article>
              <article className="agent-analytics-card">
  <div>
    <span>RESPONSE PERFORMANCE</span>
    <h3>Customer replies</h3>
  </div>

  <div className="agent-paired-metrics">
    <div>
      <strong>
        {formatResponseTime(
          agentOverview.average_response_seconds
        )}
      </strong>
      <small>Average response time</small>
    </div>

    <div>
      <strong>
        {agentOverview.reply_rate != null
          ? `${agentOverview.reply_rate}%`
          : "—"}
      </strong>
      <small>Reply rate</small>
    </div>
  </div>
</article>

              <article className="agent-analytics-card">
                <div><span>FOLLOW-UP WORKLOAD</span><h3>Replies needing action</h3></div>
                <div className="agent-attention-total"><strong>{agentOverview.replies_requiring_attention}</strong><span>of {agentOverview.assigned_leads} assigned leads</span></div>
                <div className="agent-progress-track"><span style={{ width: `${agentOverview.assigned_leads ? (agentOverview.replies_requiring_attention / agentOverview.assigned_leads) * 100 : 0}%` }} /></div>
                <small>{Math.max(agentOverview.assigned_leads - agentOverview.replies_requiring_attention, 0)} leads do not currently need a reply</small>
              </article>

              <article className="agent-analytics-card">
                <div><span>RESULTS</span><h3>Appointments and completions</h3></div>
                <div className="agent-results-bars">
                  <div><label><span>Appointments booked</span><b>{agentOverview.appointments_booked}</b></label><i><span style={{ width: `${agentOverview.assigned_leads ? (agentOverview.appointments_booked / agentOverview.assigned_leads) * 100 : 0}%` }} /></i></div>
                  <div><label><span>Completed leads</span><b>{agentOverview.completed_leads}</b></label><i><span style={{ width: `${agentOverview.completion_rate}%` }} /></i></div>
                </div>
              </article>
              <UpcomingEvents
                events={agentOverview.upcoming_events}
                onOpenCalendar={(bookingId) => navigateDashboard({ view: "calendar", booking_id: bookingId })}
              />
            </div>

          ) : null}
          {user.role === "agent" && !agentOverview && !agentOverviewError ? (
            <RetrievalProgress
              eyebrow="OVERVIEW"
              title="Retrieving your overview"
              description="Preparing your latest assignments and performance."
              status="Fetching your overview"
              detail="Loading assignments, replies, and upcoming appointments"
              ariaLabel="Loading agent overview"
            />
          ) : null}
          {user.role === "agent" && agentOverviewError ? <p className="sms-toast error" role="alert">{agentOverviewError}</p> : null}
          {user.role === "broker" && brokerOverview ? (
            <div className="broker-analytics-grid">
              <article className="broker-analytics-card">
                <div><span>CAMPAIGN STATUS</span><h3>Campaign activity</h3></div>
                <div className="broker-donut-row">
                  <div className="broker-donut" style={{ background: `conic-gradient(var(--blue) 0 ${brokerOverview.campaigns_started ? (brokerOverview.campaigns_completed / brokerOverview.campaigns_started) * 100 : 0}%, var(--accent) 0 100%)` }}>
                    <div><strong>{brokerOverview.campaigns_started}</strong><small>started</small></div>
                  </div>
                  <dl><div className="campaign-completed"><dt>Completed</dt><dd>{brokerOverview.campaigns_completed}</dd></div><div className="campaign-draft"><dt>In draft</dt><dd>{brokerOverview.campaigns_in_draft}</dd></div></dl>
                </div>
              </article>

              <article className="broker-analytics-card broker-conversion-card">
                <div><span>CAMPAIGN CONVERSION</span><h3>Maturing leads</h3></div>
                <div className="broker-conversion-ring" style={{ background: `conic-gradient(var(--accent) 0 ${brokerOverview.campaign_to_matured_rate}%, #e5e7e2 ${brokerOverview.campaign_to_matured_rate}% 100%)` }}>
                  <div><strong>{brokerOverview.campaign_to_matured_rate}%</strong><small>conversion</small></div>
                </div>
                <small>Interested, ready-to-sell, or appointment-booked campaign leads</small>
              </article>

              <article className="broker-analytics-card broker-assignment-card">
                <div><span>ASSIGNMENT PIPELINE</span><h3>Agent progress</h3></div>
                <div className="broker-funnel">
                  <div><label><span>Assigned</span><b>{brokerOverview.total_assigned}</b></label><i><span style={{ width: "100%" }} /></i></div>
                  <div><label><span>In progress</span><b>{brokerOverview.total_in_progress}</b></label><i><span style={{ width: `${brokerOverview.total_assigned ? (brokerOverview.total_in_progress / brokerOverview.total_assigned) * 100 : 0}%` }} /></i></div>
                  <div><label><span>Completed</span><b>{brokerOverview.total_completed}</b></label><i><span style={{ width: `${brokerOverview.total_assigned ? (brokerOverview.total_completed / brokerOverview.total_assigned) * 100 : 0}%` }} /></i></div>
                </div>
              </article>

              <article className="broker-analytics-card">
                <div><span>RESULTS</span><h3>Completed and booked</h3></div>
                <div className="broker-paired-metrics"><div><strong>{brokerOverview.total_completed}</strong><small>Completed assignments</small></div><div><strong>{brokerOverview.total_booked}</strong><small>Appointments booked</small></div></div>
              </article>
            </div>
          ) : null}
          {user.role === "broker" && !brokerOverview && !brokerOverviewError ? (
            <RetrievalProgress
              eyebrow="OVERVIEW"
              title="Retrieving your overview"
              description="Preparing your latest campaign and assignment activity."
              status="Fetching your overview"
              detail="Loading campaigns, assignments, and appointment totals"
              ariaLabel="Loading broker overview"
              progress={brokerOverviewProgress}
              progressUnit="data groups"
            />
          ) : null}
          {user.role === "broker" && brokerOverviewError ? <p className="sms-toast error" role="alert">{brokerOverviewError}</p> : null}
        </section>
        </>
        ) : null}
      </section>
    </main>
    </NotificationProvider>
    </RealtimeProvider>
  );
}
