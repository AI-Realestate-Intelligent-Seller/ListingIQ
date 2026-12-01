import { beforeEach, describe, expect, it, vi } from "vitest";

import { getBlob } from "@/lib/api/http-client";

import { exportFollowUps } from "./followups-api";

vi.mock("@/lib/api/http-client", () => ({
  getBlob: vi.fn(() => Promise.resolve({ blob: new Blob(), filename: "followups.xlsx" })),
  getJson: vi.fn(),
  patchJson: vi.fn(),
  postJson: vi.fn(),
}));

const request = vi.mocked(getBlob);

beforeEach(() => request.mockClear());

describe("Follow-ups export", () => {
  it("sends the category, search, and every experiment campaign", async () => {
    await exportFollowUps({
      category: "leads",
      search: "Morgan",
      campaignIds: [61, 62],
    }, "xlsx", "token");

    const url = String(request.mock.calls[0][0]);
    const params = new URLSearchParams(url.split("?")[1]);
    expect(url.startsWith("/followups/export?")).toBe(true);
    expect(params.get("category")).toBe("leads");
    expect(params.get("format")).toBe("xlsx");
    expect(params.get("search")).toBe("Morgan");
    expect(params.getAll("campaign_id")).toEqual(["61", "62"]);
    expect(request).toHaveBeenCalledWith(expect.any(String), "token");
  });
});
