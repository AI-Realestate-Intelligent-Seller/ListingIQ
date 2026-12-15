import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ExperimentWorkspace } from "./experiment-workspace";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), cancel: vi.fn(), pool: vi.fn() }));

vi.mock("../api/experiments-api", () => ({
  listExperiments: (...args: unknown[]) => api.list(...args),
  createExperiment: (...args: unknown[]) => api.create(...args),
  cancelExperiment: (...args: unknown[]) => api.cancel(...args),
}));
vi.mock("@/features/leads/api/leads-api", () => ({
  fetchLeadPool: (...args: unknown[]) => api.pool(...args),
}));

function lead(id: number, area: string, zip: string) {
  return { id, owner_name: `Owner ${id}`, phone: `555000${id}`, phone_numbers: [], property_address: `${id} Main St, Austin, TX ${zip}`, area, latitude: null, longitude: null, geocoding_status: "pending", geocoding_provider: null, source: "csv_import", property_type: null, estimated_value: null, listing_price: null, signals: [], score: 0, outreach_reason: null, stage: "ready", last_activity_at: null, conversation_id: null, created_at: null };
}

describe("ExperimentWorkspace", () => {
  afterEach(cleanup);
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    api.list.mockResolvedValue([]);
    api.pool.mockResolvedValue({ leads: [lead(1, "North", "78701"), lead(2, "South", "78702"), lead(3, "North", "78701"), lead(4, "South", "78702")], map: { mappable_count: 0, pending_count: 0, failed_count: 0 }, facets: { total: 4, signals: {}, stages: { ready: 4 } }, locations: { states: [], cities: [], zips: [] }, signal_catalog: [], stage_catalog: [{ key: "ready", label: "Ready" }] });
    api.create.mockImplementation(async (payload) => ({ ...payload, id: 9, status: "scheduled", variants: [], campaign_ids: [], total_leads: 4, outreach_conversations: 0, outreach_complete: false, expected_max_cost: .078, error: "", launched_at: null, cancelled_at: null, created_at: new Date().toISOString() }));
  });

  it("builds and schedules two non-overlapping campaign groups through five steps", async () => {
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Experiment name" }), { target: { value: "Tone test" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Length" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));

    fireEvent.change(screen.getByRole("textbox", { name: "Variant A message" }), { target: { value: "Hi {{first_name}}, quick question." } });
    fireEvent.click(screen.getByRole("button", { name: "Variant B" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Variant B message" }), { target: { value: "Hello {{first_name}}, do you have a moment?" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));

    await screen.findAllByText("2 leads");
    expect(api.pool).toHaveBeenCalledWith({ signals: undefined }, "token");
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.queryByText("Lead status")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    const timeZoneTrigger = screen.getByRole("button", { name: "Time zone" });
    fireEvent.click(timeZoneTrigger);
    expect(screen.getByRole("listbox", { name: "Choose time zone" })).toBeTruthy();
    fireEvent.focus(screen.getByLabelText("Launch date and time"));
    expect(screen.queryByRole("listbox", { name: "Choose time zone" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Launch date and time"), { target: { value: "2026-11-17T10:00" } });
    fireEvent.click(timeZoneTrigger);
    fireEvent.click(screen.getByRole("option", { name: /Eastern Time/ }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Schedule experiment" }));

    await waitFor(() => expect(api.create).toHaveBeenCalled());
    const payload = api.create.mock.calls[0][0];
    expect(payload.variants.map((variant: { lead_ids: number[] }) => variant.lead_ids)).toEqual([[1, 2], [3, 4]]);
    expect(payload.name).toBe("Tone test");
    expect(payload.test_dimension).toBe("tone,length");
    expect(payload.timezone).toBe("America/New_York");
    expect(payload.scheduled_at).toBe("2026-11-17T15:00:00.000Z");
    expect(payload.launch_now).toBe(false);
    expect(payload.winner_metric).toBe("reply_rate");
  });

  it("can send an experiment immediately without a scheduled time", async () => {
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findAllByText("2 leads");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Send now" }));

    await waitFor(() => expect(api.create).toHaveBeenCalled());
    const payload = api.create.mock.calls[0][0];
    expect(payload.launch_now).toBe(true);
    expect(payload.scheduled_at).toBeNull();
  });

  it("announces a successful launch after Send now", async () => {
    api.create.mockImplementation(async (payload) => ({ ...payload, id: 9, status: "running", variants: [], campaign_ids: [11], total_leads: 4, outreach_conversations: 0, outreach_complete: false, expected_max_cost: .078, error: "", launched_at: new Date().toISOString(), cancelled_at: null, created_at: new Date().toISOString() }));
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findAllByText("2 leads");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Send now" }));

    const toast = await screen.findByRole("status");
    expect(toast.textContent).toContain("launched successfully");
    expect(toast.textContent).toContain("4 owners");
  });

  it("shows processing after Send now, then announces the launch and finished outreach", async () => {
    const base = { id: 9, name: "Tone test", goal_notes: "", test_dimension: "tone", test_dimension_other: "", winner_metric: "reply_rate", allocation_mode: "balanced", timezone: "UTC", scheduled_at: new Date().toISOString(), variants: [{ label: "Variant A", campaign_id: 11, lead_count: 4, message_template: "Hi", followup_enabled: false, followup_template: null, followup_delay_hours: null, color_index: 0 }], campaign_ids: [11], total_leads: 4, outreach_conversations: 0, outreach_complete: false, expected_max_cost: .078, error: "", launched_at: new Date().toISOString(), cancelled_at: null, created_at: new Date().toISOString() };
    api.create.mockResolvedValue({ ...base, status: "launching" });
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findAllByText("2 leads");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(screen.getByRole("button", { name: "Send now" }));
      await waitFor(() => expect(screen.getByRole("status").textContent).toContain("is processing"));

      api.list.mockResolvedValue([{ ...base, status: "running" }]);
      await vi.advanceTimersByTimeAsync(8000);
      await waitFor(() => expect(screen.getByRole("status").textContent).toContain("launched successfully"));

      api.list.mockResolvedValue([{ ...base, status: "running", outreach_conversations: 4, outreach_complete: true }]);
      await vi.advanceTimersByTimeAsync(8000);
      await waitFor(() => expect(screen.getByRole("status").textContent).toContain("outreach completed"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("announces a failed launch as an error", async () => {
    api.create.mockImplementation(async (payload) => ({ ...payload, id: 9, status: "failed", variants: [], campaign_ids: [], total_leads: 4, outreach_conversations: 0, outreach_complete: false, expected_max_cost: .078, error: "Variant A has no eligible leads remaining.", launched_at: null, cancelled_at: null, created_at: new Date().toISOString() }));
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findAllByText("2 leads");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Send now" }));

    const toast = await screen.findByRole("alert");
    expect(toast.textContent).toContain("could not be launched");
    expect(toast.textContent).toContain("no eligible leads remaining");
  });

  it("announces that outreach completed once every variant has finished sending", async () => {
    const running = { id: 7, name: "Tone test", goal_notes: "", test_dimension: "tone", test_dimension_other: "", winner_metric: "reply_rate", allocation_mode: "balanced", timezone: "UTC", scheduled_at: "2026-11-01T12:00:00Z", status: "running", variants: [{ label: "Variant A", campaign_id: 101, lead_count: 5, message_template: "Hi", followup_enabled: false, followup_template: null, followup_delay_hours: null, color_index: 0 }], campaign_ids: [101], total_leads: 5, outreach_conversations: 0, outreach_complete: false, expected_max_cost: .1, error: "", launched_at: "2026-11-01T12:00:00Z", cancelled_at: null, created_at: "2026-11-01T11:00:00Z" };
    api.list.mockResolvedValueOnce([running]);
    api.list.mockResolvedValue([{ ...running, outreach_conversations: 5, outreach_complete: true }]);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<ExperimentWorkspace token="token" open={false} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
      await vi.advanceTimersByTimeAsync(0);
      expect(screen.queryByRole("status")).toBeNull();
      // The workspace re-reads the list while a launched experiment is still sending.
      await vi.advanceTimersByTimeAsync(8000);
      expect(api.list).toHaveBeenCalledTimes(2);
      const toast = await waitFor(() => screen.getByRole("status"));
      expect(toast.textContent).toContain("outreach completed");
      expect(toast.textContent).toContain("5 owners texted");
    } finally {
      vi.useRealTimers();
    }
  });

  it("still announces finished outreach after a hard refresh", async () => {
    const running = { id: 7, name: "Tone test", goal_notes: "", test_dimension: "tone", test_dimension_other: "", winner_metric: "reply_rate", allocation_mode: "balanced", timezone: "UTC", scheduled_at: "2026-11-01T12:00:00Z", status: "running", variants: [{ label: "Variant A", campaign_id: 101, lead_count: 5, message_template: "Hi", followup_enabled: false, followup_template: null, followup_delay_hours: null, color_index: 0 }], campaign_ids: [101], total_leads: 5, outreach_conversations: 0, outreach_complete: false, expected_max_cost: .1, error: "", launched_at: "2026-11-01T12:00:00Z", cancelled_at: null, created_at: "2026-11-01T11:00:00Z" };
    api.list.mockResolvedValueOnce([running]);
    const first = render(<ExperimentWorkspace token="token" open={false} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    await waitFor(() => expect(api.list).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(localStorage.getItem("listingiq:experiment-progress:current")).toContain("\"7\""));
    first.unmount();

    // Outreach finished while the page was reloading: the first load after it still announces.
    api.list.mockResolvedValue([{ ...running, outreach_conversations: 5, outreach_complete: true }]);
    render(<ExperimentWorkspace token="token" open={false} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    const toast = await screen.findByRole("status");
    expect(toast.textContent).toContain("outreach completed");
    expect(localStorage.getItem("listingiq:experiment-progress:current")).toBe("{}");
  });

  it("does not announce an experiment that was already complete on first sight", async () => {
    api.list.mockResolvedValue([{ id: 8, name: "Old test", goal_notes: "", test_dimension: "tone", test_dimension_other: "", winner_metric: "reply_rate", allocation_mode: "balanced", timezone: "UTC", scheduled_at: "2026-11-01T12:00:00Z", status: "running", variants: [], campaign_ids: [101], total_leads: 5, outreach_conversations: 5, outreach_complete: true, expected_max_cost: .1, error: "", launched_at: "2026-11-01T12:00:00Z", cancelled_at: null, created_at: "2026-11-01T11:00:00Z" }]);
    render(<ExperimentWorkspace token="token" open={false} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    await waitFor(() => expect(api.list).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("defaults new follow-ups to 48 hours", async () => {
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findAllByText("2 leads");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getAllByRole("checkbox", { name: /follow-up/i })[0]);
    expect((screen.getByRole("spinbutton") as HTMLInputElement).value).toBe("48");
  });

  it("opens with an editable setup and complete message variants", () => {
    render(<ExperimentWorkspace token="token" open onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    expect((screen.getByRole("textbox", { name: "Experiment name" }) as HTMLInputElement).value).toBe("Seller outreach message test");
    expect((screen.getByRole("textbox", { name: "Goal / notes" }) as HTMLTextAreaElement).value).toContain("Compare which message");
    expect((screen.getByRole("checkbox", { name: "Tone" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("checkbox", { name: "Length" }) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect((screen.getByRole("textbox", { name: "Variant A message" }) as HTMLTextAreaElement).value).toContain("{{agent_name}}");
    fireEvent.click(screen.getByRole("button", { name: "Variant B" }));
    expect((screen.getByRole("textbox", { name: "Variant B message" }) as HTMLTextAreaElement).value).toContain("good time to connect");
  });

  it("closes the new experiment route when the cross is clicked", () => {
    const onClose = vi.fn();
    const onRouteChange = vi.fn();
    const view = render(<ExperimentWorkspace token="token" open={false} routeSection="drafted" routeId="new" onRouteChange={onRouteChange} onClose={onClose} onUnauthorized={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Save and close experiment editor" }));
    expect(onClose).toHaveBeenCalled();
    expect(onRouteChange).toHaveBeenCalledWith("drafted");

    view.rerender(<ExperimentWorkspace token="token" open={false} routeSection="drafted" onRouteChange={onRouteChange} onClose={onClose} onUnauthorized={vi.fn()} />);
    expect(screen.queryByRole("dialog", { name: "New experiment" })).toBeNull();
  });

  it("saves an unfinished experiment and resumes it from the Drafts screen", async () => {
    const onClose = vi.fn();
    const onRouteChange = vi.fn();
    const first = render(<ExperimentWorkspace token="token" open onRouteChange={onRouteChange} onClose={onClose} onUnauthorized={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Experiment name" }), { target: { value: "Saved tone draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
    expect(onClose).toHaveBeenCalled();
    expect(localStorage.getItem("listingiq:experiment-drafts:current")).toContain("Saved tone draft");
    expect(onRouteChange).toHaveBeenCalledWith("drafted");

    first.unmount();
    render(<ExperimentWorkspace token="token" open={false} routeSection="drafted" onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    expect(await screen.findByText("Saved tone draft")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Continue editing" }));
    expect(screen.getByRole("dialog", { name: "Edit experiment draft" })).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "Experiment name" }) as HTMLInputElement).value).toBe("Saved tone draft");
  });

  it("shows drafts only on the drafted route and no longer lists launched experiments", async () => {
    const onDraftCountChange = vi.fn();
    const onCloseDrafts = vi.fn();
    api.list.mockResolvedValue([{ id: 1, name: "Launched experiment", goal_notes: "", test_dimension: "tone", test_dimension_other: "", winner_metric: "reply_rate", allocation_mode: "balanced", timezone: "UTC", scheduled_at: "2026-11-10T12:00:00Z", status: "scheduled", variants: [], campaign_ids: [], total_leads: 0, outreach_conversations: 0, outreach_complete: false, expected_max_cost: 0, error: "", launched_at: null, cancelled_at: null, created_at: "2026-11-01T12:00:00Z" }]);
    localStorage.setItem("listingiq:experiment-drafts:current", JSON.stringify([{ id: "draft-1", name: "Draft experiment 1", updatedAt: "2026-11-10T12:00:00Z", step: 2, variants: [], dimension: ["tone"], dimensionOther: "" }]));

    const view = render(<ExperimentWorkspace token="token" open={false} onDraftCountChange={onDraftCountChange} onCloseDrafts={onCloseDrafts} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    await waitFor(() => expect(onDraftCountChange).toHaveBeenLastCalledWith(1));
    expect(screen.queryByText("Draft experiment 1")).toBeNull();
    expect(screen.queryByText("Launched experiment")).toBeNull();

    view.rerender(<ExperimentWorkspace token="token" open={false} routeSection="drafted" onDraftCountChange={onDraftCountChange} onCloseDrafts={onCloseDrafts} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    expect(screen.getByText("Draft experiment 1")).toBeTruthy();
    expect(screen.queryByText("Launched experiment")).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Experiment status" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Close drafts" }));
    expect(onCloseDrafts).toHaveBeenCalled();
  });

  it("reports loaded experiments and opens the detail card after a launch", async () => {
    const onExperimentsChange = vi.fn();
    const onOpenDetail = vi.fn();
    render(<ExperimentWorkspace token="token" open onExperimentsChange={onExperimentsChange} onOpenDetail={onOpenDetail} onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    await waitFor(() => expect(onExperimentsChange).toHaveBeenCalledWith([]));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await screen.findAllByText("2 leads");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Schedule experiment" }));

    await waitFor(() => expect(onOpenDetail).toHaveBeenCalledWith(9));
    expect(onExperimentsChange).toHaveBeenLastCalledWith([expect.objectContaining({ id: 9, status: "scheduled" })]);
  });

  it("enables the drafts scroller only after more than three drafts", async () => {
    const drafts = Array.from({ length: 4 }, (_, index) => ({
      id: `draft-${index + 1}`, name: `Draft experiment ${index + 1}`,
      updatedAt: `2026-11-${10 + index}T12:00:00Z`, step: 2,
      variants: [], dimension: ["tone"], dimensionOther: "",
    }));
    localStorage.setItem("listingiq:experiment-drafts:current", JSON.stringify(drafts));

    render(<ExperimentWorkspace token="token" open={false} routeSection="drafted" onClose={vi.fn()} onUnauthorized={vi.fn()} />);

    await screen.findByText("Draft experiment 4");
    expect(screen.getByLabelText("Drafted experiments").classList.contains("scrollable")).toBe(true);
  });
});
