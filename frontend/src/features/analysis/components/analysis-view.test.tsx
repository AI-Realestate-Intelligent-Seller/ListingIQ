import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Campaign } from "@/features/campaigns/types/campaigns.types";
import type { Experiment } from "@/features/experiments/types/experiments.types";

import { AnalysisView } from "./analysis-view";

const listCampaignsWithProgress = vi.fn();
const fetchCampaignAudienceAnalysis = vi.fn();
const exportCampaignAnalysisReport = vi.fn();
const listExperiments = vi.fn();
const getBrokerOverview = vi.fn();
const updateExperimentFollowup = vi.fn();
const previewExperimentFollowup = vi.fn();
const addExperimentRandomLeads = vi.fn();
const renameExperiment = vi.fn();
const cancelExperiment = vi.fn();
const scrollIntoView = vi.fn();
const { router, navigation } = vi.hoisted(() => ({ router: { push: vi.fn(), replace: vi.fn() }, navigation: { pathname: "/dashboard/broker/analysis" } }));

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => navigation.pathname,
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/features/auth/lib/auth-storage", () => ({
  readAuthSession: () => ({ access_token: "token", user: { role: "broker" } }),
}));
vi.mock("@/features/auth/lib/session-guard", () => ({ endSession: vi.fn() }));
vi.mock("@/features/assignments/api/assignments-api", () => ({
  getBrokerOverview: (...args: unknown[]) => getBrokerOverview(...args),
}));
vi.mock("@/features/dashboard/components/notification-bell", () => ({ NotificationBell: () => null }));
vi.mock("@/components/loading/retrieval-progress", () => ({ RetrievalProgress: () => <div>Loading analysis</div> }));
vi.mock("@/features/experiments/components/experiment-workspace", () => ({
  ExperimentWorkspace: ({ open }: { open: boolean }) => open ? <div>Experiment wizard open</div> : null,
}));
vi.mock("@/features/campaigns/api/campaigns-api", () => ({
  listCampaignsWithProgress: (...args: unknown[]) => listCampaignsWithProgress(...args),
  fetchCampaignAudienceAnalysis: (...args: unknown[]) => fetchCampaignAudienceAnalysis(...args),
  exportCampaignAnalysisReport: (...args: unknown[]) => exportCampaignAnalysisReport(...args),
}));
vi.mock("@/features/experiments/api/experiments-api", () => ({
  listExperiments: (...args: unknown[]) => listExperiments(...args),
  updateExperimentFollowup: (...args: unknown[]) => updateExperimentFollowup(...args),
  previewExperimentFollowup: (...args: unknown[]) => previewExperimentFollowup(...args),
  addExperimentRandomLeads: (...args: unknown[]) => addExperimentRandomLeads(...args),
  renameExperiment: (...args: unknown[]) => renameExperiment(...args),
  cancelExperiment: (...args: unknown[]) => cancelExperiment(...args),
}));

function campaign(id: number, template: string, name: string): Campaign {
  return {
    id, name, message_template: template, outreach_reason: "", group_reason_mode: false,
    status: "sent", sent_at: "2026-11-10T14:00:00Z", created_at: "2026-11-09T14:00:00Z",
    recipients: 20, delivered: 18, replied: 6, positive_replies: 3, no_reply: 14, not_sent: 2,
    broker_id: 1, broker_name: "Broker One", broker_email: "broker@example.com", broker_role: "broker",
  };
}

function experiment(id: number, name: string, campaigns: Campaign[]): Experiment {
  return {
    id, name, goal_notes: "", test_dimension: "tone", test_dimension_other: "",
    winner_metric: "reply_rate", allocation_mode: "balanced", timezone: "UTC",
    scheduled_at: "2026-11-10T14:00:00Z", status: "running",
    variants: campaigns.map((item, index) => ({ label: `Variant ${String.fromCharCode(65 + index)}`, message_template: item.message_template, campaign_id: item.id, lead_count: item.recipients, followup_enabled: false, followup_template: null, followup_delay_hours: null, color_index: index })),
    campaign_ids: campaigns.map((item) => item.id), total_leads: campaigns.reduce((sum, item) => sum + item.recipients, 0), outreach_conversations: 0, outreach_complete: false, expected_max_cost: 0,
    error: "", launched_at: "2026-11-10T14:00:00Z", cancelled_at: null, created_at: "2026-11-09T14:00:00Z",
  };
}

