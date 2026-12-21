"use client";

import { useEffect, useState } from "react";

import { PopoverSelect } from "@/components/forms/popover-select";

import { fetchContactList, openContactChat } from "../api/leads-api";
import {
  contactsCsv, countBy, filterContacts, leadType, NO_FILTERS, NO_TYPE, type ContactFilters,
} from "../lib/contact-list";
import type { ContactListLead } from "../types/leads.types";
import { CampaignAudienceDialog } from "./campaign-audience-dialog";
import { ChipGroup } from "./chip-group";
import { ContactEditPanel } from "./contact-edit-panel";

type ContactListViewProps = {
  name: string;
  accessToken: string;
  /** Changes whenever the leads behind the page may have, to load them again. */
  refreshKey: unknown;
  onViewLead: (leadId: number) => void;
  onRemove: (leads: ContactListLead[]) => void;
  /** Opens the thread in Follow-ups. */
  onOpenConversation?: (conversationId: number) => void;
  /** Drafts a campaign for these leads and opens it in the campaign editor. */
  onCreateCampaign: (leadIds: number[]) => void;
  isDrafting: boolean;
  onError: (error: unknown, fallback: string) => void;
};

function distinct(values: (string | null)[]): string[] {
  return [...new Set(values.filter((value): value is string => Boolean(value)))].sort();
}

