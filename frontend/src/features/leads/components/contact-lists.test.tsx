import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { fetchContactList, openContactChat, updateContact } from "../api/leads-api";
import { contactsCsv } from "../lib/contact-list";
import type { ContactListLead, ImportPreview } from "../types/leads.types";
import { ContactListView } from "./contact-list-view";
import { ImportDialog } from "./import-dialog";

vi.mock("../api/leads-api", () => ({ fetchContactList: vi.fn(), openContactChat: vi.fn(), updateContact: vi.fn() }));

function lead(id: number, values: Partial<ContactListLead>): ContactListLead {
  return {
    id, owner_name: null, phone: null, email: null, client_type: null, property_address: null,
    viewed_listing: null, area: null, briefing: null, inquiry_source: null, dnc: false,
    conversation_id: null, last_activity_at: null, created_at: null, refreshed_at: null, ...values,
  };
}

const PREVIEW: ImportPreview = {
  token: "t", columns: ["Phone", "Client Type"], mapping: { phone: "Phone" }, signal_columns: {},
  worksheets: [], selected_sheet: null, contact_list: true, total_rows: 2, importable: 2,
  duplicate_count: 0, warnings: [], sample: [],
};

function renderDialog(preview: ImportPreview) {
  const onRemap = vi.fn();
  const onConfirm = vi.fn(() => Promise.resolve());
  render(
    <ImportDialog
      file={new File(["x"], "leads.csv")} preview={preview} isImporting={false} isRemapping={false}
      mappingError="" listNames={["SpaceMatch"]} onRemap={onRemap} onClose={vi.fn()} onConfirm={onConfirm}
    />,
  );
  return { onRemap, onConfirm };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchContactList).mockResolvedValue({
    name: "SpaceMatch",
    leads: [
      lead(1, { owner_name: "Jake White", phone: "+13125550142", client_type: "Buyer", viewed_listing: "1750 N Clybourn Ave" }),
      lead(2, { owner_name: "Emma Mail", email: "emma@example.com", client_type: "Renter", inquiry_source: "Zillow" }),
    ],
  });
});
afterEach(cleanup);

it("shows how to reach each lead and filters by type", async () => {
  render(
    <ContactListView name="SpaceMatch" accessToken="t" refreshKey={1} onViewLead={vi.fn()} onRemove={vi.fn()} onCreateCampaign={vi.fn()} isDrafting={false} onError={vi.fn()} />,
  );
  expect((await screen.findByRole("link", { name: "+13125550142" })).getAttribute("href")).toBe("tel:+13125550142");
  expect(screen.getByRole("link", { name: "emma@example.com" }).getAttribute("href")).toBe("mailto:emma@example.com");
  expect(screen.getByRole("cell", { name: "Zillow" })).toBeTruthy();
  expect(screen.getByText("Viewed: 1750 N Clybourn Ave")).toBeTruthy();

  fireEvent.click(within(screen.getByRole("group", { name: "Filter by lead type" })).getByRole("button", { name: /Buyer/ }));
  expect(screen.queryByText("Emma Mail")).toBeNull();
  expect(screen.getByText("Jake White")).toBeTruthy();
});

it("needs a list name before importing to a separate list", async () => {
  const { onConfirm } = renderDialog(PREVIEW);
  const submit = screen.getByRole("button", { name: "Import 2 leads" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/List name/), { target: { value: " Open house " } });
  fireEvent.click(submit);
  await waitFor(() => expect(onConfirm).toHaveBeenCalledWith(expect.objectContaining({ listName: "Open house" })));
});

it("reads the file again when the destination changes", () => {
  const { onRemap } = renderDialog({ ...PREVIEW, contact_list: false });
  expect(screen.queryByLabelText(/List name/)).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: /A separate list/ }));
  expect(onRemap).toHaveBeenCalledWith({}, "", true);
});

function renderList() {
  const handlers = {
    onRemove: vi.fn(), onOpenConversation: vi.fn(), onCreateCampaign: vi.fn(), onError: vi.fn(),
  };
  render(
    <ContactListView name="SpaceMatch" accessToken="t" refreshKey={1} onViewLead={vi.fn()} isDrafting={false} {...handlers} />,
  );
  return handlers;
}

