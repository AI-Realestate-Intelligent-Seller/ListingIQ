import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LeadPool } from "./lead-pool";
import { exportLeadPool, fetchLeadPool, messageLead } from "../api/leads-api";
import type { Lead } from "../types/leads.types";
import {
  getByCity,
  getByCounty,
  getByZip,
  getCities,
  getFilterData,
  getZipCodes,
  resolveLocation,
} from "@/lib/location/getstates";


vi.mock("next/dynamic", () => ({ default: () => () => null }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));
vi.mock("@/features/auth/lib/auth-storage", () => ({
  readAuthSession: () => ({ access_token: "test-token" }),
}));
vi.mock("@/features/auth/lib/session-guard", () => ({ endSession: vi.fn() }));
vi.mock("@/features/dashboard/components/notification-bell", () => ({ NotificationBell: () => null }));
vi.mock("@/features/campaigns/api/campaigns-api", () => ({ createCampaignDraft: vi.fn() }));
vi.mock("../api/leads-api", () => ({
  deleteLeads: vi.fn(),
  exportLeadPool: vi.fn(),
  fetchLeadPool: vi.fn(),
  importLeads: vi.fn(),
  messageLead: vi.fn(),
  previewImport: vi.fn(),
  repreviewImport: vi.fn(),
}));
vi.mock("@/lib/location/getstates", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/location/getstates")>();
  return {
    ...original,
    getFilterData: vi.fn(),
    getZipCodes: vi.fn(),
    getAllZipCodes: vi.fn(() => Promise.resolve([])),
    getCities: vi.fn(),
    getByCity: vi.fn(() => Promise.resolve({ states: [], zipcodes: [] })),
    getByCounty: vi.fn(() => Promise.resolve({ states: [], zipcodes: [] })),
    getByZip: vi.fn(() => Promise.resolve({ states: [], cities: [], zipcodes: [] })),
    resolveLocation: vi.fn(),
    getBoundary: vi.fn(() => Promise.resolve(null)),
  };
});

const emptyPool = {
  leads: [],
  map: { mappable_count: 0, pending_count: 0, failed_count: 0 },
  facets: { total: 0, signals: {}, stages: {} },
  unreachable: { total: 0, stages: {} },
  locations: { states: [], cities: [], zips: [] },
  signal_catalog: [],
  stage_catalog: [],
};

function leadRow(id: number): Lead {
  return {
    id,
    owner_name: `Owner ${id}`,
    phone: `+1312555${String(id).padStart(4, "0")}`,
    phone_numbers: [],
    property_address: `${id} Main St, Chicago, IL 60601`,
    area: "Chicago",
    latitude: null,
    longitude: null,
    geocoding_status: "pending",
    geocoding_provider: null,
    source: "csv_import",
    property_type: null,
    estimated_value: null,
    listing_price: null,
    signals: [],
    score: 70,
    outreach_reason: null,
    stage: "ready",
    last_activity_at: null,
    conversation_id: null,
    created_at: null,
  };
}

const californiaCities = [
  ...Array.from({ length: 55 }, (_, index) => `A City ${String(index + 1).padStart(2, "0")}`),
  "Bakersfield",
];
const californiaZips = [
  ...Array.from({ length: 55 }, (_, index) => String(90001 + index)),
  "95555",
];

