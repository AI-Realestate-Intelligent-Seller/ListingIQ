import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DateField } from "./date-field";
import { PopoverSelect } from "./popover-select";

const day = (iso: string) => {
  const [year, month, date] = iso.split("-").map(Number);
  return new RegExp(new Date(year, month - 1, date).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" }));
};

describe("DateField", () => {
  afterEach(cleanup);

  it("opens a calendar under the field on the selected month and picks a day", () => {
    const onChange = vi.fn();
    render(<DateField label="From" value="2026-03-10" onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: /^From: Mar 10, 2026/ }));
    const calendar = screen.getByRole("dialog");
    expect(within(calendar).getByText(/March 2026/)).toBeTruthy();
    expect(within(calendar).getByRole("button", { name: day("2026-03-10") }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(calendar).getByRole("button", { name: "Next month" }));
    fireEvent.click(within(calendar).getByRole("button", { name: day("2026-04-02") }));
    expect(onChange).toHaveBeenCalledWith("2026-04-02");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("disables days outside min and max, clears, and closes on Escape or outside tap", () => {
    const onChange = vi.fn();
    render(<div><DateField label="To" value="2026-03-20" min="2026-03-05" max="2026-03-25" onChange={onChange} /><p>outside</p></div>);
    fireEvent.click(screen.getByRole("button", { name: /^To:/ }));
    expect((screen.getByRole("button", { name: day("2026-03-04") }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: day("2026-03-26") }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^To:/ }));
    fireEvent.pointerDown(screen.getByText("outside"));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^To:/ }));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(onChange).toHaveBeenCalledWith("");
  });

  it("moves focus between days with the arrow keys", () => {
    render(<DateField label="From" value="2026-03-10" onChange={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /^From:/ }));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: day("2026-03-10") }));
    fireEvent.keyDown(document.activeElement as Element, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: day("2026-03-17") }));
  });
});

describe("PopoverSelect", () => {
  afterEach(cleanup);

  it("lists options under its button and reports the choice", () => {
    const onChange = vi.fn();
    render(<PopoverSelect label="Status" value="all" options={[["all", "All statuses"], ["failed", "Failed"]] as const} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Status All statuses" }));
    expect(screen.getByRole("option", { name: "All statuses" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByRole("option", { name: "Failed" }));
    expect(onChange).toHaveBeenCalledWith("failed");
    expect(screen.queryByRole("listbox")).toBeNull();
  });
});