it("selects only the leads that are shown", async () => {
  const { onRemove, onCreateCampaign } = renderList();
  fireEvent.click(await screen.findByRole("checkbox", { name: "Select all shown leads" }));
  expect(screen.getByText("2 leads selected")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Contact info All" }));
  fireEvent.click(screen.getByRole("option", { name: "Email only" }));
  expect(screen.queryByText("Jake White")).toBeNull();
  expect(screen.getByText("1 lead selected")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Create campaign/ }));
  expect(onCreateCampaign).toHaveBeenCalledWith([2]);
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  expect(onRemove).toHaveBeenCalledWith([expect.objectContaining({ id: 2 })]);
});

it("asks for one lead type, and optionally a source, when the selection is mixed", async () => {
  vi.mocked(fetchContactList).mockResolvedValue({
    name: "SpaceMatch",
    leads: [
      lead(1, { client_type: "Buyer", inquiry_source: "Zillow" }),
      lead(2, { client_type: "Buyer", inquiry_source: "LoopNet" }),
      lead(3, { client_type: "Seller", inquiry_source: "Zillow" }),
    ],
  });
  const { onCreateCampaign } = renderList();
  fireEvent.click(await screen.findByRole("checkbox", { name: "Select all shown leads" }));
  fireEvent.click(screen.getByRole("button", { name: /Create campaign/ }));
  expect(onCreateCampaign).not.toHaveBeenCalled();

  const dialog = within(screen.getByRole("dialog", { name: "Who is this campaign for?" }));
  expect((dialog.getByRole("button", { name: "Create campaign" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(dialog.getByRole("button", { name: /Buyer/ }));
  expect(dialog.getByRole("button", { name: "Create campaign for 2 leads" })).toBeTruthy();
  fireEvent.click(dialog.getByRole("button", { name: /LoopNet/ }));
  expect(dialog.getByText("The other 2 selected leads stay on this list.")).toBeTruthy();
  // Changing the type starts the source choice again.
  fireEvent.click(dialog.getByRole("button", { name: /Seller/ }));
  expect(dialog.queryByRole("group", { name: "Source" })).toBeNull();
  fireEvent.click(dialog.getByRole("button", { name: "Create campaign for 1 lead" }));
  expect(onCreateCampaign).toHaveBeenCalledWith([3]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("opens the lead's Follow-ups thread from the name", async () => {
  vi.mocked(openContactChat).mockResolvedValue({ conversation_id: 9 });
  const { onOpenConversation } = renderList();
  fireEvent.click(await screen.findByRole("button", { name: "Jake White" }));
  await waitFor(() => expect(onOpenConversation).toHaveBeenCalledWith(9));
  expect(openContactChat).toHaveBeenCalledWith(1, "t");
});

it("says why a chat cannot be opened", async () => {
  vi.mocked(openContactChat).mockRejectedValue(new Error("This lead has no phone number."));
  const { onOpenConversation, onError } = renderList();
  fireEvent.click(await screen.findByRole("button", { name: "Emma Mail" }));
  await waitFor(() => expect(onError).toHaveBeenCalled());
  expect(onOpenConversation).not.toHaveBeenCalled();
});

it("opens the editor from the row and saves only what changed", async () => {
  vi.mocked(updateContact).mockResolvedValue(lead(1, {}));
  renderList();
  fireEvent.click(await screen.findByText("Viewed: 1750 N Clybourn Ave"));
  const editor = screen.getByRole("dialog", { name: "Edit Jake White" });
  fireEvent.change(within(editor).getByLabelText("Email"), { target: { value: "jake@example.com" } });
  fireEvent.click(within(editor).getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(updateContact).toHaveBeenCalledWith(1, { email: "jake@example.com" }, "t"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(fetchContactList).toHaveBeenCalledTimes(2);
});

it("exports cells that a spreadsheet will not run as formulas", () => {
  const csv = contactsCsv([lead(1, { owner_name: "=1+1", phone: "+13125550142", briefing: 'Said "yes"' })]);
  expect(csv).toContain(`"'=1+1","+13125550142"`);
  expect(csv).toContain('"Said ""yes"""');
});
