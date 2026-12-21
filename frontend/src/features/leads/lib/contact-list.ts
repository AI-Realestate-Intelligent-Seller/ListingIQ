import { toLocalDate } from "@/features/sms/lib/sms-format";

import type { ContactListLead } from "../types/leads.types";

export const NO_TYPE = "No type";
export const NO_SOURCE = "No source";

export const leadType = (lead: ContactListLead) => lead.client_type || NO_TYPE;
export const leadSource = (lead: ContactListLead) => lead.inquiry_source || NO_SOURCE;

/** How many leads share each value of `read`. */
export function countBy(
  leads: ContactListLead[], read: (lead: ContactListLead) => string,
): [string, number][] {
  const counts = new Map<string, number>();
  for (const lead of leads) counts.set(read(lead), (counts.get(read(lead)) ?? 0) + 1);
  return [...counts];
}

export type ContactFilters = {
  search: string;
  type: string;
  reach: "" | "phone" | "email" | "email_only" | "dnc";
  chat: "" | "started" | "not_started";
  area: string;
  source: string;
  /** Added within this many days; "" for any time. */
  added: "" | "7" | "30";
};

export const NO_FILTERS: ContactFilters = {
  search: "", type: "", reach: "", chat: "", area: "", source: "", added: "",
};

const REACH: Record<Exclude<ContactFilters["reach"], "">, (lead: ContactListLead) => boolean> = {
  phone: (lead) => Boolean(lead.phone) && !lead.dnc,
  email: (lead) => Boolean(lead.email) && !lead.dnc,
  email_only: (lead) => Boolean(lead.email) && !lead.phone && !lead.dnc,
  dnc: (lead) => lead.dnc,
};

export function filterContacts(
  leads: ContactListLead[], filters: ContactFilters, now: number,
): ContactListLead[] {
  const terms = filters.search.toLowerCase().split(/\s+/).filter(Boolean);
  const since = filters.added ? now - Number(filters.added) * 86_400_000 : null;
  return leads.filter((lead) => {
    const text = [
      lead.owner_name, lead.phone, lead.email, lead.property_address,
      lead.viewed_listing, lead.area, lead.briefing, lead.inquiry_source,
    ].join(" ").toLowerCase();
    return terms.every((term) => text.includes(term))
      && (!filters.type || leadType(lead) === filters.type)
      && (!filters.reach || REACH[filters.reach](lead))
      && (!filters.chat || (lead.conversation_id !== null) === (filters.chat === "started"))
      && (!filters.area || lead.area === filters.area)
      && (!filters.source || lead.inquiry_source === filters.source)
      && (since === null || (toLocalDate(lead.created_at)?.getTime() ?? 0) >= since);
  });
}

/** Column names the importer recognises, so an exported file can come back in. */
const COLUMNS: [string, (lead: ContactListLead) => string | null][] = [
  ["Name", (lead) => lead.owner_name],
  ["Phone", (lead) => lead.phone],
  ["Email", (lead) => lead.email],
  ["Property Address", (lead) => lead.property_address],
  ["City", (lead) => lead.area],
  ["Client Type", (lead) => lead.client_type],
  ["Viewed Listing", (lead) => lead.viewed_listing],
  ["Briefing", (lead) => lead.briefing],
  ["Inquiry Source", (lead) => lead.inquiry_source],
  ["Do Not Contact", (lead) => (lead.dnc ? "Yes" : "")],
];

function cell(value: string | null): string {
  let text = value ?? "";
  // A spreadsheet runs a cell that starts like a formula. Phone numbers are safe.
  if (/^[=+\-@\t\r]/.test(text) && !/^\+\d+$/.test(text)) text = `'${text}`;
  return `"${text.replaceAll('"', '""')}"`;
}

export function contactsCsv(leads: ContactListLead[]): string {
  return [
    COLUMNS.map(([name]) => cell(name)),
    ...leads.map((lead) => COLUMNS.map(([, read]) => cell(read(lead)))),
  ].map((row) => row.join(",")).join("\r\n");
}