beforeEach(() => {
  vi.mocked(fetchLeadPool).mockResolvedValue(emptyPool);
  vi.mocked(exportLeadPool).mockResolvedValue({
    blob: new Blob(["export"]),
    filename: "no-mobile-line-leads.csv",
  });
  vi.mocked(getFilterData).mockResolvedValue({
    states: ["Arizona,AZ", "California,CA", "Illinois,IL", "Pennsylvania,PA"],
    cities: ["Alpine", "Chicago", "Erie", "Pittsburgh"],
  });
  vi.mocked(getZipCodes).mockImplementation(async (state) =>
    state === "Arizona"
      ? [{ zip: "85920", city: "Alpine", state: "Arizona", state_code: "AZ", latitude: "33.85995", longitude: "-109.1753" }]
      : state === "California"
      ? californiaZips.map((zip, index) => ({
          zip,
          city: californiaCities[index] ?? "Bakersfield",
          state: "California",
          state_code: "CA",
          latitude: String(32.6 + index * 0.1),
          longitude: String(-124.2 + index * 0.1),
        }))
      : state === "Pennsylvania"
      ? [
          { zip: "15201", city: "Pittsburgh", state: "Pennsylvania", state_code: "PA", latitude: "40.47", longitude: "-79.96" },
          { zip: "16501", city: "Erie", state: "Pennsylvania", state_code: "PA", latitude: "42.12", longitude: "-80.08" },
          { zip: "19103", city: "Philadelphia", state: "Pennsylvania", state_code: "PA", latitude: "39.95", longitude: "-75.17" },
        ]
      : [{ zip: "60601", city: "Chicago", state: "Illinois", state_code: "IL", latitude: "41.88", longitude: "-87.62" }],
  );
  vi.mocked(getCities).mockImplementation(async ({ state }) =>
    state === "Arizona"
      ? ["Alpine"]
      : state === "California"
      ? californiaCities
      : state === "Pennsylvania"
        ? ["Erie", "Pittsburgh"]
        : ["Chicago"],
  );
  vi.mocked(resolveLocation).mockResolvedValue({
    found: true,
    data: [{
      city: "Alpine",
      state: "Arizona",
      state_code: "AZ",
      zip: "85920",
      county: "Apache",
      latitude: 33.85995,
      longitude: -109.1753,
    }],
  });
  vi.mocked(getByZip).mockImplementation(async (zip) =>
    zip === "85920"
      ? {
          states: ["Arizona,AZ"],
          cities: ["Alpine"],
          zipcodes: [{
            zip: "85920",
            city: "Alpine",
            state: "Arizona",
            state_code: "AZ",
            latitude: "33.85995",
            longitude: "-109.1753",
          }],
        }
      : { states: [], cities: [], zipcodes: [] },
  );
  vi.mocked(getByCity).mockImplementation(async (city) =>
    city === "Des Plaines"
      ? {
          states: ["Illinois,IL"],
          zipcodes: [
            { zip: "60016", city: "Des Plaines", state: "Illinois", state_code: "IL", latitude: "42.05232", longitude: "-87.8899" },
            { zip: "60018", city: "Des Plaines", state: "Illinois", state_code: "IL", latitude: "41.99629", longitude: "-87.89846" },
          ],
        }
      : city === "Greenleaf"
        ? {
            states: ["Idaho,ID", "Kansas,KS", "Wisconsin,WI"],
            zipcodes: [
              { zip: "83626", city: "Greenleaf", state: "Idaho", state_code: "ID", latitude: "43.66876", longitude: "-116.82815" },
              { zip: "66943", city: "Greenleaf", state: "Kansas", state_code: "KS", latitude: "39.67209", longitude: "-96.97313" },
              { zip: "54126", city: "Greenleaf", state: "Wisconsin", state_code: "WI", latitude: "44.28925", longitude: "-88.03218" },
            ],
          }
      : { states: [], zipcodes: [] },
  );
  vi.mocked(getByCounty).mockResolvedValue({ states: [], zipcodes: [] });
});

afterEach(() => cleanup());

