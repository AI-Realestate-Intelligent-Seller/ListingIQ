"use client";

import { useEffect, useRef, useState } from "react";

import { cancelExperiment, getExperiment, renameExperiment } from "../api/experiments-api";
import { EXPERIMENT_STAGE_LABELS, experimentStage, experimentStageDescription, formatInTimeZone } from "../lib/experiment-status";
import type { Experiment } from "../types/experiments.types";

export function ExperimentDetailMenu({ experiment, token, onEditFollowup, onAddRandomLeads, onUpdated, onError }: {
  experiment: Experiment;
  token: string;
  onEditFollowup: () => void;
  onAddRandomLeads: () => void;
  /** Receives the experiment after a rename or cancellation. */
  onUpdated: (updated: Experiment) => void;
  onError: (message: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(experiment.name);
  const [saving, setSaving] = useState(false);
  const [outreachOpen, setOutreachOpen] = useState(false);
  const [outreachDetail, setOutreachDetail] = useState<Experiment | null>(null);
  const [outreachLoading, setOutreachLoading] = useState(false);
  const [outreachError, setOutreachError] = useState("");
  const [statusOpen, setStatusOpen] = useState(false);
  const [confirmingCancel, setConfirmingCancel] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  useEffect(() => {
    if (!outreachOpen && !statusOpen) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setOutreachOpen(false); setStatusOpen(false); }
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [outreachOpen, statusOpen]);

  async function confirmCancel() {
    setCancelling(true);
    onError("");
    try {
      onUpdated(await cancelExperiment(experiment.id, token));
      setConfirmingCancel(false);
    } catch (cause) {
      onError(cause instanceof Error ? cause.message : "Could not cancel the experiment.");
    } finally {
      setCancelling(false);
    }
  }

  async function openOutreachDetail() {
    setOpen(false);
    setOutreachOpen(true);
    setOutreachLoading(true);
    setOutreachError("");
    try {
      setOutreachDetail(await getExperiment(experiment.id, token));
    } catch (cause) {
      setOutreachError(cause instanceof Error ? cause.message : "Could not load outreach details.");
    } finally {
      setOutreachLoading(false);
    }
  }

  async function saveName() {
    if (!name.trim()) return;
    setSaving(true);
    onError("");
    try {
      const updated = await renameExperiment(experiment.id, name.trim(), token);
      onUpdated(updated);
      setRenaming(false);
    } catch (cause) {
      onError(cause instanceof Error ? cause.message : "Could not rename the experiment.");
    } finally {
      setSaving(false);
    }
  }

  return <>
    <div className="analysis-experiment-menu" ref={menuRef}>
      <button type="button" className="analysis-experiment-menu-trigger" aria-label="Experiment actions" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((value) => !value)}>•••</button>
      {open ? <div className="analysis-experiment-menu-options" role="menu">
        <button type="button" role="menuitem" onClick={() => { setOpen(false); setStatusOpen(true); }}>Status details</button>
        {experiment.status !== "scheduled" ? <button type="button" role="menuitem" onClick={() => void openOutreachDetail()}>Outreach details</button> : null}
        {experiment.status === "running" ? <button type="button" role="menuitem" onClick={() => { setOpen(false); onEditFollowup(); }}>Edit follow-up details</button> : null}
        {experiment.status === "running" ? <button type="button" role="menuitem" onClick={() => { setOpen(false); onAddRandomLeads(); }}>Add random leads</button> : null}
        <button type="button" role="menuitem" onClick={() => { setName(experiment.name); setOpen(false); setRenaming(true); }}>Rename experiment</button>
        {experiment.status === "scheduled" ? <button type="button" role="menuitem" className="danger" onClick={() => { setOpen(false); setConfirmingCancel(true); }}>Cancel experiment</button> : null}
      </div> : null}
    </div>
    {renaming ? <div className="analysis-rename-backdrop" role="presentation">
      <form className="analysis-rename-dialog" role="dialog" aria-modal="true" aria-labelledby="analysis-rename-title" onSubmit={(event) => { event.preventDefault(); void saveName(); }}>
        <div><span>EXPERIMENT</span><h3 id="analysis-rename-title">Rename experiment</h3><p>Variant campaign names will be updated automatically.</p></div>
        <label><span>Experiment name</span><input autoFocus maxLength={200} value={name} onChange={(event) => setName(event.target.value)} /></label>
        <footer><button type="button" onClick={() => setRenaming(false)}>Cancel</button><button type="submit" className="button" disabled={saving || !name.trim()}>{saving ? "Saving…" : "Save name"}</button></footer>
      </form>
    </div> : null}
    {confirmingCancel ? <div className="analysis-rename-backdrop" role="presentation">
      <form className="analysis-rename-dialog" role="dialog" aria-modal="true" aria-labelledby="analysis-cancel-title" onSubmit={(event) => { event.preventDefault(); void confirmCancel(); }}>
        <div><span>EXPERIMENT</span><h3 id="analysis-cancel-title">Cancel this experiment?</h3><p>{experiment.name} will not launch on {formatInTimeZone(experiment.scheduled_at, experiment.timezone)}. Its reserved leads are released.</p></div>
        <footer><button type="button" onClick={() => setConfirmingCancel(false)}>Keep scheduled</button><button type="submit" className="button danger" disabled={cancelling}>{cancelling ? "Cancelling…" : "Cancel experiment"}</button></footer>
      </form>
    </div> : null}
    {statusOpen ? <div className="analysis-outreach-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setStatusOpen(false); }}>
      <section className="analysis-outreach-dialog analysis-status-dialog" role="dialog" aria-modal="true" aria-labelledby="analysis-status-title">
        <header><div><span>STATUS DETAILS</span><h3 id="analysis-status-title">{experiment.name}</h3><p>Where this experiment is in its launch and outreach lifecycle.</p></div><button type="button" aria-label="Close status details" onClick={() => setStatusOpen(false)}>×</button></header>
        <StatusDetail experiment={experiment} />
      </section>
    </div> : null}
    {outreachOpen ? <div className="analysis-outreach-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setOutreachOpen(false); }}>
      <section className="analysis-outreach-dialog" role="dialog" aria-modal="true" aria-labelledby="analysis-outreach-title">
        <header><div><span>OUTREACH DETAILS</span><h3 id="analysis-outreach-title">{experiment.name}</h3><p>See exactly how the selected audience became completed outreach.</p></div><button type="button" aria-label="Close outreach details" onClick={() => setOutreachOpen(false)}>×</button></header>
        {outreachLoading ? <p className="analysis-outreach-state">Loading outreach details…</p> : null}
        {outreachError ? <p className="analysis-outreach-error" role="alert">{outreachError}</p> : null}
        {!outreachLoading && !outreachError && outreachDetail ? <OutreachDetail experiment={outreachDetail} /> : null}
      </section>
    </div> : null}
  </>;
}

function StatusDetail({ experiment }: { experiment: Experiment }) {
  const stage = experimentStage(experiment);
  const rows: [string, string][] = [
    ["Status", EXPERIMENT_STAGE_LABELS[stage]],
    ["Scheduled for", formatInTimeZone(experiment.scheduled_at, experiment.timezone)],
    ["Launched", experiment.launched_at ? formatInTimeZone(experiment.launched_at, experiment.timezone) : "Not yet"],
    ["Time zone", experiment.timezone],
    ["Opening outreach", experiment.status === "running" ? (experiment.outreach_complete ? "Finished sending" : "Still sending") : "Not started"],
    ["Groups", String(experiment.variants.length || experiment.campaign_ids.length)],
    ["Leads selected", experiment.total_leads.toLocaleString()],
    ["Conversations", experiment.outreach_conversations.toLocaleString()],
    ["Expected maximum cost", `$${experiment.expected_max_cost.toFixed(2)}`],
    ["Created", formatInTimeZone(experiment.created_at, experiment.timezone)],
  ];
  if (experiment.cancelled_at) rows.push(["Cancelled", formatInTimeZone(experiment.cancelled_at, experiment.timezone)]);
  return <div className="analysis-outreach-content">
    <p className={`analysis-status-callout ${stage}`}><span className={`experiment-status ${stage}`}>{EXPERIMENT_STAGE_LABELS[stage]}</span>{experimentStageDescription(experiment)}</p>
    <dl className="analysis-status-facts">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  </div>;
}

function OutreachDetail({ experiment }: { experiment: Experiment }) {
  const notContacted = experiment.not_contacted ?? [];
  const outreached = experiment.outreached_leads ?? 0;
  const unavailableCount = experiment.outreach_complete
    ? Math.max(experiment.total_leads - outreached, notContacted.length)
    : notContacted.length;
  return <div className="analysis-outreach-content">
    <div className="analysis-outreach-metrics" aria-label="Outreach totals">
      <article><span>Leads selected</span><strong>{experiment.total_leads.toLocaleString()}</strong><small>Accepted into the experiment</small></article>
      <article><span>Outreached</span><strong>{outreached.toLocaleString()}</strong><small>Opening message delivered or accepted</small></article>
      <article><span>Not contacted</span><strong>{unavailableCount.toLocaleString()}</strong><small>No opening message was sent</small></article>
      <article><span>Conversations</span><strong>{experiment.outreach_conversations.toLocaleString()}</strong><small>Distinct owner threads created</small></article>
    </div>
    <section className="analysis-not-contacted">
      <div><span>NOT CONTACTED</span><h4>{unavailableCount ? `${unavailableCount} selected ${unavailableCount === 1 ? "lead was" : "leads were"} not reached` : "Every selected lead was reached"}</h4><p>{unavailableCount ? "These leads were stopped before a valid opening message could be sent." : "There are no outreach exceptions for this experiment."}</p></div>
      {notContacted.length ? <div className="analysis-not-contacted-list">{notContacted.map((lead) => <article key={`${lead.lead_id}-${lead.variant}`}>
        <div><strong>{lead.owner_name || `Lead #${lead.lead_id}`}</strong><span>{lead.property_address || "No property address"}</span><small>{lead.variant}</small></div>
        <p><span>Reason</span>{lead.reason}</p>
      </article>)}</div> : unavailableCount ? <p className="analysis-outreach-state">The total is available, but this older outreach does not have a per-lead reason recorded.</p> : null}
    </section>
  </div>;
}
