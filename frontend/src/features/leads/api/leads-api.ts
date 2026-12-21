import { getBlob, getJson, patchJson, postFile, postForm, postJson } from "@/lib/api/http-client";
import { loadQueryWithProgress, type QueryProgress } from "@/lib/api/query-progress";

import type {
  ContactListEdit,
  ContactListLead,
  ImportPreview,
  LeadDetail,
  LeadHistory,
  LeadImportResult,
  LeadMessageResult,
  LeadPoolResponse,
  LeadQuery,
} from "../types/leads.types";

const LEADS = "/leads";

function leadPoolQuery(query: LeadQuery): string {
  const params = new URLSearchParams();
  if (query.search) params.set("search", query.search);
  for (const value of query.addresses ?? []) params.append("address", value);
  if (query.stage) params.set("stage", query.stage);
  // Repeated keys — the API requires every listed signal to be present.
  for (const key of query.signals ?? []) params.append("signal", key);
  // Location is the other way round: any one of the listed places matches.
  for (const key of query.states ?? []) params.append("state", key);
  for (const key of query.cities ?? []) params.append("city", key);
  for (const key of query.zips ?? []) params.append("zip", key);
  if (query.bounds) {
    params.set("north", String(query.bounds.north));
    params.set("south", String(query.bounds.south));
    params.set("east", String(query.bounds.east));
    params.set("west", String(query.bounds.west));
  }
  if (query.polygon && query.polygon.length >= 3) {
    params.set("polygon", JSON.stringify(query.polygon));
  }

  return params.toString();
}

export function fetchLeadPool(
  query: LeadQuery,
  accessToken: string,
  signal?: AbortSignal,
  onProgress?: (progress: QueryProgress<LeadPoolResponse>) => void,
): Promise<LeadPoolResponse> {
  const suffix = leadPoolQuery(query);
  if (onProgress) {
    return loadQueryWithProgress({
      startPath: `${LEADS}/load${suffix ? `?${suffix}` : ""}`,
      fallback: () => getJson<LeadPoolResponse>(
        `${LEADS}${suffix ? `?${suffix}` : ""}`,
        accessToken,
        signal,
      ),
      accessToken,
      signal,
      onProgress,
    });
  }
  return getJson<LeadPoolResponse>(`${LEADS}${suffix ? `?${suffix}` : ""}`, accessToken, signal);
}

export function exportLeadPool(
  query: LeadQuery,
  format: "csv" | "xlsx",
  accessToken: string,
): Promise<{ blob: Blob; filename: string | null }> {
  const params = leadPoolQuery(query);
  const suffix = params ? `${params}&format=${format}` : `format=${format}`;
  return getBlob(`${LEADS}/export?${suffix}`, accessToken);
}

/** The leads on one named contact list. */
export function fetchContactList(
  name: string,
  accessToken: string,
  signal?: AbortSignal,
): Promise<{ name: string; leads: ContactListLead[] }> {
  return getJson(`${LEADS}/contact-list?${new URLSearchParams({ name })}`, accessToken, signal);
}

/** Correct a contact-list lead. Only the fields given change. */
export function updateContact(
  leadId: number,
  changes: ContactListEdit,
  accessToken: string,
): Promise<ContactListLead> {
  return patchJson(`${LEADS}/contact-list/${leadId}`, changes, accessToken);
}

/** The text thread for a contact-list lead, created if needed. Sends nothing. */
export function openContactChat(
  leadId: number,
  accessToken: string,
): Promise<{ conversation_id: number }> {
  return postJson(`${LEADS}/contact-list/${leadId}/chat`, {}, accessToken);
}

/** One lead in full, for the details drawer. */
export function fetchLead(
  leadId: number,
  accessToken: string,
  signal?: AbortSignal,
): Promise<LeadDetail> {
  return getJson<LeadDetail>(`${LEADS}/${leadId}`, accessToken, signal);
}

/** The lead's full timeline — intake, campaign attach, assignment moves,
    AI/agent handoffs, meeting booked — oldest first. */
export function fetchLeadHistory(
  leadId: number,
  accessToken: string,
  signal?: AbortSignal,
): Promise<LeadHistory> {
  return getJson<LeadHistory>(`${LEADS}/${leadId}/history`, accessToken, signal);
}

/** Dry run: what the file would import, so the options can show real numbers. */
export function previewImport(file: File, accessToken: string): Promise<ImportPreview> {
  return postFile<ImportPreview>(`${LEADS}/preview`, file, accessToken);
}

/** Re-run the dry run on the staged file with a different mapping or destination. */
export function repreviewImport(
  token: string,
  mapping: Record<string, string>,
  sheet: string,
  contactList: boolean,
  accessToken: string,
): Promise<ImportPreview> {
  return postForm<ImportPreview>(
    `${LEADS}/preview`,
    { token, mapping: JSON.stringify(mapping), sheet, contact_list: String(contactList) },
    accessToken,
  );
}

/**
 * Imports the file the preview already staged, identified by its token — a
 * large spreadsheet is never uploaded twice.
 */
export function importLeads(
  token: string,
  options: { limit: number; mapping: Record<string, string>; sheet: string; listName: string },
  accessToken: string,
): Promise<LeadImportResult> {
  return postForm<LeadImportResult>(
    `${LEADS}/import`,
    {
      token,
      limit: String(options.limit),
      mapping: JSON.stringify(options.mapping),
      sheet: options.sheet,
      list_name: options.listName,
    },
    accessToken,
  );
}

/** Bulk removal. POST, not DELETE: the selection travels in the body. */
export function deleteLeads(leadIds: number[], accessToken: string): Promise<{ deleted: number }> {
  return postJson<{ deleted: number }, { lead_ids: number[] }>(
    `${LEADS}/delete`,
    { lead_ids: leadIds },
    accessToken,
  );
}

/**
 * Text one lead now, from the pool, without building a campaign. `phones`
 * chooses which of the lead's numbers to reach; omitted, the API texts every
 * contactable one. The thread is filed under "Individually contacted".
 */
export function messageLead(
  leadId: number,
  text: string,
  phones: string[] | undefined,
  accessToken: string,
): Promise<LeadMessageResult> {
  return postJson<LeadMessageResult, { text: string; phones?: string[] }>(
    `${LEADS}/${leadId}/message`,
    phones ? { text, phones } : { text },
    accessToken,
  );
}
