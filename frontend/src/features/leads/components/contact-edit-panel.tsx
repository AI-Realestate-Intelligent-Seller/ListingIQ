"use client";

import { useCallback, useEffect, useState } from "react";

import { updateContact } from "../api/leads-api";
import type { ContactListEdit, ContactListLead } from "../types/leads.types";

type ContactEditPanelProps = {
  lead: ContactListLead;
  /** Types already on the list, offered as suggestions. */
  types: string[];
  accessToken: string;
  onClose: () => void;
  onSaved: () => void;
  onViewDetails: () => void;
};

type Field = keyof ContactListEdit;

const FIELDS: { key: Field; label: string; type?: string; max: number }[] = [
  { key: "owner_name", label: "Name", max: 255 },
  { key: "client_type", label: "Type", max: 60 },
  { key: "phone", label: "Phone", type: "tel", max: 50 },
  { key: "email", label: "Email", type: "email", max: 255 },
  { key: "property_address", label: "Property address", max: 500 },
  { key: "area", label: "Area", max: 120 },
  { key: "briefing", label: "Briefing", max: 4000 },
];

/** Correct a contact-list lead. Importing the file again keeps the corrections. */
export function ContactEditPanel({
  lead, types, accessToken, onClose, onSaved, onViewDetails,
}: ContactEditPanelProps) {
  const [changes, setChanges] = useState<ContactListEdit>({});
  const [isSaving, setIsSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");
  const isDirty = FIELDS.some(({ key }) => changes[key] !== undefined && changes[key] !== (lead[key] ?? ""));

  const leave = useCallback((next: () => void) => {
    if (!isDirty || window.confirm("Discard your changes to this lead?")) next();
  }, [isDirty]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") leave(onClose);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [leave, onClose]);

  async function handleSave(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!isDirty || isSaving) return;
    setIsSaving(true);
    setErrorMessage("");
    try {
      await updateContact(lead.id, changes, accessToken);
      onSaved();
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "Could not save the lead.");
      setIsSaving(false);
    }
  }

  const who = lead.owner_name || lead.phone || lead.email || "Unnamed lead";
  return (
    <>
      <div className="leads-drawer-scrim open" role="presentation" onClick={() => leave(onClose)} />
      <aside className="leads-drawer open" role="dialog" aria-modal="true" aria-label={`Edit ${who}`}>
        <header className="leads-drawer-header">
          <div>
            <span className="sms-eyebrow">EDIT LEAD</span>
            <h3>{who}</h3>
          </div>
          <button type="button" className="sms-icon-button" onClick={() => leave(onClose)} aria-label="Close editor">✕</button>
        </header>
        <form className="contact-edit" onSubmit={handleSave}>
          <div className="leads-drawer-body">
            {FIELDS.map(({ key, label, type, max }) => {
              const field = {
                value: changes[key] ?? lead[key] ?? "",
                maxLength: max,
                disabled: isSaving,
                onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
                  setChanges((current) => ({ ...current, [key]: event.target.value })),
              };
              return (
                <label key={key} className="sms-field">
                  <span>{label}</span>
                  {key === "briefing"
                    ? <textarea rows={5} {...field} />
                    : <input type={type ?? "text"} list={key === "client_type" ? "contact-types" : undefined} {...field} />}
                </label>
              );
            })}
            <datalist id="contact-types">
              {types.map((value) => <option key={value} value={value} />)}
            </datalist>
            {lead.viewed_listing ? <p className="leads-drawer-note">Viewed: {lead.viewed_listing}</p> : null}
            {errorMessage ? <p className="sms-error" role="alert">{errorMessage}</p> : null}
          </div>
          <footer className="leads-drawer-actions">
            <button type="submit" className="button" disabled={!isDirty || isSaving}>
              {isSaving ? "Saving…" : "Save changes"}
            </button>
            <button type="button" className="sms-button-secondary" onClick={() => leave(onViewDetails)}>
              Full details
            </button>
          </footer>
        </form>
      </aside>
    </>
  );
}
