import type { CSSProperties } from "react";

export type AxisTick = { value: number; share: number; label: string };
export type ChartAxis = { max: number; ticks: AxisTick[] };

// Round step sizes; finer than 1-2-5 so the tallest bar uses most of the height.
const STEPS = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
const FRACTIONAL = new Set([1.5, 2.5]);

/**
 * A value axis with four round intervals (e.g. 0/50/100/150/200 or 0%/5%/…/20%).
 * Counts never get fractional ticks; rates (0–1) are labelled as percentages.
 */
export function niceAxis(peak: number, kind: "count" | "rate" = "count"): ChartAxis {
  const scale = kind === "rate" ? 100 : 1;
  const raw = Math.max(peak * scale, 0) / 4;
  let step = 1;
  if (raw > 0) {
    const magnitude = 10 ** Math.floor(Math.log10(raw));
    step = (STEPS
      .filter((candidate) => kind === "rate" || !FRACTIONAL.has(candidate) || magnitude >= 10)
      .map((candidate) => candidate * magnitude)
      .find((candidate) => candidate >= raw) ?? 10 * magnitude);
    if (kind === "count") step = Math.max(1, Math.round(step));
  }
  const max = (step * 4) / scale;
  const ticks = [4, 3, 2, 1, 0].map((index) => {
    const value = (step * index) / scale;
    const label = kind === "rate" ? `${Number((step * index).toFixed(1))}%` : Math.round(step * index).toLocaleString();
    return { value, share: index / 4, label };
  });
  return { max, ticks };
}

/** Inline style that places a tick label at its height on an absolutely positioned axis. */
export function tickStyle(share: number): CSSProperties {
  return { "--share": share } as CSSProperties;
}
