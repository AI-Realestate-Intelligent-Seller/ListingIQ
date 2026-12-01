import { beforeEach, describe, expect, it, vi } from "vitest";

import { exportBrokerageOverviewReport } from "@/features/auth/api/auth-api";
import { exportAgentOverviewReport, exportBrokerOverviewReport } from "@/features/assignments/api/assignments-api";
import { exportCampaignAnalysisReport, exportCampaignsReport } from "@/features/campaigns/api/campaigns-api";
import { getBlob } from "@/lib/api/http-client";

vi.mock("@/lib/api/http-client", () => ({
  getBlob: vi.fn(() => Promise.resolve({ blob: new Blob(), filename: "report.xlsx" })),
  getJson: vi.fn(), postJson: vi.fn(), patchJson: vi.fn(), deleteJson: vi.fn(),
  ApiRequestError: class ApiRequestError extends Error {},
}));

const request = vi.mocked(getBlob);

describe("report downloads", () => {
  beforeEach(() => request.mockClear());

  it("encodes campaign analytics filters", async () => {
    await exportCampaignAnalysisReport({
      dateFrom: "2026-11-01", dateTo: "2026-11-30", outcome: "positive",
    }, "xlsx", "token");
    const [url, token] = request.mock.calls[0];
    const params = new URLSearchParams(url.split("?")[1]);
    expect(url.startsWith("/campaigns/analysis/report?")).toBe(true);
    expect(Object.fromEntries(params)).toEqual({
      format: "xlsx", outcome: "positive", date_from: "2026-11-01", date_to: "2026-11-30",
    });
    expect(token).toBe("token");
  });

  it("uses each role-scoped Overview endpoint", async () => {
    await exportBrokerageOverviewReport("csv", "hob-token");
    await exportBrokerOverviewReport("xlsx", "broker-token");
    await exportAgentOverviewReport("csv", "agent-token");
    expect(request.mock.calls).toEqual([
      ["/team/overview/report?format=csv", "hob-token"],
      ["/assignments/overview/report?format=xlsx", "broker-token"],
      ["/assignments/mine/overview/report?format=csv", "agent-token"],
    ]);
  });

  it("uses the Campaigns tab report endpoint", async () => {
    await exportCampaignsReport("xlsx", "token");
    expect(request).toHaveBeenCalledWith("/campaigns/report?format=xlsx", "token");
  });
});