function downloadCsv(name: string, leads: ContactListLead[]): void {
  // The BOM lets Excel read accented names.
  const url = URL.createObjectURL(new Blob(["\ufeff", contactsCsv(leads)], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${name.replace(/[^\w-]+/g, "-")}-leads.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

/** One named contact list: the team calls, texts or emails these leads directly. */
export function ContactListView({
  name, accessToken, refreshKey, onViewLead, onRemove, onOpenConversation,
  onCreateCampaign, isDrafting, onError,
}: ContactListViewProps) {
  const [loaded, setLoaded] = useState<{ name: string; leads: ContactListLead[]; at: number } | null>(null);
  const [version, setVersion] = useState(0);
  const [filters, setFilters] = useState<ContactFilters>(NO_FILTERS);
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set());
  const [editingId, setEditingId] = useState<number | null>(null);
  const [isChoosingAudience, setIsChoosingAudience] = useState(false);
  const [isOpening, setIsOpening] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetchContactList(name, accessToken, controller.signal)
      .then((result) => setLoaded({ ...result, at: Date.now() }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) onError(error, "Could not load this list.");
      });
    return () => controller.abort();
  }, [name, accessToken, refreshKey, version, onError]);

  // Rows from the previous list must not appear under this one's name.
  if (loaded?.name !== name) return <p className="sms-muted">Loading “{name}”…</p>;
  const leads = loaded.leads;

  const types = countBy(leads, leadType);
  const shown = filterContacts(leads, filters, loaded.at);
  // Actions only ever touch rows that are on screen.
  const chosen = shown.filter((lead) => selected.has(lead.id));
  const allChosen = shown.length > 0 && chosen.length === shown.length;
  const isFiltered = Object.values(filters).some(Boolean);
  const editing = leads.find((lead) => lead.id === editingId);

  function setFilter<Key extends keyof ContactFilters>(key: Key, value: ContactFilters[Key]): void {
    setFilters((current) => ({ ...current, [key]: value }));
  }

  function toggle(leadId: number): void {
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(leadId)) next.add(leadId);
      return next;
    });
  }

  function handleRowClick(event: React.MouseEvent<HTMLTableRowElement>, leadId: number): void {
    // Links, buttons and checkboxes do their own thing; so does selecting text.
    if ((event.target as HTMLElement).closest("a, button, input, .leads-select-cell")) return;
    if (window.getSelection()?.toString()) return;
    setEditingId(leadId);
  }

  function createCampaign(): void {
    // Everyone in a campaign gets the same message, so it takes one lead type.
    if (countBy(chosen, leadType).length > 1) setIsChoosingAudience(true);
    else onCreateCampaign(chosen.map((lead) => lead.id));
  }

  async function openChat(lead: ContactListLead): Promise<void> {
    if (isOpening) return;
    setIsOpening(true);
    try {
      const threadId = lead.conversation_id ?? (await openContactChat(lead.id, accessToken)).conversation_id;
      onOpenConversation?.(threadId);
    } catch (error) {
      onError(error, "Could not open the chat.");
      setIsOpening(false);
    }
  }

  const closeEditor = () => setEditingId(null);

  const selects: { key: "reach" | "chat" | "area" | "source" | "added"; label: string; options: [string, string][] }[] = [
    { key: "reach", label: "Contact info", options: [["phone", "Has phone"], ["email", "Has email"], ["email_only", "Email only"], ["dnc", "Do not contact"]] },
    { key: "chat", label: "Chat", options: [["started", "Chat started"], ["not_started", "No chat yet"]] },
    { key: "area", label: "Area", options: distinct(leads.map((lead) => lead.area)).map((value) => [value, value]) },
    { key: "source", label: "Source", options: distinct(leads.map((lead) => lead.inquiry_source)).map((value) => [value, value]) },
    { key: "added", label: "Added", options: [["7", "Last 7 days"], ["30", "Last 30 days"]] },
  ];

  return (
    <section className="contact-list" aria-label={`${name} leads`}>
      <p className="contact-list-note">
        Click a name to text them in Follow-ups, or tick leads to create a campaign. These leads stay out of the Lead Pool, and AI replies are off. A lead added to a campaign moves to the Campaigns tab.
      </p>
      <div className="contact-list-filters">
        <input
          type="search"
          value={filters.search}
          onChange={(event) => setFilter("search", event.target.value)}
          placeholder="Search name, phone, email or address"
          aria-label="Search this list"
        />
        <ChipGroup
          label="Filter by lead type"
          value={filters.type}
          options={[["", "All", leads.length], ...types.map(([key, count]) => [key, key, count] as const)]}
          onChange={(value) => setFilter("type", value)}
        />
      </div>
      <div className="contact-list-filters contact-list-selects">
        {selects.filter(({ options }) => options.length > 0).map(({ key, label, options }) => (
          <PopoverSelect
            key={key}
            label={label}
            value={filters[key] as string}
            className={filters[key] ? "on" : undefined}
            options={[["", "All"], ...options]}
            onChange={(value) => setFilter(key, value as never)}
          />
        ))}
        {isFiltered ? (
          <button type="button" className="leads-clear" onClick={() => setFilters(NO_FILTERS)}>Clear filters</button>
        ) : null}
        <span className="sms-muted">{shown.length} of {leads.length}</span>
      </div>

      {chosen.length > 0 ? (
        <div className="leads-selection-bar" role="status">
          <strong>{chosen.length} {chosen.length === 1 ? "lead" : "leads"} selected</strong>
          <button type="button" className="leads-clear" onClick={() => setSelected(new Set())}>Clear selection</button>
          <div className="leads-selection-actions">
            <button type="button" className="sms-button-secondary" onClick={() => onRemove(chosen)}>Remove</button>
            <button type="button" className="sms-button-secondary" onClick={() => downloadCsv(name, chosen)}>Export CSV</button>
            <button
              type="button"
              className="button"
              disabled={isDrafting}
              onClick={createCampaign}
            >
              {isDrafting ? "Opening…" : "✦ Create campaign"}
            </button>
          </div>
        </div>
      ) : null}

      <div className="leads-table-wrap">
        <table className="leads-table">
          <thead>
            <tr>
              <th scope="col" className="leads-select-cell">
                <input
                  type="checkbox"
                  checked={allChosen}
                  ref={(box) => { if (box) box.indeterminate = chosen.length > 0 && !allChosen; }}
                  onChange={() => setSelected(new Set(allChosen ? [] : shown.map((lead) => lead.id)))}
                  aria-label="Select all shown leads"
                />
              </th>
              <th scope="col">Name</th>
              <th scope="col">Type</th>
              <th scope="col">Source</th>
              <th scope="col">Phone</th>
              <th scope="col">Email</th>
              <th scope="col">Property</th>
              <th scope="col">Briefing</th>
              <th scope="col"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.map((lead) => {
              const who = lead.owner_name || lead.phone || lead.email || "lead";
              return (
                <tr
                  key={lead.id}
                  className={selected.has(lead.id) ? "selected" : undefined}
                  onClick={(event) => handleRowClick(event, lead.id)}
                >
                  <td className="leads-select-cell">
                    <input
                      type="checkbox"
                      checked={selected.has(lead.id)}
                      onChange={() => toggle(lead.id)}
                      aria-label={`Select ${who}`}
                    />
                  </td>
                  <td>
                    <button
                      type="button"
                      className="leads-owner"
                      onClick={() => void openChat(lead)}
                      title={`Text ${who} in Follow-ups`}
                    >
                      {lead.owner_name || "Unnamed lead"}
                    </button>
                    {lead.dnc ? <span className="leads-stage dnc">Do not contact</span> : null}
                    {lead.conversation_id !== null && !lead.dnc ? <span className="leads-address">Chat started</span> : null}
                  </td>
                  <td>{lead.client_type || "—"}</td>
                  <td>{lead.inquiry_source || "—"}</td>
                  <td>{lead.phone ? <a href={`tel:${lead.phone}`}>{lead.phone}</a> : "—"}</td>
                  <td>{lead.email ? <a href={`mailto:${lead.email}`}>{lead.email}</a> : "—"}</td>
                  <td>
                    {lead.property_address
                      || (lead.viewed_listing ? `Viewed: ${lead.viewed_listing}` : lead.area || "—")}
                  </td>
                  <td><span className="contact-list-briefing" title={lead.briefing ?? undefined}>{lead.briefing || "—"}</span></td>
                  <td className="leads-row-actions">
                    <button
                      type="button"
                      className="sms-icon-button"
                      onClick={() => setEditingId(lead.id)}
                      aria-label={`Edit ${who}`}
                      title="Edit lead"
                    >
                      ✎
                    </button>
                    <button
                      type="button"
                      className="sms-icon-button"
                      onClick={() => onViewLead(lead.id)}
                      aria-label={`View details for ${who}`}
                      title="View details"
                    >
                      ⓘ
                    </button>
                    <button
                      type="button"
                      className="sms-icon-button"
                      onClick={() => onRemove([lead])}
                      aria-label={`Remove ${who}`}
                      title="Remove from list"
                    >
                      🗑
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {shown.length === 0 ? (
          <p className="contact-list-note">
            {leads.length === 0 ? "Every lead on this list is in a campaign. Find them in the Campaigns tab." : "No leads match."}
          </p>
        ) : null}
      </div>

      {isChoosingAudience ? (
        <CampaignAudienceDialog
          leads={chosen}
          onClose={() => setIsChoosingAudience(false)}
          onConfirm={(leadIds) => {
            setIsChoosingAudience(false);
            onCreateCampaign(leadIds);
          }}
        />
      ) : null}

      {editing ? (
        <ContactEditPanel
          key={editing.id}
          lead={editing}
          types={types.map(([key]) => key).filter((value) => value !== NO_TYPE)}
          accessToken={accessToken}
          onClose={closeEditor}
          onSaved={() => {
            closeEditor();
            setVersion((current) => current + 1);
          }}
          onViewDetails={() => {
            closeEditor();
            onViewLead(editing.id);
          }}
        />
      ) : null}
    </section>
  );
}
