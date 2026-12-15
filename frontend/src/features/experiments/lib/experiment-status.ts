import type { Experiment } from "../types/experiments.types";

/** The lifecycle stage shown to users, finer than the stored status. */
export type ExperimentStage = "scheduled" | "processing" | "in_progress" | "running" | "failed" | "cancelled";

export const EXPERIMENT_STAGE_LABELS: Record<ExperimentStage, string> = {
  scheduled: "Scheduled",
  processing: "Processing",
  in_progress: "In progress",
  running: "Running",
  failed: "Failed",
  cancelled: "Cancelled",
};

export const EXPERIMENT_STAGE_FILTERS: [ExperimentStage | "all", string][] = [
  ["all", "All statuses"],
  ["running", EXPERIMENT_STAGE_LABELS.running],
  ["in_progress", EXPERIMENT_STAGE_LABELS.in_progress],
  ["processing", EXPERIMENT_STAGE_LABELS.processing],
  ["scheduled", EXPERIMENT_STAGE_LABELS.scheduled],
  ["failed", EXPERIMENT_STAGE_LABELS.failed],
];

/**
 * Scheduled: waiting for its launch time. Processing: the launch is preparing
 * phone lookups and queues. In progress: opening messages are still sending.
 * Running: outreach finished and replies and follow-ups are being collected.
 */
export function experimentStage(experiment: Pick<Experiment, "status" | "outreach_complete">): ExperimentStage {
  if (experiment.status === "launching") return "processing";
  if (experiment.status === "running") return experiment.outreach_complete ? "running" : "in_progress";
  return experiment.status;
}

export function experimentStageDescription(experiment: Experiment): string {
  switch (experimentStage(experiment)) {
    case "scheduled": return "Leads are reserved. Phone lookup and sending start at the scheduled launch time.";
    case "processing": return "Looking up phone numbers and queueing outreach. This updates automatically.";
    case "in_progress": return "Opening messages are sending. Results fill in as messages are delivered.";
    case "running": return "Outreach is complete. Replies and follow-ups are still being collected.";
    case "failed": return experiment.error || "The launch stopped before outreach could be sent.";
    case "cancelled": return "This experiment was cancelled before launch. Its leads were released.";
  }
}

/** Server timestamps are UTC even when they arrive without an offset. */
export function parseServerDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const date = new Date(/[Z+]$|[+-]\d{2}:\d{2}$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatInTimeZone(value: string | null | undefined, timeZone: string): string {
  const date = parseServerDate(value);
  if (!date) return "—";
  try {
    return date.toLocaleString(undefined, { timeZone, dateStyle: "medium", timeStyle: "short" });
  } catch {
    return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }
}