/** Opens a filter calendar, steps to the month, and picks the day (month is 0-based). */
function pickDate(label: string, year: number, month: number, day: number) {
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${label}:`) }));
  const calendar = screen.getByRole("dialog");
  const target = new Date(year, month, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
  for (let step = 0; step < 240 && !within(calendar).queryByText(target); step += 1) {
    fireEvent.click(within(calendar).getByRole("button", { name: new Date(year, month, 1) < new Date() ? "Previous month" : "Next month" }));
  }
  fireEvent.click(within(calendar).getByRole("button", { name: new RegExp(new Date(year, month, day).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" })) }));
}

describe("AnalysisView", () => {
  afterEach(cleanup);

  beforeEach(() => {
    vi.clearAllMocks();
    navigation.pathname = "/dashboard/broker/analysis";
    const rows = [
      campaign(1, "Hi {{first_name}}\n\nAbout {{address}}", "Direct test · Variant A"),
      campaign(2, "Hello {{first_name}}, are you selling?", "Direct test · Variant B"),
      campaign(3, "Would you sell {{address}}?", "Question test · Variant A"),
      { ...campaign(4, "Unsent template", "Zero outreach"), delivered: 0, replied: 0, positive_replies: 0 },
    ];
    listCampaignsWithProgress.mockResolvedValue(rows);
    listExperiments.mockResolvedValue([
      experiment(1, "Direct vs conversational", rows.slice(0, 2)),
      experiment(2, "Question test", [rows[2]]),
    ]);
    fetchCampaignAudienceAnalysis.mockResolvedValue([]);
    getBrokerOverview.mockResolvedValue({
      total_campaigns: 4, total_leads_outreached: 54, total_leads_replied: 18,
      total_leads_opted_out: 0, total_positive_leads: 9, total_other_reply_leads: 9,
      total_sent_to_lofty: 0, total_appointments_to_confirm: 0,
    });
    exportCampaignAnalysisReport.mockResolvedValue({ blob: new Blob(["report"]), filename: "campaign-analytics-report.csv" });
    previewExperimentFollowup.mockResolvedValue({
      available: true, reached_count: 18, unreplied_count: 12,
      lead_id: 91, owner_name: "Jamie Owner",
      property_address: "91 Oak Street", rendered_message: "Checking in, Jamie Owner",
    });
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:report") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scrollIntoView });
    scrollIntoView.mockClear();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  });

  it("downloads campaign reports with the active filters", async () => {
    render(<AnalysisView />);
    await screen.findByText("Experiments", { selector: ".analysis-summary span" });
    pickDate("From", 2026, 10, 1);
    pickDate("To", 2026, 10, 30);
    fireEvent.click(screen.getByRole("button", { name: "CSV" }));

    await waitFor(() => expect(exportCampaignAnalysisReport).toHaveBeenCalledWith({
      dateFrom: "2026-11-01", dateTo: "2026-11-30", outcome: "all",
    }, "csv", "token"));
  });

  it("groups different variant messages by their persisted experiment", async () => {
    render(<AnalysisView />);

    expect(await screen.findByText("Experiments", { selector: ".analysis-summary span" })).toBeTruthy();
    expect(screen.getByText("2", { selector: ".analysis-summary strong" })).toBeTruthy();
    const outreachCard = screen.getByText("Leads outreached").closest("button");
    expect(within(outreachCard as HTMLElement).getByText("54")).toBeTruthy();
    expect(screen.queryByText("Unsent template")).toBeNull();
    expect(screen.queryByText("Zero outreach")).toBeNull();
    const experimentList = screen.getByRole("complementary", { name: "Experiments" });
    expect(experimentList.querySelector(".analysis-template-list-scroll")).toBeTruthy();
    expect(screen.getByText("VARIANT A")).toBeTruthy();
    expect(screen.getByText("VARIANT B")).toBeTruthy();
    expect(screen.getAllByText(/Alex/).length).toBeGreaterThanOrEqual(2);
    const metricStrip = document.querySelector(".analysis-metric-strip") as HTMLElement;
    const positiveRate = within(metricStrip).getByText("Positive reply rate").closest("div");
    expect(within(positiveRate as HTMLElement).getByText("16.7%")).toBeTruthy();
  });

  it("shows the saved goal and notes in the experiment detail card", async () => {
    const row = campaign(1, "Hi {{first_name}}", "Goal experiment · Variant A");
    const current = experiment(7, "Goal experiment", [row]);
    current.goal_notes = "Learn which opening earns more replies.\nKeep the tone conversational.";
    listCampaignsWithProgress.mockResolvedValue([row]);
    listExperiments.mockResolvedValue([current]);

    render(<AnalysisView />);

    const goal = await screen.findByRole("region", { name: "Experiment goal and notes" });
    expect(within(goal).getByText("GOAL / NOTES")).toBeTruthy();
    expect(goal.querySelector("p")?.textContent).toBe(current.goal_notes);
  });

  it("switches the detail card between initial and follow-up messages, metrics, and graph views", async () => {
    const rows = [
      campaign(1, "Hi {{first_name}}", "Follow-up experiment · Variant A"),
      campaign(2, "Hello {{first_name}}", "Follow-up experiment · Variant B"),
    ];
    const current = experiment(7, "Follow-up experiment", rows);
    current.followup_analytics = { sent: 10, replied: 4, positive: 3, pending: 2, reply_rate: .4, positive_reply_rate: .3, area_outcomes: [{ key: "chicago", label: "Chicago", outreached: 10, replied: 4, positive_replies: 3 }] };
    current.variants[0] = { ...current.variants[0], followup_enabled: true, followup_template: "Hi {{first_name}}, following up about {{address}}.", followup_analytics: { sent: 6, replied: 3, positive: 2, pending: 1, reply_rate: .5, positive_reply_rate: 1 / 3, send_history: [{ event_type: "ai.followup.1", sent_at: "2026-11-12T14:00:00Z", last_sent_at: "2026-11-12T14:04:00Z", count: 4 }, { event_type: "ai.followup.2", sent_at: "2026-11-14T14:00:00Z", last_sent_at: "2026-11-14T14:00:00Z", count: 2 }] } };
    current.variants[1] = { ...current.variants[1], followup_enabled: true, followup_template: "Hi {{first_name}}, following up about {{address}}.", followup_analytics: { sent: 4, replied: 1, positive: 1, pending: 1, reply_rate: .25, positive_reply_rate: .25, send_history: [{ event_type: "ai.followup.1", sent_at: "2026-11-12T15:00:00Z", last_sent_at: "2026-11-12T15:00:00Z", count: 4 }] } };
    listCampaignsWithProgress.mockResolvedValue(rows);
    listExperiments.mockResolvedValue([current]);

    render(<AnalysisView />);

    await screen.findByRole("region", { name: "Performance overview" });
    expect(screen.getByLabelText("Analysis totals")).toBeTruthy();
    expect(screen.queryByLabelText("Follow-up analytics overview")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Follow-up performance" }));
    const overview = screen.getByLabelText("Follow-up analytics overview");
    expect(within(overview).getByText("Experiments with follow-ups").nextSibling?.textContent).toBe("1");
    expect(within(overview).getByText("Total campaigns").nextSibling?.textContent).toBe("2");
    expect(within(overview).getByText("Leads follow-up sent").nextSibling?.textContent).toBe("10");
    expect(within(overview).getByText("4 replied · 2 pending")).toBeTruthy();
    expect(within(overview).getByText("Positive responses").nextSibling?.textContent).toBe("3");
    expect(within(overview).getByText("40.0% follow-up reply rate")).toBeTruthy();
    expect(screen.queryByLabelText("Analysis totals")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "First outreach" }));
    expect(screen.queryByRole("heading", { name: "Follow-up performance" })).toBeNull();
    expect(screen.getByRole("region", { name: "Initial results comparison" })).toBeTruthy();
    const initialHistory = screen.getByRole("region", { name: "Initial message history" });
    expect(within(initialHistory).getAllByText("Initial outreach")).toHaveLength(2);
    expect(within(initialHistory).getAllByText(/Sent Nov 10, 2026/)).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Follow-up" }));

    const detail = screen.getByRole("region", { name: "Follow-up details" });
    expect(within(detail).getByText("Outreached").closest("div")?.textContent).toContain("10");
    expect(within(detail).getByText("Not replied").closest("div")?.textContent).toContain("6");
    expect(within(detail).getByText("Reply rate").closest("div")?.textContent).toContain("40.0%");
    expect(within(detail).getByText("Positive reply rate").closest("div")?.textContent).toContain("30.0%");
    const examples = within(detail).getByLabelText("Follow-up messages and examples");
    expect(detail.firstElementChild).toBe(examples);
    expect(within(examples).getByText("VARIANT A")).toBeTruthy();
    expect(within(examples).getByText("VARIANT B")).toBeTruthy();
    expect(within(examples).getAllByText("Hi {{first_name}}, following up about {{address}}.")).toHaveLength(2);
    expect(within(examples).getAllByText("Example")).toHaveLength(2);
    expect(within(examples).getAllByText("Hi Alex, following up about 123 Main Street.")).toHaveLength(2);
    const followupHistory = within(detail).getByRole("region", { name: "Follow-up message history" });
    expect(within(followupHistory).getAllByText("Follow-up 1")).toHaveLength(2);
    expect(within(followupHistory).getByText("Follow-up 2")).toBeTruthy();
    expect(within(followupHistory).getByText("Started Nov 12, 2026, 2:00 PM · Last sent Nov 12, 2026, 2:04 PM")).toBeTruthy();
    const results = screen.getByRole("region", { name: "Follow-up results comparison" });
    expect(within(results).getByLabelText("Variant A, Outreached: 6")).toBeTruthy();
    fireEvent.click(within(results).getByRole("button", { name: "Area wise" }));
    expect(within(results).getByLabelText("Chicago, Outreached: 10")).toBeTruthy();
  });

  it("opens launched follow-up editing outside the experiment detail card", async () => {
    const row = campaign(1, "Hi {{first_name}}", "Detail experiment · Variant A");
    const running = experiment(7, "Detail experiment", [row]);
    running.variants[0] = {
      ...running.variants[0], followup_editable: true,
      followup_delay_hours: 48, followup_scheduled_at: null,
    };
    listCampaignsWithProgress.mockResolvedValue([row]);
    listExperiments.mockResolvedValue([running]);
    const updated = {
      ...running,
      variants: [{ ...running.variants[0], followup_enabled: true,
        followup_template: "Checking in", followup_delay_hours: 72 }],
    };
    let completeUpdate!: (value: Experiment) => void;
    updateExperimentFollowup.mockReturnValue(new Promise<Experiment>((resolve) => { completeUpdate = resolve; }));
    render(<AnalysisView />);

    await screen.findByRole("heading", { name: "Detail experiment" });
    expect(screen.queryByText("FOLLOW-UP SCHEDULE")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Experiment actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Edit follow-up details" }));
    const editor = screen.getByRole("dialog", { name: "Edit before the first follow-up sends" });
    expect(editor.closest(".analysis-template-detail")).toBeNull();
    expect(screen.getByText("FOLLOW-UP SCHEDULE")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: /Send follow-up/i }));
    fireEvent.change(screen.getByRole("textbox", { name: "Variant A follow-up message" }), { target: { value: "Checking in" } });
    expect(await screen.findByText("Jamie Owner")).toBeTruthy();
    expect(screen.getByText("91 Oak Street")).toBeTruthy();
    expect(screen.getByText("Checking in, Jamie Owner")).toBeTruthy();
    expect(previewExperimentFollowup).toHaveBeenLastCalledWith(7, 1, "Checking in", "token");
    fireEvent.click(screen.getByRole("button", { name: "Send now to all (12)" }));
    expect(screen.getByRole("status").textContent).toContain("Starting Variant A follow-up for all 12 unreplied owners");

    await waitFor(() => expect(updateExperimentFollowup).toHaveBeenCalledWith(7, 1, {
      followup_enabled: true,
      followup_template: "Checking in",
      followup_delay_hours: 48,
      send_now: true,
    }, "token"));
    await act(async () => completeUpdate(updated));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("Variant A follow-up queued for 12 owners"));
  });

  it("renames an experiment from the detail actions menu", async () => {
    const rows = [campaign(1, "Hi {{first_name}}", "Old name · Variant A")];
    const current = experiment(1, "Old name", rows);
    listCampaignsWithProgress.mockResolvedValue(rows);
    listExperiments.mockResolvedValue([current]);
    renameExperiment.mockResolvedValue({ ...current, name: "New experiment name" });
    render(<AnalysisView />);

    await screen.findByRole("heading", { name: "Old name" });
    fireEvent.click(screen.getByRole("button", { name: "Experiment actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename experiment" }));
    const input = screen.getByRole("textbox", { name: "Experiment name" });
    fireEvent.change(input, { target: { value: "New experiment name" } });
    fireEvent.click(screen.getByRole("button", { name: "Save name" }));

    await waitFor(() => expect(renameExperiment).toHaveBeenCalledWith(
      1, "New experiment name", "token",
    ));
    expect(await screen.findByRole("heading", { name: "New experiment name" })).toBeTruthy();
  });

  it("adds random leads to a launched variant from the detail actions menu", async () => {
    const row = campaign(1, "Hi {{first_name}}", "Running experiment · Variant A");
    const running = experiment(7, "Running experiment", [row]);
    listCampaignsWithProgress.mockResolvedValue([row]);
    listExperiments.mockResolvedValue([running]);
    addExperimentRandomLeads.mockResolvedValue({
      ...running,
      total_leads: 25,
      variants: [{ ...running.variants[0], lead_count: 25 }],
    });
    render(<AnalysisView />);

    await screen.findByRole("heading", { name: "Running experiment" });
    fireEvent.click(screen.getByRole("button", { name: "Experiment actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Add random leads" }));
    const editor = screen.getByRole("dialog", { name: "Add random leads after launch" });
    expect(editor.closest(".analysis-template-detail")).toBeNull();
    fireEvent.change(screen.getByRole("spinbutton", { name: "Variant A random leads to add" }), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Add and send outreach" }));

    await waitFor(() => expect(addExperimentRandomLeads).toHaveBeenCalledWith(7, 1, 5, "token"));
    expect(await screen.findByText("5 random leads added to Variant A. Their outreach is queued.")).toBeTruthy();
  });

  it("lets the user compare templates and open the experiment workflow", async () => {
    render(<AnalysisView />);
    await screen.findByText("Experiments", { selector: ".analysis-summary span" });

    fireEvent.click(screen.getByRole("checkbox", { name: "Select experiment to compare" }));
    fireEvent.click(screen.getByRole("button", { name: /Question test/ }));
    expect(router.push).toHaveBeenCalledWith(expect.stringMatching(/^\/dashboard\/broker\/analysis\/experiments\/\d+$/), { scroll: false });
    fireEvent.click(screen.getByRole("checkbox", { name: "Select experiment to compare" }));
    expect(screen.queryByText("Selected messages side by side")).toBeNull();
    expect(screen.getByRole("button", { name: "Clear selection" })).toBeTruthy();
    expect(screen.getByLabelText("Grouped outcome comparison")).toBeTruthy();
    expect(screen.getByLabelText("Direct vs conversational, Outreached: 36")).toBeTruthy();
    expect(screen.getByLabelText("Question test, Outreached: 18")).toBeTruthy();
    expect(router.replace).toHaveBeenLastCalledWith(expect.stringMatching(/^\/dashboard\/broker\/analysis\/comparison\/experiments\?ids=\d+,\d+$/), { scroll: false });

    fireEvent.click(screen.getByRole("button", { name: "+ New experiment" }));
    expect(screen.getByText("Experiment wizard open")).toBeTruthy();
  });

  it("shows the latest three campaign runs and paginates older runs", async () => {
    listCampaignsWithProgress.mockResolvedValue([
      campaign(1, "Same template", "Newest run"),
      { ...campaign(2, "Same template", "Second run"), sent_at: "2026-11-09T14:00:00Z" },
      { ...campaign(3, "Same template", "Third run"), sent_at: "2026-11-08T14:00:00Z" },
      { ...campaign(4, "Same template", "Oldest run"), sent_at: "2026-11-07T14:00:00Z" },
    ]);
    listExperiments.mockResolvedValue([]);
    render(<AnalysisView />);

    await screen.findAllByText("Newest run");
    const runList = document.querySelector(".analysis-run-list") as HTMLElement;
    expect(within(runList).getByText("Newest run")).toBeTruthy();
    expect(within(runList).getByText("Second run")).toBeTruthy();
    expect(within(runList).getByText("Third run")).toBeTruthy();
    expect(within(runList).queryByText("Oldest run")).toBeNull();
    expect(within(runList).getAllByText("Asia/Karachi").length).toBeGreaterThan(0);
    expect(within(runList).queryByText("Evening")).toBeNull();
    expect(screen.getByText("Page 1 of 2")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(within(runList).getByText("Oldest run")).toBeTruthy();
    expect(within(runList).queryByText("Newest run")).toBeNull();
  });

  it("combines area names that differ only by case", async () => {
    fetchCampaignAudienceAnalysis.mockResolvedValue([
      { campaign_id: 1, recipients: 20, signals: [], areas: [], score_bands: [], sources: [], area_outcomes: [{ key: "Chicago", label: "Chicago", audience: 20, outreached: 18, replied: 6, positive_replies: 3 }] },
      { campaign_id: 2, recipients: 20, signals: [], areas: [], score_bands: [], sources: [], area_outcomes: [{ key: "CHICAGO", label: "CHICAGO", audience: 14, outreached: 12, replied: 4, positive_replies: 2 }] },
    ]);

    render(<AnalysisView />);
    fireEvent.click(await screen.findByRole("button", { name: /Direct vs conversational/ }));
    fireEvent.click(within(screen.getByRole("region", { name: "Initial results comparison" })).getByRole("button", { name: "Area wise" }));

    await screen.findByText("Chicago");
    expect(screen.getAllByText("Chicago")).toHaveLength(1);
    const areaChart = screen.getByLabelText("Grouped area results");
    expect(within(areaChart).getByLabelText("Chicago, Outreached: 30")).toBeTruthy();
    expect(within(areaChart).getByLabelText("Chicago, Replied: 10")).toBeTruthy();
    expect(within(areaChart).getByLabelText("Chicago, Positive: 5")).toBeTruthy();
  });

  it("filters the main experiment and comparison campaign lists by reply result", async () => {
    listCampaignsWithProgress.mockResolvedValue([
      campaign(1, "Replying template", "Replying run"),
      { ...campaign(2, "No reply template", "No reply run"), replied: 0, positive_replies: 0, no_reply: 20 },
    ]);
    listExperiments.mockResolvedValue([]);
    render(<AnalysisView />);

    await screen.findByText("Replying run");
    expect(screen.queryByRole("combobox", { name: "Reply result" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Reply result All results" }));
    expect(screen.getByRole("listbox", { name: "Reply result" })).toBeTruthy();
    fireEvent.click(screen.getByRole("option", { name: "Has any replies" }));
    expect(screen.getByRole("button", { name: "Reply result Has any replies" })).toBeTruthy();

    expect((await screen.findAllByText("Replying run")).length).toBeGreaterThan(0);
    expect(screen.queryByText("No reply run")).toBeNull();
    expect(screen.getAllByText("1", { selector: ".analysis-summary strong" })).toHaveLength(2);
  });

  it("restores an experiment detail from its URL id", async () => {
    navigation.pathname = "/dashboard/broker/analysis/experiments/1";
    render(<AnalysisView />);

    expect(await screen.findByRole("heading", { name: "Direct vs conversational" })).toBeTruthy();
    expect(screen.getByText("Experiment #1 · 2 campaign runs · 2 message variants")).toBeTruthy();
    expect(screen.getByRole("link", { name: "View all conversations" }).getAttribute("href")).toBe("/dashboard/broker/followups?campaign_ids=1%2C2");
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "smooth", block: "start" }));
  });

  it("lists launched experiments without outreach yet, with their status and a status detail card", async () => {
    const scheduled: Experiment = { ...experiment(5, "Spring scheduled test", []), status: "scheduled", scheduled_at: "2026-12-20T15:00:00Z", launched_at: null, total_leads: 40, expected_max_cost: 1.56, goal_notes: "Learn which opener earns replies.", variants: [{ label: "Variant A", message_template: "Hi {{first_name}}, spring is here.", campaign_id: 50, lead_count: 20, followup_enabled: true, followup_template: "Just checking in.", followup_delay_hours: 48, color_index: 0 }] };
    const failed: Experiment = { ...experiment(6, "Broken launch", []), status: "failed", launched_at: null, error: "Variant A has no eligible leads remaining." };
    listExperiments.mockResolvedValue([
      ...(await listExperiments()),
      scheduled,
      failed,
      { ...experiment(7, "Cancelled one", []), status: "cancelled" },
    ]);
    navigation.pathname = "/dashboard/broker/analysis/experiments/5";
    render(<AnalysisView />);

    expect(await screen.findByRole("heading", { name: "Spring scheduled test" })).toBeTruthy();
    const list = screen.getByRole("complementary", { name: "Experiments" });
    expect(within(list).getByRole("button", { name: /Spring scheduled test/ }).textContent).toContain("Scheduled");
    expect(within(list).getByRole("button", { name: /Broken launch/ }).textContent).toContain("Failed");
    expect(within(list).getByRole("button", { name: /Direct vs conversational/ }).textContent).toContain("In progress");
    expect(within(list).queryByRole("button", { name: /Cancelled one/ })).toBeNull();

    const status = screen.getByRole("region", { name: "Experiment status" });
    expect(status.textContent).toContain("Leads are reserved");
    expect(screen.getByText("Learn which opener earns replies.")).toBeTruthy();
    expect(screen.getByText("After 48 hours without a reply: Just checking in.")).toBeTruthy();
    expect(screen.getByText("$1.56")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "View all conversations" })).toBeNull();
    expect(screen.queryByLabelText("Initial results comparison")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Status All statuses" }));
    fireEvent.click(screen.getByRole("option", { name: "Failed" }));
    expect(screen.queryByRole("listbox", { name: "Status" })).toBeNull();
    expect(within(list).getByRole("button", { name: /Broken launch/ })).toBeTruthy();
    expect(within(list).queryByRole("button", { name: /Direct vs conversational/ })).toBeNull();
  });

  it("cancels a scheduled experiment from the three-dot menu", async () => {
    const scheduled: Experiment = { ...experiment(5, "Spring scheduled test", []), status: "scheduled", launched_at: null };
    listExperiments.mockResolvedValue([scheduled]);
    cancelExperiment.mockResolvedValue({ ...scheduled, status: "cancelled", cancelled_at: "2026-12-15T10:00:00Z" });
    render(<AnalysisView />);

    expect(await screen.findByRole("heading", { name: "Spring scheduled test" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Experiment actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Status details" }));
    expect(within(screen.getByRole("dialog", { name: "Spring scheduled test" })).getByText("Not yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close status details" }));

    fireEvent.click(screen.getByRole("button", { name: "Experiment actions" }));
    expect(screen.queryByRole("menuitem", { name: "Outreach details" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name: "Cancel experiment" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel experiment" }));
    await waitFor(() => expect(cancelExperiment).toHaveBeenCalledWith(5, "token"));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Spring scheduled test" })).toBeNull());
  });

  it("opens drafts from their own header button", async () => {
    render(<AnalysisView />);
    await screen.findByText("Experiments", { selector: ".analysis-summary span" });
    fireEvent.click(screen.getByRole("button", { name: /^Drafts/ }));
    expect(router.push).toHaveBeenCalledWith("/dashboard/broker/analysis/drafted", { scroll: false });
  });

  it("filters and scrolls to the experiments a performance card counts", async () => {
    const rows = [campaign(1, "Hi", "Followed · Variant A"), { ...campaign(2, "Hello", "Plain · Variant A"), positive_replies: 0 }];
    const followed = experiment(1, "Followed experiment", [rows[0]]);
    followed.variants[0] = { ...followed.variants[0], followup_enabled: true, followup_template: "Checking in", followup_analytics: { sent: 5, replied: 1, positive: 0, pending: 0, reply_rate: .2 } };
    listCampaignsWithProgress.mockResolvedValue(rows);
    listExperiments.mockResolvedValue([followed, experiment(2, "Plain experiment", [rows[1]])]);
    render(<AnalysisView />);
    const list = await screen.findByRole("complementary", { name: "Experiments" });
    expect(within(list).getAllByRole("button", { name: /experiment/ })).toHaveLength(2);

    fireEvent.click(screen.getByText("Positive responses").closest("button") as HTMLElement);
    expect(within(list).getByRole("button", { name: /Followed experiment/ })).toBeTruthy();
    expect(within(list).queryByRole("button", { name: /Plain experiment/ })).toBeNull();
    expect(within(list).getByText("Experiments with positive responses")).toBeTruthy();
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: "Show all experiments" }));
    expect(within(list).getByRole("button", { name: /Plain experiment/ })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Follow-up performance" }));
    fireEvent.click(screen.getByText("Experiments with follow-ups", { selector: ".analysis-summary span" }).closest("button") as HTMLElement);
    expect(within(list).getByRole("button", { name: /Followed experiment/ })).toBeTruthy();
    expect(within(list).queryByRole("button", { name: /Plain experiment/ })).toBeNull();
    // The detail card opens on its follow-up view to match the card.
    expect(screen.getByRole("button", { name: "Follow-up", pressed: true })).toBeTruthy();

    fireEvent.click(screen.getByText("Positive responses", { selector: ".analysis-summary span" }).closest("button") as HTMLElement);
    expect(within(list).getByText("No experiments match this view.")).toBeTruthy();
  });
});
