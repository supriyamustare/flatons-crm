import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { navFor } from "../lib/nav";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const counts = { total: 40, available: 30, on_hold: 0, booked: 2, sold: 8, withdrawn: 0 };
const inventory = {
  project: { id: 1, name: "Habitat", is_active: true, project_type: "developer", status: "under_construction", developer: { id: 1, name: "Avnee" },
    location: "Pune", description: null, commission_pct: null, created_at: "2026-10-23T00:00:00Z" },
  counts, buildings: [], listings: [],
};
const booking = (id: number, unit_no: string, name: string, agreement_date: string | null) => ({
  id, booking_code: `BKG-0000${id}`, status: "booked", lead: { id, lead_code: `LEAD-${id}`, name: `Lead ${id}`, mobile: "9876543210", email: null, city: null },
  project: { id: 1, name: "Habitat" }, unit: { id, unit_no, unit_type: "2bhk", building: "F Building", floor_number: 11, carpet_sqft: null, builtup_sqft: null, address_note: null },
  booking_date: "2026-11-17", agreement_date, agreed_price: 5_000_000, booking_amount: 500_000, balance: 4_500_000, payment_mode: "upi", payment_reference: "UTR1",
  channel_partner: null, commission_pct: null, commission_expected: null, commission_received: 0, notes: null,
  sales_exec: { id: 3, full_name: "Meera Shah", role: "executive" }, recorded_by: null,
  customer: { customer_name: name, applicant_name: null, customer_mobile: "9123456780", customer_email: null, customer_address: null, payment_preference: null, bank_name: null, banker_name: null, banker_phone: null },
  created_at: "2026-11-17T00:00:00Z", cancelled_at: null, cancellation_reason: null, history: [],
});
const page = { items: [booking(1, "1114", "Anita Desai", "2026-11-25"), booking(2, "1102", "Rohan Mehta", null)], total: 2, page: 1, page_size: 100,
  totals: { count: 2, agreed_value: 10_000_000, booking_amount: 1_000_000, commission_expected: 0, commission_received: 0 }, missing_details: [] };

describe("project page: booked flats", () => {
  it("shows how many flats are booked and who booked each one", async () => {
    const { get } = mockApi(makeUser("crm_manager"), { get: { "/projects/1/inventory": inventory, "/bookings": page } });
    renderApp("/projects/1");
    const section = await screen.findByRole("region", { name: /Booked flats/ });
    expect(await within(section).findByRole("heading", { name: /Booked flats\s*2\s*of 40 flats/ })).toBeInTheDocument();
    const anita = within(section).getByRole("row", { name: /Unit 1114/ });
    expect(anita).toHaveTextContent("Anita Desai"); expect(anita).toHaveTextContent("17 Nov 2026"); expect(anita).toHaveTextContent("25 Nov 2026"); expect(anita).toHaveTextContent("Meera Shah");
    expect(within(anita).getByRole("link", { name: "Anita Desai" })).toHaveAttribute("href", "/bookings/1");
    expect(within(section).getByRole("row", { name: /Unit 1102/ })).toHaveTextContent("Pending");
    expect(get).toHaveBeenCalledWith("/bookings", expect.objectContaining({ params: expect.objectContaining({ project_id: 1, status: "booked" }) }));
  });

  it("says when nothing is booked, and that an executive sees only their own", async () => {
    mockApi(makeUser("executive"), { get: { "/projects/1/inventory": inventory, "/bookings": { ...page, items: [], total: 0 } } });
    renderApp("/projects/1");
    expect(await screen.findByText("No flats booked yet by you.")).toBeInTheDocument();
  });
});

describe("menu order", () => {
  it("puts Projects, Leads and Centralize right under Dashboard, then Post-sales and Bookings", () => {
    expect(navFor("admin").map((i) => i.label).slice(0, 6)).toEqual(["Dashboard", "Projects", "Leads", "Centralize", "Post-sales", "Bookings"]);
  });
});
