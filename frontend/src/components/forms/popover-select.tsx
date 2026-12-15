"use client";

import { useEffect, useId, useRef, useState } from "react";

type PopoverSelectProps<T extends string> = {
  label: string;
  value: T;
  options: ReadonlyArray<readonly [T, string]>;
  onChange: (value: T) => void;
  className?: string;
};

/**
 * A select whose option list always opens directly under its button, unlike the
 * native select, which phones show as a sheet or dialog elsewhere on screen.
 */
export function PopoverSelect<T extends string>({ label, value, options, onChange, className }: PopoverSelectProps<T>) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const labelId = useId();
  const valueId = useId();
  const current = options.find(([option]) => option === value)?.[1] ?? "";

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    rootRef.current?.querySelector<HTMLButtonElement>('[role="option"][aria-selected="true"]')?.focus();
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [open]);

  function close() {
    setOpen(false);
    triggerRef.current?.focus();
  }

  function onMenuKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const items = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="option"]')];
    const index = items.indexOf(document.activeElement as HTMLButtonElement);
    items[(index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
  }

  return <div className={`popover-select${className ? ` ${className}` : ""}`} ref={rootRef} onKeyDown={(event) => { if (event.key === "Escape" && open) { event.stopPropagation(); close(); } }}>
    <span id={labelId}>{label}</span>
    <button ref={triggerRef} type="button" className="popover-select-trigger" aria-labelledby={`${labelId} ${valueId}`} aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen((state) => !state)}>
      <span id={valueId}>{current}</span><i aria-hidden="true" />
    </button>
    {open ? <div className="popover-select-menu" role="listbox" aria-labelledby={labelId} onKeyDown={onMenuKeyDown}>
      {options.map(([option, text]) => <button type="button" role="option" aria-selected={option === value} className={option === value ? "selected" : undefined} key={option} onClick={() => { onChange(option); close(); }}>
        <span>{text}</span>{option === value ? <b aria-hidden="true">✓</b> : null}
      </button>)}
    </div> : null}
  </div>;
}
