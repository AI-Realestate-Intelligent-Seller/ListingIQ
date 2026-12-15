"use client";

import { useEffect, useMemo, useState } from "react";

import { fetchCampaignTimingAnalysis } from "@/features/campaigns/api/campaigns-api";
import type { CampaignTimingAnalysis, CampaignTimingBucket } from "@/features/campaigns/types/campaigns.types";
import { ApiRequestError } from "@/lib/api/http-client";

import { niceAxis, tickStyle } from "../lib/chart-axis";

type Granularity = "weekdays" | "weeks";
type MessageKind = "all" | "initial" | "followup";
const KIND_OPTIONS: ReadonlyArray<readonly [MessageKind, string]> = [
  ["all", "All messages"],
  ["initial", "First outreach"],
  ["followup", "Follow-up"],
];
type Series = { key: string; label: string; color: string; value: (bucket: CampaignTimingBucket) => number };

const INITIAL_COLOR = "#1f5c4d";
const FOLLOWUP_COLOR = "#b8863b";
const POSITIVE_COLOR = "#955f82";

function percent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function bucketName(bucket: CampaignTimingBucket): string {
  return bucket.detail ? `${bucket.label} (${bucket.detail})` : bucket.label;
}

/** "Days 8–14 · 260 sent" for weeks of the month; weekdays need no detail. */
function withDetail(bucket: CampaignTimingBucket, text: string): string {
  return bucket.detail ? `${bucket.detail} · ${text}` : text;
}

function best(buckets: CampaignTimingBucket[], pick: (bucket: CampaignTimingBucket) => number | null, minimumSent = 1) {
  return buckets
    .filter((bucket) => bucket.sent >= minimumSent && pick(bucket) !== null)
    .sort((a, b) => (pick(b) ?? 0) - (pick(a) ?? 0))[0];
}

/** Bars per bucket on one shared axis; stacked or side by side. */
function TimingBarChart({ label, buckets, series, stacked, kind, format, tooltip }: {
  label: string;
  buckets: CampaignTimingBucket[];
  series: Series[];
  stacked: boolean;
  kind: "count" | "rate";
  format: (value: number) => string;
  tooltip: (bucket: CampaignTimingBucket) => string[];
}) {
  const [hovered, setHovered] = useState<number | null>(null);
  const peak = Math.max(0, ...buckets.map((bucket) => stacked
    ? series.reduce((sum, item) => sum + item.value(bucket), 0)
    : Math.max(...series.map((item) => item.value(bucket)))));
  const axis = niceAxis(peak, kind);
  const axisMaximum = axis.max;
  return <figure className="overall-chart" aria-label={label}>
    <figcaption>{series.map((item) => <span key={item.key}><i style={{ background: item.color }} />{item.label}</span>)}</figcaption>
    <div className="overall-chart-body">
      <div className="overall-chart-axis chart-axis" aria-hidden="true">{axis.ticks.map((tick) => <span key={tick.share} style={tickStyle(tick.share)}>{tick.label}</span>)}</div>
      <div className="overall-chart-plot" style={{ gridTemplateColumns: `repeat(${buckets.length}, minmax(0, 1fr))` }} onMouseLeave={() => setHovered(null)}>
        {buckets.map((bucket, index) => {
          const total = series.reduce((sum, item) => sum + item.value(bucket), 0);
          return <div
            key={bucket.key}
            className={`overall-chart-cluster${hovered === index ? " hovered" : ""}`}
            tabIndex={0}
            onMouseEnter={() => setHovered(index)}
            onFocus={() => setHovered(index)}
            onBlur={() => setHovered(null)}
            aria-label={`${bucketName(bucket)}: ${tooltip(bucket).join(", ")}`}
          >
            <div className={`overall-chart-bars${stacked ? " stacked" : ""}`}>
              {stacked
                ? <div className="overall-chart-stack">
                    <span>{total ? format(total) : ""}</span>
                    {[...series].reverse().map((item) => {
                      const value = item.value(bucket);
                      return value ? <i key={item.key} style={{ height: `${(value / axisMaximum) * 100}%`, background: item.color }} /> : null;
                    })}
                  </div>
                : series.map((item, seriesIndex) => {
                    const value = item.value(bucket);
                    return <div className={`overall-chart-bar${seriesIndex > 0 ? " secondary" : ""}`} key={item.key}>
                      <span>{value ? format(value) : ""}</span>
                      <i style={{ height: `${(value / axisMaximum) * 100}%`, background: item.color }} />
                    </div>;
                  })}
            </div>
            <strong>{bucket.label}{bucket.detail ? <small>{bucket.detail}</small> : null}</strong>
            {hovered === index ? <div className={`overall-chart-tooltip${index === 0 ? " start" : index === buckets.length - 1 ? " end" : ""}`} role="tooltip">
              <b>{bucketName(bucket)}</b>
              {tooltip(bucket).map((line) => <span key={line}>{line}</span>)}
            </div> : null}
          </div>;
        })}
      </div>
    </div>
  </figure>;
}

