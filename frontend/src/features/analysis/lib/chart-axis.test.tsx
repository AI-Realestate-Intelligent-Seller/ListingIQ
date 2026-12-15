import { describe, expect, it } from "vitest";

import { niceAxis } from "./chart-axis";

describe("niceAxis", () => {
  it("picks round count ticks that leave little empty headroom", () => {
    expect(niceAxis(210).ticks.map((tick) => tick.label)).toEqual(["240", "180", "120", "60", "0"]);
    expect(niceAxis(108).max).toBe(120);
    expect(niceAxis(3).ticks.map((tick) => tick.label)).toEqual(["4", "3", "2", "1", "0"]);
    expect(niceAxis(0).max).toBe(4);
  });

  it("labels rates as percentages", () => {
    expect(niceAxis(0.2, "rate").ticks.map((tick) => tick.label)).toEqual(["20%", "15%", "10%", "5%", "0%"]);
    expect(niceAxis(0.162, "rate").ticks[0].label).toBe("20%");
  });
});
