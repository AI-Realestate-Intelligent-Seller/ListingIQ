/**
 * "Last activity" for a lead row: the most recent thing that happened to it.
 *
 * - last_activity_at: the latest message in its conversation.
 * - phone_lookup_at: when its number's line type was checked. For a non-mobile
 *   lead this is the only activity, since the campaign never texts it.
 * - created_at: when it was imported, labelled "Added …", for leads with
 *   neither (so an old import no longer reads as "Just added").
 */

function parseStamp(value: string | null | undefined): Date | null {
  if (!value) return null;
  // The API sends naive UTC timestamps; treat a value without an offset as UTC.
  const stamp = new Date(/[Z+]|-\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(stamp.getTime()) ? null : stamp;
}

export function formatRelative(stamp: Date, now = Date.now()): string {
  const minutes = Math.round((now - stamp.getTime()) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} ${minutes === 1 ? "minute" : "minutes"} ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} ${days === 1 ? "day" : "days"} ago`;
  return stamp.toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" });
}

function formatDate(stamp: Date): string {
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(stamp);
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export type LeadActivity = { label: string; title: string };

export function leadActivity(
  lead: { last_activity_at: string | null; phone_lookup_at?: string | null; created_at?: string | null },
  style: "relative" | "date" = "relative",
  now = Date.now(),
): LeadActivity {
  const format = (stamp: Date) => (style === "relative" ? formatRelative(stamp, now) : formatDate(stamp));
  const activity = parseStamp(lead.last_activity_at);
  const checked = parseStamp(lead.phone_lookup_at);
  if (checked && (!activity || checked > activity)) {
    return { label: `Number checked ${format(checked)}`, title: `Line type checked ${checked.toLocaleString()}` };
  }
  if (activity) return { label: capitalize(format(activity)), title: `Last activity ${activity.toLocaleString()}` };
  const added = parseStamp(lead.created_at);
  if (added) return { label: `Added ${format(added)}`, title: `Not contacted yet · added ${added.toLocaleString()}` };
  return { label: "—", title: "No activity yet" };
}
