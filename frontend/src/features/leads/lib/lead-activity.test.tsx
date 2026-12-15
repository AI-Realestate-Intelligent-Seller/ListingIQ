import { describe, expect, it } from "vitest";

import { leadActivity } from "./lead-activity";

const now = Date.parse("2026-12-15T12:00:00Z");

describe("leadActivity", () => {
  it("shows the real last activity when the lead was contacted", () => {
    expect(leadActivity({ last_activity_at: "2026-12-15T09:00:00", created_at: "2026-09-19T08:00:00" }, "relative", now).label).toBe("3 hours ago");
  });

  it("falls back to the import date instead of 'Just added' for never-contacted leads", () => {
    const activity = leadActivity({ last_activity_at: null, created_at: "2026-12-05T12:00:00" }, "relative", now);
    expect(activity.label).toBe("Added 10 days ago");
    expect(activity.title).toContain("Not contacted yet");
    expect(leadActivity({ last_activity_at: null, created_at: "2026-09-19T12:00:00" }, "relative", now).label).toMatch(/^Added Sep 19, 2026$/);
  });

  it("shows when a non-mobile number was checked instead of the import date", () => {
    const lead = { last_activity_at: null, phone_lookup_at: "2026-11-27T12:00:00", created_at: "2026-10-09T19:39:39" };
    expect(leadActivity(lead, "date", now).label).toMatch(/^Number checked Nov 27, 2026$/);
    expect(leadActivity(lead, "relative", now).label).toBe("Number checked 18 days ago");
    // A message after the check is the more recent activity.
    expect(leadActivity({ ...lead, last_activity_at: "2026-12-15T09:00:00" }, "relative", now).label).toBe("3 hours ago");
  });

  it("uses dates in date style and a dash when nothing is known", () => {
    expect(leadActivity({ last_activity_at: null, created_at: "2026-10-09T12:00:00" }, "date", now).label).toMatch(/^Added Oct 9, 2026$/);
    expect(leadActivity({ last_activity_at: null, created_at: null }, "relative", now).label).toBe("—");
  });
});
