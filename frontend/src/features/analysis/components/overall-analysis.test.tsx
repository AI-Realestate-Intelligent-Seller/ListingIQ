import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CampaignTimingAnalysis, CampaignTimingBucket } from "@/features/campaigns/types/campaigns.types";

import { OverallAnalysisPanel } from "./overall-analysis";

const fetchCampaignTimingAnalysis = vi.fn();
vi.mock("@/features/campaigns/api/campaigns-api", () => ({
  fetchCampaignTimingAnalysis: (...args: unknown[]) => fetchCampaignTimingAnalysis(...args),
}));

function bucket(key: number, label: string, sent: number, replied: number, positive = 0, detail = ""): CampaignTimingBucket {
  return {
    key, label, detail, sent, initial: sent, followup: 0, replied, positive, replies_received: replied,
    reply_rate: sent ? replied / sent : null, positive_rate: sent ? positive / sent : null,
  };
}

const followupOnly = {
  totals: { sent: 10, initial: 0, followup: 10, replied: 4, positive: 1, replies_received: 4, reply_rate: .4, positive_rate: .1 },
  weekdays: [bucket(0, "Mon", 0, 0), bucket(1, "Tue", 0, 0), bucket(2, "Wed", 10, 4, 1), ...["Thu", "Fri", "Sat", "Sun"].map((label, index) => bucket(index + 3, label, 0, 0))],
  weeks_of_month: [1, 2, 3, 4, 5].map((key) => bucket(key, `Week ${key}`, key === 2 ? 10 : 0, key === 2 ? 4 : 0, key === 2 ? 1 : 0)),
};

const analysis: CampaignTimingAnalysis = {
  timezone: "America/Chicago",
  totals: { sent: 60, initial: 60, followup: 0, replied: 9, positive: 3, replies_received: 9, reply_rate: .15, positive_rate: .05 },
  weekdays: [bucket(0, "Mon", 40, 4, 1), bucket(1, "Tue", 20, 5, 2), ...["Wed", "Thu", "Fri", "Sat", "Sun"].map((label, index) => bucket(index + 2, label, 0, 0))],
  weeks_of_month: [bucket(1, "Week 1", 60, 9, 3, "Days 1–7"), ...[2, 3, 4, 5].map((key) => bucket(key, `Week ${key}`, 0, 0))],
  by_kind: { initial: { totals: { sent: 60, initial: 60, followup: 0, replied: 9, positive: 3, replies_received: 9, reply_rate: .15, positive_rate: .05 }, weekdays: [], weeks_of_month: [] }, followup: followupOnly },
};

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("OverallAnalysisPanel", () => {
  it("loads timing with the date filters and switches between weekdays and weeks", async () => {
    fetchCampaignTimingAnalysis.mockResolvedValue(analysis);
    render(<OverallAnalysisPanel token="token" dateFrom="2026-06-01" dateTo="" onClose={vi.fn()} onUnauthorized={vi.fn()} />);

    expect(await screen.findByLabelText("Outreach pattern by weekday")).toBeTruthy();
    expect(fetchCampaignTimingAnalysis.mock.calls[0][0]).toMatchObject({ dateFrom: "2026-06-01", dateTo: "" });
    expect(screen.getByLabelText("Response performance by weekday")).toBeTruthy();
    // Busiest is Mon; Tue has the best reply rate (25% vs 10%).
    expect(screen.getByText("40 messages sent")).toBeTruthy();
    expect(screen.getByText("25.0% of 20 sends")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Weeks of month" }));
    expect(screen.getByLabelText("Outreach pattern by week of the month")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Show table" }));
    expect(screen.getByRole("table")).toBeTruthy();
    expect(within(screen.getByRole("table")).getByText("Week 1 (Days 1–7)")).toBeTruthy();
  });

  it("opens as a dialog card that closes on Escape, the close button, or a click outside", async () => {
    fetchCampaignTimingAnalysis.mockResolvedValue(analysis);
    const onClose = vi.fn();
    const { container } = render(<OverallAnalysisPanel token="token" dateFrom="" dateTo="" onClose={onClose} onUnauthorized={vi.fn()} />);

    const dialog = await screen.findByRole("dialog", { name: /When outreach goes out/ });
    expect(document.body.style.overflow).toBe("hidden");
    fireEvent.mouseDown(dialog);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Close overall analysis" }));
    fireEvent.mouseDown(container.querySelector(".overall-analysis-backdrop") as Element);
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it("toggles between all messages, first outreach, and follow-ups", async () => {
    fetchCampaignTimingAnalysis.mockResolvedValue(analysis);
    render(<OverallAnalysisPanel token="token" dateFrom="" dateTo="" onClose={vi.fn()} onUnauthorized={vi.fn()} />);
    await screen.findByLabelText("Outreach pattern by weekday");
    expect(screen.getByRole("button", { name: "All messages" }).getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Follow-up" }));
    expect(screen.getByRole("button", { name: "Follow-up" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("Follow-ups sent")).toBeTruthy();
    expect(screen.getByText("40.0%")).toBeTruthy();
    expect(screen.getByText("Delivered follow-up messages only", { exact: false })).toBeTruthy();
    // Wed is the only follow-up day: busiest, and its legend shows only the follow-up series.
    expect(screen.getByText("10 follow-up messages sent")).toBeTruthy();
    const pattern = screen.getByLabelText("Outreach pattern by weekday");
    expect(pattern.querySelector("figcaption")?.textContent).toBe("Follow-up");

    fireEvent.click(screen.getByRole("button", { name: "First outreach" }));
    expect(screen.getByText("First outreach sent")).toBeTruthy();
  });
});
