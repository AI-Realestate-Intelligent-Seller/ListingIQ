"use client";

import { useState } from "react";

import { countBy, leadSource, leadType } from "../lib/contact-list";
import type { ContactListLead } from "../types/leads.types";
import { ChipGroup } from "./chip-group";

type CampaignAudienceDialogProps = {
  /** The selection, holding more than one lead type. */
  leads: ContactListLead[];
  onClose: () => void;
  onConfirm: (leadIds: number[]) => void;
};

/**
 * Narrows a mixed selection to one lead type, and optionally one source. A
 * campaign sends everyone the same message, so a buyer and a seller cannot
 * share one.
 */
export function CampaignAudienceDialog({ leads, onClose, onConfirm }: CampaignAudienceDialogProps) {
  const [type, setType] = useState("");
  const [source, setSource] = useState("");

  const ofType = leads.filter((lead) => leadType(lead) === type);
  const sources = countBy(ofType, leadSource);
  const included = ofType.filter((lead) => !source || leadSource(lead) === source);
  const leftOut = leads.length - included.length;

  return (
    <div className="sms-dialog-scrim" role="presentation" onClick={onClose}>
      <section
        className="sms-dialog campaign-audience"
        role="dialog"
        aria-modal="true"
        aria-labelledby="campaign-audience-title"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => { if (event.key === "Escape") onClose(); }}
      >
        <header>
          <h2 id="campaign-audience-title">Who is this campaign for?</h2>
          <button type="button" className="sms-icon-button" onClick={onClose} aria-label="Close" autoFocus>✕</button>
        </header>
        <p>You selected different lead types. Everyone in a campaign gets the same message, so pick one type.</p>

        <h3>Lead type</h3>
        <ChipGroup
          label="Lead type"
          value={type}
          options={countBy(leads, leadType).map(([key, count]) => [key, key, count])}
          onChange={(next) => {
            setType(next);
            setSource("");
          }}
        />
        {sources.length > 1 ? (
          <>
            <h3>Source</h3>
            <ChipGroup
              label="Source"
              value={source}
              options={[["", "All sources", ofType.length], ...sources.map(([key, count]) => [key, key, count] as const)]}
              onChange={setSource}
            />
          </>
        ) : null}

        {type && leftOut > 0 ? (
          <p role="status">The other {leftOut} selected {leftOut === 1 ? "lead stays" : "leads stay"} on this list.</p>
        ) : null}
        <div className="sms-dialog-actions">
          <button type="button" className="sms-button-secondary" onClick={onClose}>Cancel</button>
          <button
            type="button"
            className="button"
            disabled={!type}
            onClick={() => onConfirm(included.map((lead) => lead.id))}
          >
            {type ? `Create campaign for ${included.length} ${included.length === 1 ? "lead" : "leads"}` : "Create campaign"}
          </button>
        </div>
      </section>
    </div>
  );
}
