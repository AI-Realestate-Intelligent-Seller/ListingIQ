"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { Toast, type ToastTone } from "@/components/toast/toast";

import { previewExperimentFollowup, updateExperimentFollowup } from "../api/experiments-api";
import type { Experiment, ExperimentFollowupPreview, ExperimentVariant } from "../types/experiments.types";

const DEFAULT_FOLLOWUP = "Hi {{first_name}}, just following up about {{address}}. Would you be open to a brief conversation?";

function scheduledLabel(value: string, timeZone: string): string {
  const stamp = new Date(/[Z+]$/.test(value) ? value : `${value}Z`);
  try { return stamp.toLocaleString([], { timeZone, dateStyle: "medium", timeStyle: "short" }); }
  catch { return stamp.toLocaleString(); }
}

function VariantFollowupEditor({ experiment, variant, token, onSaved, onError, onToast }: {
  experiment: Experiment;
  variant: ExperimentVariant;
  token: string;
  onSaved: (updated: Experiment) => void;
  onError: (message: string) => void;
  onToast: (message: string, tone: ToastTone) => void;
}) {
  const [enabled, setEnabled] = useState(variant.followup_enabled);
  const [message, setMessage] = useState(variant.followup_template || DEFAULT_FOLLOWUP);
  const [delay, setDelay] = useState(variant.followup_delay_hours ?? 48);
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<ExperimentFollowupPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const editable = variant.followup_editable !== false;

  useEffect(() => {
    if (!editable || !enabled || !message.trim()) return;
    let active = true;
    const timer = window.setTimeout(() => {
      setPreviewLoading(true);
      previewExperimentFollowup(experiment.id, variant.campaign_id, message, token)
        .then((result) => {
          if (!active) return;
          setPreview(result);
          setPreviewError("");
        })
        .catch((cause: unknown) => {
          if (!active) return;
          setPreview(null);
          setPreviewError(cause instanceof Error ? cause.message : "Could not build the lead preview.");
        })
        .finally(() => { if (active) setPreviewLoading(false); });
    }, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [editable, enabled, experiment.id, message, token, variant.campaign_id]);

  async function save(sendNow = false) {
    setSaving(true);
    onError("");
    if (sendNow) {
      onToast(`Starting ${variant.label} follow-up for all ${preview?.unreplied_count ?? "eligible"} unreplied owners…`, "success");
    }
    try {
      const updated = await updateExperimentFollowup(experiment.id, variant.campaign_id, {
        followup_enabled: enabled,
        followup_template: message,
        followup_delay_hours: delay,
        send_now: sendNow,
      }, token);
      onSaved(updated);
      if (sendNow) {
        const count = preview?.unreplied_count ?? 0;
        onToast(`${variant.label} follow-up queued for ${count} ${count === 1 ? "owner" : "owners"}. Replied owners were skipped.`, "success");
      }
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not update the follow-up.";
      onError(message);
      if (sendNow) onToast(`Could not start ${variant.label} follow-up. ${message}`, "error");
    } finally {
      setSaving(false);
    }
  }

  return <article className="experiment-launched-followup-card">
    <header><div><strong>{variant.label}</strong><small>{variant.lead_count} leads</small></div>{variant.followup_scheduled_at ? <span>Next: {scheduledLabel(variant.followup_scheduled_at, experiment.timezone)}</span> : null}</header>
    {editable ? <>
      <label className="toggle"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /><span><strong>Send follow-up</strong><small>Only owners who have not replied</small></span></label>
      {enabled ? <>
        <label><span>Follow-up message</span><textarea aria-label={`${variant.label} follow-up message`} value={message} onChange={(event) => setMessage(event.target.value)} /></label>
        <aside className="experiment-followup-preview" aria-label={`${variant.label} actual lead preview`}>
          <span>ACTUAL LEAD PREVIEW</span>
          {previewLoading ? <small>Rendering with a reached lead…</small> : preview?.available ? <><strong>{preview.owner_name || "Owner"}<small>{preview.property_address || "Address unavailable"}</small></strong><p>{preview.rendered_message}</p></> : previewError ? <small className="error">{previewError}</small> : <small>No reached lead is available for this variant yet.</small>}
        </aside>
        <label className="experiment-launched-followup-delay"><span>Send after</span><input aria-label={`${variant.label} send after`} type="number" min="1" max="720" value={delay} onChange={(event) => setDelay(Number(event.target.value))} /><span>hours after initial outreach</span></label>
      </> : null}
      <div className="experiment-followup-actions">
        <button type="button" disabled={saving || (enabled && (!message.trim() || delay < 1 || delay > 720))} onClick={() => void save(false)}>{saving ? "Working…" : "Save follow-up"}</button>
        {enabled ? <button type="button" className="send-now" disabled={saving || !message.trim() || previewLoading || !preview?.unreplied_count} onClick={() => void save(true)}>{saving ? "Starting…" : `Send now to all${preview ? ` (${preview.unreplied_count})` : ""}`}</button> : null}
      </div>
    </> : <p>This follow-up has already started and can no longer be edited.</p>}
  </article>;
}

export function ExperimentFollowupEditor({ experiment, token, onSaved, onError, onClose }: {
  experiment: Experiment;
  token: string;
  onSaved: (updated: Experiment) => void;
  onError: (message: string) => void;
  onClose?: () => void;
}) {
  const [toast, setToast] = useState<{ message: string; tone: ToastTone } | null>(null);
  useEffect(() => {
    if (!onClose) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  if (experiment.status !== "running") return null;
  const editor = <section className="experiment-launched-followups" role={onClose ? "dialog" : undefined} aria-modal={onClose ? "true" : undefined} aria-labelledby={onClose ? "experiment-followup-editor-title" : undefined}>
    <header><span>FOLLOW-UP SCHEDULE</span><h3 id={onClose ? "experiment-followup-editor-title" : undefined}>Edit before the first follow-up sends</h3><p>Timing is calculated from each initial outreach. Owners who reply are skipped.</p>{onClose ? <button type="button" aria-label="Close follow-up editor" onClick={onClose}>Close</button> : null}</header>
    <div>{experiment.variants.map((variant) => <VariantFollowupEditor key={variant.campaign_id} experiment={experiment} variant={variant} token={token} onSaved={onSaved} onError={onError} onToast={(message, tone) => setToast({ message, tone })} />)}</div>
  </section>;

  const toastElement = toast ? <Toast message={toast.message} tone={toast.tone} onDone={() => setToast(null)} /> : null;
  if (!onClose || typeof document === "undefined") return <>{editor}{toastElement}</>;
  return createPortal(
    <><div className="experiment-followup-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="experiment-followup-dialog">{editor}</div>
    </div>{toastElement}</>,
    document.body,
  );
}
