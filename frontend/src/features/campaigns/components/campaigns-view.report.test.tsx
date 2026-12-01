import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { exportCampaignsReport, listCampaignsWithProgress } from "../api/campaigns-api";
import { CampaignsView } from "./campaigns-view";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));
vi.mock("@/features/auth/lib/auth-storage", () => ({
  readAuthSession: () => ({ access_token: "token", user: { role: "broker" } }),
}));
vi.mock("@/features/auth/lib/session-guard", () => ({ endSession: vi.fn() }));
vi.mock("@/features/dashboard/components/notification-bell", () => ({ NotificationBell: () => null }));
vi.mock("@/components/loading/retrieval-progress", () => ({ RetrievalProgress: () => <div>Loading</div> }));
vi.mock("../api/campaigns-api", () => ({
  listCampaignsWithProgress: vi.fn(), exportCampaignsReport: vi.fn(),
  fetchCampaign: vi.fn(), deleteCampaign: vi.fn(),
}));

const listCampaigns = vi.mocked(listCampaignsWithProgress);
const exportReport = vi.mocked(exportCampaignsReport);

describe("CampaignsView reports", () => {
  afterEach(cleanup);

  beforeEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:report") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    listCampaigns.mockResolvedValue([{
      id: 1, name: "Campaign One", message_template: "Hello", outreach_reason: "",
      group_reason_mode: false, status: "sent", sent_at: "2026-11-10T10:00:00Z",
      created_at: "2026-11-09T10:00:00Z", recipients: 10, delivered: 9,
      replied: 3, positive_replies: 2, no_reply: 6, not_sent: 1,
      broker_id: 1, broker_name: "Broker", broker_email: "broker@example.com", broker_role: "broker",
    }]);
    exportReport.mockResolvedValue({ blob: new Blob(["report"]), filename: "campaigns.csv" });
  });

  it("downloads CSV and XLSX reports from the Campaigns header", async () => {
    render(<CampaignsView draftId={null} onDraftHandled={vi.fn()} onOpenFollowUps={vi.fn()} onOpenConversation={vi.fn()} />);
    await screen.findByText("Campaign One");
    fireEvent.click(screen.getByRole("button", { name: "CSV" }));
    await waitFor(() => expect(exportReport).toHaveBeenCalledWith("csv", "token"));
    fireEvent.click(screen.getByRole("button", { name: "XLSX" }));
    await waitFor(() => expect(exportReport).toHaveBeenCalledWith("xlsx", "token"));
  });
});