describe("LeadPool dependent location filters", () => {
  it("shows 20 loaded leads per page while bulk selection uses the full loaded list", async () => {
    const leads = Array.from({ length: 25 }, (_, index) => leadRow(index + 1));
    vi.mocked(fetchLeadPool).mockResolvedValue({
      ...emptyPool,
      leads,
      facets: { total: leads.length, signals: {}, stages: { ready: leads.length } },
    });

    render(<LeadPool />);

    expect(await screen.findByRole("button", { name: "Owner 1" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Owner 20" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Owner 21" })).toBeNull();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select all loaded leads" }));
    expect(screen.getByText("25 leads selected")).toBeTruthy();

    const requestsBeforePaging = vi.mocked(fetchLeadPool).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("button", { name: "Owner 21" })).toBeTruthy();
    expect(vi.mocked(fetchLeadPool).mock.calls.length).toBe(requestsBeforePaging);

    fireEvent.change(screen.getByRole("spinbutton", { name: "Number of leads to select" }), {
      target: { value: "3" },
    });
    fireEvent.click(screen.getByRole("button", { name: "from First leads" }));
    fireEvent.click(screen.getByRole("option", { name: "Last leads" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply selection" }));

    expect(screen.getByText("3 leads selected")).toBeTruthy();
    expect((screen.getByRole("checkbox", { name: "Select Owner 23" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("checkbox", { name: "Select Owner 25" }) as HTMLInputElement).checked).toBe(true);

    fireEvent.change(screen.getByRole("spinbutton", { name: "Number of leads to select" }), {
      target: { value: "4" },
    });
    fireEvent.click(screen.getByRole("button", { name: "from Last leads" }));
    fireEvent.click(screen.getByRole("option", { name: "Random leads" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply selection" }));
    expect(screen.getByText("4 leads selected")).toBeTruthy();
  });

  it("shows the database query loader until the lead pool response arrives", async () => {
    let finishLoad: ((value: typeof emptyPool) => void) | undefined;
    vi.mocked(fetchLeadPool).mockImplementationOnce(
      () => new Promise((resolve) => {
        finishLoad = resolve;
      }),
    );

    render(<LeadPool />);

    expect(
      await screen.findByRole("status", { name: "Loading lead pool" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("progressbar", { name: "Lead pool database query" }),
    ).toBeTruthy();

    await waitFor(() => expect(fetchLeadPool).toHaveBeenCalled());
    finishLoad?.(emptyPool);

    await waitFor(() => {
      expect(screen.queryByRole("status", { name: "Loading lead pool" })).toBeNull();
    });
  });

  it("opens the map when a mapped lead is clicked in the table", async () => {
    vi.mocked(fetchLeadPool).mockResolvedValueOnce({
      ...emptyPool,
      leads: [{
        id: 71,
        owner_name: "Mapped Owner",
        phone: "+13125550171",
        phone_numbers: [{ phone: "+13125550171", dnc: false }],
        property_address: "123 Main St, Chicago, IL 60601",
        area: "Chicago",
        latitude: 41.88,
        longitude: -87.63,
        geocoding_status: "success",
        geocoding_provider: "nominatim",
        source: "provider_distribution",
        property_type: "Single family",
        estimated_value: 350000,
        listing_price: null,
        signals: [],
        score: 70,
        outreach_reason: null,
        stage: "ready",
        last_activity_at: null,
        conversation_id: null,
        created_at: null,
      }],
      map: { mappable_count: 1, pending_count: 0, failed_count: 0 },
      facets: { total: 1, signals: {}, stages: { ready: 1 } },
    });

    render(<LeadPool />);
    // The owner name now opens the message composer; the address locates the lead.
    fireEvent.click(await screen.findByRole("button", { name: /123 Main St, Chicago, IL 60601/ }));
    expect(screen.getByRole("button", { name: "Hide map" })).toBeTruthy();
  });

  it("opens the individual message composer from an owner name", async () => {
    vi.mocked(fetchLeadPool).mockResolvedValueOnce({
      ...emptyPool,
      leads: [{
        id: 72,
        owner_name: "Two Number Owner",
        phone: "+13125550172",
        phone_numbers: [
          { phone: "+13125550172", dnc: false },
          { phone: "+13125550199", dnc: false },
          { phone: "+13125550100", dnc: true },
        ],
        property_address: "99 Oak St, Chicago, IL 60601",
        area: "Chicago",
        latitude: 41.88,
        longitude: -87.63,
        geocoding_status: "success",
        geocoding_provider: "nominatim",
        source: "csv_import",
        property_type: null,
        estimated_value: null,
        listing_price: null,
        signals: [],
        score: 50,
        outreach_reason: null,
        stage: "ready",
        last_activity_at: null,
        conversation_id: null,
        created_at: null,
      }],
      map: { mappable_count: 1, pending_count: 0, failed_count: 0 },
      facets: { total: 1, signals: {}, stages: { ready: 1 } },
    });
    vi.mocked(messageLead).mockResolvedValue({
      campaign_id: 5,
      campaign_name: "Individually contacted",
      text: "Hi there",
      started: [
        { lead_id: 72, phone: "+13125550199", owner_name: "Two Number Owner", conversation_id: 11 },
        { lead_id: 72, phone: "+13125550172", owner_name: "Two Number Owner", conversation_id: 12 },
      ],
      skipped: [],
    });

    render(<LeadPool />);
    fireEvent.click(await screen.findByRole("button", { name: "Two Number Owner" }));
    const dialog = await screen.findByRole("dialog", { name: /Message Two Number Owner/ });
    // Both contactable numbers are pre-selected; the DNC one cannot be chosen.
    const boxes = dialog.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    expect([...boxes].map((box) => [box.checked, box.disabled])).toEqual([
      [true, false], [true, false], [false, true],
    ]);

    fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
      target: { value: "Hi there" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send to 2 numbers" }));

    await waitFor(() => expect(messageLead).toHaveBeenCalledWith(
      72, "Hi there", ["+13125550172", "+13125550199"], expect.any(String),
    ));
    expect(await screen.findByRole("status")).toBeTruthy();
  });

  it("shows only the selected state's cities and ZIP codes after the state changes", async () => {
    render(<LeadPool />);

    const stateInput = await screen.findByRole("combobox", { name: "Filter by state" });
    fireEvent.focus(stateInput);
    fireEvent.change(stateInput, { target: { value: "Penn" } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Pennsylvania,PA" }));

    await waitFor(() => {
      expect(getCities).toHaveBeenCalledWith({ state: "Pennsylvania", zipcode: undefined });
      expect(getZipCodes).toHaveBeenCalledWith("Pennsylvania");
    });

    const cityInput = screen.getByRole("combobox", { name: "Filter by city" });
    fireEvent.focus(cityInput);
    expect(await screen.findByRole("option", { name: "Pittsburgh" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "Erie" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "Chicago" })).toBeNull();

    fireEvent.blur(cityInput);
    const zipInput = screen.getByRole("combobox", { name: "Filter by ZIP code" });
    fireEvent.focus(zipInput);
    expect(await screen.findByRole("option", { name: "15201" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "16501" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "60601" })).toBeNull();
  });

  it("shows California cities and ZIP codes beyond the first 50 results", async () => {
    render(<LeadPool />);

    const stateInput = await screen.findByRole("combobox", { name: "Filter by state" });
    fireEvent.focus(stateInput);
    fireEvent.change(stateInput, { target: { value: "California" } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: "California,CA" }));

    await waitFor(() => {
      expect(getCities).toHaveBeenCalledWith({ state: "California", zipcode: undefined });
      expect(getZipCodes).toHaveBeenCalledWith("California");
    });

    const cityInput = screen.getByRole("combobox", { name: "Filter by city" });
    fireEvent.focus(cityInput);
    expect(await screen.findByRole("option", { name: "Bakersfield" })).toBeTruthy();

    fireEvent.blur(cityInput);
    const zipInput = screen.getByRole("combobox", { name: "Filter by ZIP code" });
    fireEvent.focus(zipInput);
    expect(await screen.findByRole("option", { name: "95555" })).toBeTruthy();
  });

  it("adds multiple ZIP codes and sends all of them to the lead filter", async () => {
    render(<LeadPool />);

    const stateInput = await screen.findByRole("combobox", { name: "Filter by state" });
    fireEvent.focus(stateInput);
    fireEvent.change(stateInput, { target: { value: "Penn" } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Pennsylvania,PA" }));

    await waitFor(() => expect(getZipCodes).toHaveBeenCalledWith("Pennsylvania"));

    const zipInput = screen.getByRole("combobox", { name: "Filter by ZIP code" });
    fireEvent.focus(zipInput);
    fireEvent.mouseDown(await screen.findByRole("option", { name: "15201" }));
    expect(await screen.findByRole("button", { name: "Remove 15201" })).toBeTruthy();

    fireEvent.focus(zipInput);
    fireEvent.mouseDown(await screen.findByRole("option", { name: "16501" }));
    expect(await screen.findByRole("button", { name: "Remove 16501" })).toBeTruthy();

    fireEvent.focus(zipInput);
    expect(screen.queryByRole("option", { name: "15201" })).toBeNull();
    expect(screen.queryByRole("option", { name: "16501" })).toBeNull();
    expect(await screen.findByRole("option", { name: "19103" })).toBeTruthy();

    await waitFor(() => {
      const queries = vi.mocked(fetchLeadPool).mock.calls.map(([query]) => query);
      expect(queries.some((query) =>
        query.zips?.length === 2 &&
        query.zips.includes("15201") &&
        query.zips.includes("16501")
      )).toBe(true);
    });
  });

  it("resolves Alpine within Arizona to ZIP 85920 and its map-area record", async () => {
    render(<LeadPool />);

    const stateInput = await screen.findByRole("combobox", { name: "Filter by state" });
    fireEvent.focus(stateInput);
    fireEvent.change(stateInput, { target: { value: "Arizona" } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Arizona,AZ" }));

    await waitFor(() => expect(getCities).toHaveBeenCalledWith({
      state: "Arizona",
      zipcode: undefined,
    }));

    const cityInput = screen.getByRole("combobox", { name: "Filter by city" });
    fireEvent.focus(cityInput);
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Alpine" }));

    await waitFor(() => {
      expect(resolveLocation).toHaveBeenCalledWith("Alpine", "Arizona");
      expect(getByZip).toHaveBeenCalledWith("85920");
      const queries = vi.mocked(fetchLeadPool).mock.calls.map(([query]) => query);
      expect(queries.some((query) =>
        query.states?.includes("AZ") &&
        query.zips?.includes("85920") &&
        (!query.cities || query.cities.length === 0)
      )).toBe(true);
    });
  });

  it("keeps Des Plaines selected and filters by its canonical Illinois city key", async () => {
    vi.mocked(getFilterData).mockResolvedValue({
      states: ["Illinois,IL"],
      cities: ["Des Plaines"],
    });
    vi.mocked(getCities).mockResolvedValue(["Des Plaines"]);
    vi.mocked(getZipCodes).mockResolvedValue([
      { zip: "60016", city: "Des Plaines", state: "Illinois", state_code: "IL", latitude: "42.05232", longitude: "-87.8899" },
      { zip: "60018", city: "Des Plaines", state: "Illinois", state_code: "IL", latitude: "41.99629", longitude: "-87.89846" },
    ]);

    render(<LeadPool />);

    const stateInput = await screen.findByRole("combobox", { name: "Filter by state" });
    fireEvent.focus(stateInput);
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Illinois,IL" }));

    const cityInput = screen.getByRole("combobox", { name: "Filter by city" });
    await waitFor(() => expect(getCities).toHaveBeenCalledWith({
      state: "Illinois",
      zipcode: undefined,
    }));
    fireEvent.focus(cityInput);
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Des Plaines" }));

    await waitFor(() => {
      expect((cityInput as HTMLInputElement).value).toBe("Des Plaines");
      const queries = vi.mocked(fetchLeadPool).mock.calls.map(([query]) => query);
      expect(queries.some((query) =>
        query.states?.includes("IL") &&
        query.cities?.includes("des plaines|IL") &&
        (!query.zips || query.zips.length === 0)
      )).toBe(true);
    });
    expect(resolveLocation).not.toHaveBeenCalledWith("Des Plaines", "Illinois");
  });

  it("keeps Greenleaf selected and filters all matching states by city instead of ZIP only", async () => {
    vi.mocked(getFilterData).mockResolvedValue({
      states: ["Idaho,ID", "Kansas,KS", "Wisconsin,WI"],
      cities: ["Greenleaf"],
    });

    render(<LeadPool />);

    const cityInput = await screen.findByRole("combobox", { name: "Filter by city" });
    await waitFor(() => expect(getFilterData).toHaveBeenCalled());
    fireEvent.focus(cityInput);
    fireEvent.mouseDown(await screen.findByRole("option", { name: "Greenleaf" }));

    await waitFor(() => {
      expect((cityInput as HTMLInputElement).value).toBe("Greenleaf");
      const queries = vi.mocked(fetchLeadPool).mock.calls.map(([query]) => query);
      expect(queries.some((query) =>
        query.cities?.includes("greenleaf|ID") &&
        query.cities.includes("greenleaf|KS") &&
        query.cities.includes("greenleaf|WI") &&
        (!query.zips || query.zips.length === 0)
      )).toBe(true);
    });
    expect(resolveLocation).not.toHaveBeenCalledWith("Greenleaf", undefined);
  });
  it("switches to the Unreachable filters and drops the campaign action", async () => {
    vi.mocked(fetchLeadPool).mockResolvedValue({
      ...emptyPool,
      leads: [leadRow(1)],
      facets: { total: 1, signals: {}, stages: { ready: 1 } },
      unreachable: { total: 5, stages: { not_mobile: 3, no_address: 2 } },
      stage_catalog: [
        { key: "ready", label: "Ready for Outreach" },
        { key: "not_mobile", label: "No mobile line" },
        { key: "no_address", label: "Missing address" },
      ],
    });

    render(<LeadPool />);

    // Every count is shown up front, including the two nobody can work.
    const landline = await screen.findByRole("tab", { name: /No mobile line 3/ });
    expect(screen.getByRole("tab", { name: /Pool 1/ })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Missing address 2/ })).toBeTruthy();

    // A selection in the pool offers a campaign; the same selection must not
    // be offered one in a list every campaign would refuse.
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Owner 1" }));
    expect(screen.getByRole("button", { name: /Create campaign/ })).toBeTruthy();

    fireEvent.click(landline);

    await waitFor(() => {
      const queries = vi.mocked(fetchLeadPool).mock.calls.map(([query]) => query);
      expect(queries.some((query) => query.stage === "not_mobile")).toBe(true);
    });
    expect(landline.getAttribute("aria-selected")).toBe("true");
    // The pool selection does not carry into the other list.
    expect(screen.queryByText("1 lead selected")).toBeNull();
    expect(screen.queryByRole("button", { name: /Create campaign/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Filter by stage" })).toBeNull();

    const createObjectUrl = vi.fn(() => "blob:lead-export");
    const revokeObjectUrl = vi.fn();
    const clickDownload = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectUrl });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeObjectUrl });

    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(exportLeadPool).toHaveBeenCalledWith(
      expect.objectContaining({ stage: "not_mobile" }), "csv", "test-token",
    ));
    expect(clickDownload).toHaveBeenCalled();
    expect(revokeObjectUrl).toHaveBeenCalledWith("blob:lead-export");

    fireEvent.click(screen.getByRole("tab", { name: /Missing address 2/ }));
    await waitFor(() => expect(screen.getByText("Export No Address leads")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Export XLSX" }));
    await waitFor(() => expect(exportLeadPool).toHaveBeenCalledWith(
      expect.objectContaining({ stage: "no_address" }), "xlsx", "test-token",
    ));
    clickDownload.mockRestore();
  });
});
