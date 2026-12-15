"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";

type DateFieldProps = {
  label: string;
  /** A local calendar date as YYYY-MM-DD, or "" for no date. */
  value: string;
  onChange: (value: string) => void;
  min?: string;
  max?: string;
  placeholder?: string;
  className?: string;
};

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
/** Space kept between the calendar and the screen edge. */
const EDGE_GAP = 8;

function parseDate(value: string | undefined): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? "");
  return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
}

function isoDate(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function addDays(date: Date, days: number): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days);
}

/** The 42 days (six weeks, Sunday first) that show the month containing `month`. */
function monthGrid(month: Date): Date[] {
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const start = addDays(first, -first.getDay());
  return Array.from({ length: 42 }, (_, index) => addDays(start, index));
}

/**
 * A date input whose calendar always opens directly under the field, unlike the
 * native picker, which phones show as a sheet or dialog elsewhere on screen.
 */
export function DateField({ label, value, onChange, min, max, placeholder = "Any date", className }: DateFieldProps) {
  const [open, setOpen] = useState(false);
  const [viewMonth, setViewMonth] = useState(() => parseDate(value) ?? new Date());
  const [focusedDate, setFocusedDate] = useState(() => parseDate(value) ?? new Date());
  const [shift, setShift] = useState(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const labelId = useId();
  const titleId = useId();
  const selected = parseDate(value);
  const minDate = parseDate(min);
  const maxDate = parseDate(max);
  const display = selected ? selected.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : placeholder;

  function isDisabled(date: Date) {
    return Boolean((minDate && date < minDate) || (maxDate && date > maxDate));
  }

  function openCalendar() {
    const start = selected ?? new Date();
    setViewMonth(start);
    setFocusedDate(start);
    setShift(0);
    setOpen(true);
  }

  function close(returnFocus = false) {
    setOpen(false);
    if (returnFocus) triggerRef.current?.focus();
  }

  function choose(date: Date) {
    if (isDisabled(date)) return;
    onChange(isoDate(date));
    close(true);
  }

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [open]);

  useLayoutEffect(() => {
    const popover = popoverRef.current;
    const anchor = rootRef.current;
    if (!open || !popover || !anchor) return;
    // The calendar is wider than a half-width phone field: keep it on screen.
    // It is measured from the field, so an earlier shift never feeds back in.
    const width = popover.offsetWidth;
    if (!width) return;
    const viewport = document.documentElement.clientWidth || window.innerWidth;
    const left = anchor.getBoundingClientRect().left;
    let next = 0;
    if (left + width > viewport - EDGE_GAP) next = viewport - EDGE_GAP - (left + width);
    if (left + next < EDGE_GAP) next = EDGE_GAP - left;
    // Measuring the rendered calendar is layout synchronization, not derived state.
    setShift(next);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    gridRef.current?.querySelector<HTMLButtonElement>(`[data-date="${isoDate(focusedDate)}"]`)?.focus();
  }, [focusedDate, open]);

  function moveFocus(days: number) {
    const next = addDays(focusedDate, days);
    setFocusedDate(next);
    if (next.getMonth() !== viewMonth.getMonth() || next.getFullYear() !== viewMonth.getFullYear()) setViewMonth(next);
  }

  function onGridKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const moves: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (event.key in moves) {
      event.preventDefault();
      moveFocus(moves[event.key]);
    }
  }

  function changeMonth(offset: number) {
    const next = new Date(viewMonth.getFullYear(), viewMonth.getMonth() + offset, 1);
    setViewMonth(next);
    setFocusedDate(next);
  }

  const today = isoDate(new Date());
  return <div className={`date-field${className ? ` ${className}` : ""}`} ref={rootRef} onKeyDown={(event) => { if (event.key === "Escape" && open) { event.stopPropagation(); close(true); } }}>
    <span id={labelId}>{label}</span>
    <button ref={triggerRef} type="button" className={`date-field-trigger${selected ? "" : " empty"}`} aria-label={`${label}: ${selected ? display : "no date"}`} aria-haspopup="dialog" aria-expanded={open} onClick={() => (open ? close() : openCalendar())}>
      <span>{display}</span><i aria-hidden="true" />
    </button>
    {open ? <div ref={popoverRef} className="date-field-popover" role="dialog" aria-labelledby={`${labelId} ${titleId}`} style={shift ? { transform: `translateX(${shift}px)` } : undefined}>
      <header>
        <button type="button" aria-label="Previous month" onClick={() => changeMonth(-1)}>‹</button>
        <strong id={titleId}>{viewMonth.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</strong>
        <button type="button" aria-label="Next month" onClick={() => changeMonth(1)}>›</button>
      </header>
      <div className="date-field-weekdays" aria-hidden="true">{WEEKDAYS.map((day) => <span key={day}>{day}</span>)}</div>
      <div className="date-field-days" ref={gridRef} onKeyDown={onGridKeyDown}>
        {monthGrid(viewMonth).map((date) => {
          const key = isoDate(date);
          const classes = ["date-field-day"];
          if (date.getMonth() !== viewMonth.getMonth()) classes.push("outside");
          if (key === today) classes.push("today");
          if (key === value) classes.push("selected");
          return <button key={key} type="button" data-date={key} className={classes.join(" ")} disabled={isDisabled(date)} tabIndex={key === isoDate(focusedDate) ? 0 : -1} aria-pressed={key === value} aria-label={date.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" })} onClick={() => choose(date)}>{date.getDate()}</button>;
        })}
      </div>
      <footer>
        <button type="button" onClick={() => { onChange(""); close(true); }} disabled={!value}>Clear</button>
        <button type="button" onClick={() => choose(new Date())} disabled={isDisabled(new Date())}>Today</button>
      </footer>
    </div> : null}
  </div>;
}