function TimingTable({ buckets, firstColumn }: { buckets: CampaignTimingBucket[]; firstColumn: string }) {
  return <div className="overall-table-wrap"><table className="overall-table">
    <thead><tr><th>{firstColumn}</th><th>Sent</th><th>Initial</th><th>Follow-ups</th><th>Replied</th><th>Positive</th><th>Reply rate</th><th>Positive rate</th><th>Replies received</th></tr></thead>
    <tbody>{buckets.map((bucket) => <tr key={bucket.key}>
      <td>{bucketName(bucket)}</td><td>{bucket.sent.toLocaleString()}</td><td>{bucket.initial.toLocaleString()}</td><td>{bucket.followup.toLocaleString()}</td>
      <td>{bucket.replied.toLocaleString()}</td><td>{bucket.positive.toLocaleString()}</td><td>{percent(bucket.reply_rate)}</td><td>{percent(bucket.positive_rate)}</td><td>{bucket.replies_received.toLocaleString()}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function OverallAnalysisPanel({ token, dateFrom, dateTo, onClose, onUnauthorized }: {
  token: string;
  dateFrom: string;
  dateTo: string;
  onClose: () => void;
  onUnauthorized: () => void;
}) {
  const timezone = useMemo(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", []);
  const [granularity, setGranularity] = useState<Granularity>("weekdays");
  const [kind, setKind] = useState<MessageKind>("all");
  const [showTable, setShowTable] = useState(false);
  const [data, setData] = useState<CampaignTimingAnalysis | null>(null);
  const [errorMessage, setErrorMessage] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const isLoading = data === null && !errorMessage;

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    fetchCampaignTimingAnalysis({ timezone, dateFrom, dateTo }, token, controller.signal)
      .then((result) => { setData(result); setErrorMessage(""); })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiRequestError && error.status === 401) { onUnauthorized(); return; }
        setErrorMessage(error instanceof Error ? error.message : "Could not load the overall analysis.");
      });
    return () => controller.abort();
  }, [dateFrom, dateTo, onUnauthorized, reloadKey, timezone, token]);

  const view = data ? (kind === "all" ? data : data.by_kind[kind]) : null;
  const buckets = view ? (granularity === "weekdays" ? view.weekdays : view.weeks_of_month) : [];
  const kindNoun = kind === "initial" ? "first outreach messages" : kind === "followup" ? "follow-up messages" : "messages";
  const unit = granularity === "weekdays" ? "weekday" : "week of the month";
  const busiest = best(buckets, (bucket) => bucket.sent);
  // Rates from a handful of sends are noise; require a minimum before calling a bucket "best".
  const minimumSent = Math.max(5, Math.round((view?.totals.sent ?? 0) * 0.02));
  const bestReply = best(buckets, (bucket) => bucket.reply_rate, minimumSent);
  const bestPositive = best(buckets, (bucket) => bucket.positive_rate, minimumSent);
  const count = (value: number) => Math.round(value).toLocaleString();
  const rate = (value: number) => `${Math.round(value * 1000) / 10}%`;

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [onClose]);

  return <div className="overall-analysis-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
  <section className="overall-analysis" role="dialog" aria-modal="true" aria-labelledby="overall-analysis-title">
    <header className="overall-analysis-header">
      <div className="overall-analysis-title">
        <div>
          <span>OVERALL ANALYSIS</span>
          <h2 id="overall-analysis-title">When outreach goes out, and how each send day performs</h2>
        </div>
        <button type="button" className="overall-analysis-close" onClick={onClose} aria-label="Close overall analysis" autoFocus>×</button>
      </div>
      <div className="overall-analysis-actions">
        <div className="analysis-chart-toggle" role="group" aria-label="Message type">
          {KIND_OPTIONS.map(([value, label]) => <button type="button" key={value} className={kind === value ? "active" : undefined} aria-pressed={kind === value} onClick={() => setKind(value)}>{label}</button>)}
        </div>
        <div className="analysis-chart-toggle" role="group" aria-label="Group by">
          <button type="button" className={granularity === "weekdays" ? "active" : undefined} aria-pressed={granularity === "weekdays"} onClick={() => setGranularity("weekdays")}>Weekdays</button>
          <button type="button" className={granularity === "weeks" ? "active" : undefined} aria-pressed={granularity === "weeks"} onClick={() => setGranularity("weeks")}>Weeks of month</button>
        </div>
        <button type="button" className="overall-analysis-link" onClick={() => setShowTable((value) => !value)} aria-pressed={showTable}>{showTable ? "Show charts" : "Show table"}</button>
      </div>
    </header>
    <p className="overall-analysis-description">{kind === "all" ? "All delivered campaign messages (first outreach and follow-ups)" : kind === "initial" ? "Delivered first outreach messages only" : "Delivered follow-up messages only"}{dateFrom || dateTo ? ", within the date filter above" : ""}. Days follow your time zone ({data?.timezone ?? timezone}). A reply counts toward the message it answered.</p>

    {errorMessage ? <div className="analysis-error" role="alert"><span>{errorMessage}</span><button type="button" onClick={() => { setErrorMessage(""); setData(null); setReloadKey((key) => key + 1); }}>Retry</button></div> : null}
    {isLoading ? <p className="analysis-empty-note">Calculating outreach timing…</p> : null}

    {data && data.totals.sent === 0 ? <p className="analysis-empty-note">No delivered outreach in this period yet.</p> : null}
    {data && view && data.totals.sent > 0 && view.totals.sent === 0 ? <p className="analysis-empty-note">No {kindNoun} were delivered in this period.</p> : null}

    {view && view.totals.sent > 0 ? <>
      <div className="analysis-metric-strip overall-totals">
        <div><span>{kind === "initial" ? "First outreach sent" : kind === "followup" ? "Follow-ups sent" : "Messages sent"}</span><strong>{view.totals.sent.toLocaleString()}</strong></div>
        {kind === "all" ? <>
          <div><span>First outreach</span><strong>{view.totals.initial.toLocaleString()}</strong></div>
          <div><span>Follow-ups</span><strong>{view.totals.followup.toLocaleString()}</strong></div>
        </> : <>
          <div><span>Not replied</span><strong>{Math.max(view.totals.sent - view.totals.replied, 0).toLocaleString()}</strong></div>
          <div><span>Positive</span><strong>{view.totals.positive.toLocaleString()}</strong></div>
        </>}
        <div><span>Replies</span><strong>{view.totals.replied.toLocaleString()}</strong></div>
        <div><span>Reply rate</span><strong>{percent(view.totals.reply_rate)}</strong></div>
        <div><span>Positive rate</span><strong>{percent(view.totals.positive_rate)}</strong></div>
      </div>

      <ul className="overall-insights">
        {busiest ? <li><span>Busiest {granularity === "weekdays" ? "weekday" : "week"}</span><strong>{busiest.label}</strong><small>{withDetail(busiest, `${busiest.sent.toLocaleString()} ${kindNoun} sent`)}</small></li> : null}
        <li><span>Best reply rate</span>{bestReply ? <><strong>{bestReply.label}</strong><small>{withDetail(bestReply, `${percent(bestReply.reply_rate)} of ${bestReply.sent.toLocaleString()} sends`)}</small></> : <><strong>—</strong><small>Needs at least {minimumSent} sends per {unit}</small></>}</li>
        <li><span>Best positive rate</span>{bestPositive ? <><strong>{bestPositive.label}</strong><small>{withDetail(bestPositive, `${percent(bestPositive.positive_rate)} of ${bestPositive.sent.toLocaleString()} sends`)}</small></> : <><strong>—</strong><small>Needs at least {minimumSent} sends per {unit}</small></>}</li>
      </ul>

      {showTable ? <TimingTable buckets={buckets} firstColumn={granularity === "weekdays" ? "Weekday" : "Week of month"} /> : <div className="overall-chart-grid">
        <section>
          <header><span>OUTREACH PATTERN</span><h3>{kind === "initial" ? "First outreach" : kind === "followup" ? "Follow-ups" : "Messages"} sent by {unit}</h3></header>
          <TimingBarChart
            label={`Outreach pattern by ${unit}`}
            buckets={buckets}
            stacked
            kind="count"
            format={count}
            series={[
              { key: "initial", label: "First outreach", color: INITIAL_COLOR, value: (bucket: CampaignTimingBucket) => bucket.initial },
              { key: "followup", label: "Follow-up", color: FOLLOWUP_COLOR, value: (bucket: CampaignTimingBucket) => bucket.followup },
            ].filter((item) => kind === "all" || item.key === kind)}
            tooltip={(bucket) => kind === "all"
              ? [`${bucket.sent.toLocaleString()} sent`, `${bucket.initial.toLocaleString()} first outreach`, `${bucket.followup.toLocaleString()} follow-ups`]
              : [`${bucket.sent.toLocaleString()} ${kindNoun} sent`]}
          />
        </section>
        <section>
          <header><span>RESPONSE PERFORMANCE</span><h3>Reply rate of {kindNoun} sent each {granularity === "weekdays" ? "weekday" : "week"}</h3></header>
          <TimingBarChart
            label={`Response performance by ${unit}`}
            buckets={buckets}
            stacked={false}
            kind="rate"
            format={rate}
            series={[
              { key: "reply", label: "Reply rate", color: INITIAL_COLOR, value: (bucket) => bucket.reply_rate ?? 0 },
              { key: "positive", label: "Positive rate", color: POSITIVE_COLOR, value: (bucket) => bucket.positive_rate ?? 0 },
            ]}
            tooltip={(bucket) => [
              `${percent(bucket.reply_rate)} reply rate (${bucket.replied.toLocaleString()} of ${bucket.sent.toLocaleString()})`,
              `${percent(bucket.positive_rate)} positive (${bucket.positive.toLocaleString()})`,
              `${bucket.replies_received.toLocaleString()} replies arrived on this ${granularity === "weekdays" ? "day" : "week"}`,
            ]}
          />
        </section>
      </div>}
    </> : null}
  </section>
  </div>;
}
