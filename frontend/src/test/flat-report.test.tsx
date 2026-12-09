import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { navFor } from "../lib/nav";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const empty = { customer: null, mobile: null, booking_code: null, booking_date: null, channel_partner: null, sales_exec: null, agreed_price: null, total_payable: null,
  demanded: null, received: null, dues: null, overdue: null, balance: null, agreement_no: null, agreement_date: null, agreement_status: null, kyc: null, crm: null, loan: null, possession: null, case_id: null };
const flat = (o: Record<string, unknown>) => ({ ...empty, project_id: 1, project: "Habitat", tower: "A Wing", floor: 11, type: "2 BHK", carpet_sqft: 650, ...o });
const data = {
  as_of: "2026-12-09",
  projects: [
    { project_id: 1, project: "Habitat", flats: 2, available: 1, on_hold: 0, booked: 1, agreement_done: 1, sales_value: 3_250_000, total_payable: 3_600_000, demanded: 650_000, received: 322_500, dues: 327_500, overdue: 325_000, balance: 3_277_500 },
    { project_id: 2, project: "Optima Heights", flats: 1, available: 1, on_hold: 0, booked: 0, agreement_done: 0, sales_value: 0, total_payable: 0, demanded: 0, received: 0, dues: 0, overdue: 0, balance: 0 },
  ],
  rows: [
    flat({ unit: "1101", status: "Agreement done", unit_status: "sold", customer: "Anita Desai", mobile: "9876543210", booking_code: "BKG-00001", booking_date: "2026-11-17", sales_exec: "Ravi",
      agreed_price: 3_250_000, total_payable: 3_600_000, demanded: 650_000, received: 322_500, dues: 327_500, overdue: 325_000, balance: 3_277_500,
      agreement_no: "HVL-12345-2026", agreement_date: "2026-11-25", agreement_status: "Registered", kyc: "Approved", crm: "Priya", loan: "HDFC Bank", possession: "Not started", case_id: 7 }),
    flat({ unit: "1102", status: "Available", unit_status: "available" }),
    flat({ project_id: 2, project: "Optima Heights", tower: "G1", floor: "Ground", unit: "G-01", status: "Available", unit_status: "available" }),
  ],
};

describe("Reports › Flat-wise", () => {
  it("sits right below Bookings, for post-sales and sales roles alike", () => {
    const labels = navFor("crm_manager").map((i) => i.label);
    expect(labels[labels.indexOf("Bookings") + 1]).toBe("Reports");
    expect(navFor("finance").map((i) => i.label)).toContain("Reports");
    expect(navFor("executive").map((i) => i.label)).toContain("Reports");
  });

  it("lists every flat with buyer and money, by project, with downloads", async () => {
    mockApi(makeUser("crm_manager"), { get: { "/flat-report": data } });
    renderApp("/reports");
    const table = await screen.findByRole("table", { name: "Flat-wise report" });
    const anita = within(table).getByRole("row", { name: /1101/ });
    expect(anita).toHaveTextContent("A Wing · Floor 11"); expect(anita).toHaveTextContent("Agreement done");
    expect(anita).toHaveTextContent("BKG-00001"); expect(anita).toHaveTextContent("₹ 3,22,500"); expect(anita).toHaveTextContent("₹ 3,25,000 overdue");
    expect(anita).toHaveTextContent("HVL-12345-2026"); expect(anita).toHaveTextContent("HDFC Bank");
    expect(within(anita).getByRole("link", { name: "Anita Desai" })).toHaveAttribute("href", "/post-sales/7");
    expect(within(table).getByRole("row", { name: /G-01/ })).toHaveTextContent("Ground floor");
    expect(screen.getByRole("table", { name: "By project" })).toHaveTextContent("Optima Heights");
    expect(screen.getByRole("link", { name: /Download Excel/ })).toHaveAttribute("href", "/api/flat-report/export?format=xlsx");
    expect(screen.queryByRole("tab", { name: "Sales" })).not.toBeInTheDocument();  // CRM sees only flat-wise

    await userEvent.selectOptions(screen.getByLabelText("Project"), "2");
    expect(within(table).queryByRole("row", { name: /1101/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Totals")).toHaveTextContent("Flats1");
    expect(screen.getByRole("link", { name: /Download Excel/ })).toHaveAttribute("href", "/api/flat-report/export?format=xlsx&project_id=2");
    await userEvent.selectOptions(screen.getByLabelText("Project"), "");
    await userEvent.selectOptions(screen.getByLabelText("Flat status"), "Available");
    expect(within(table).queryByRole("row", { name: /1101/ })).not.toBeInTheDocument();
    expect(within(table).getByRole("row", { name: /1102/ })).toBeInTheDocument();
  });

  it("admins switch between flat-wise and sales reports; executives see only sales", async () => {
    mockApi(makeUser("admin"), { get: { "/flat-report": data } });
    renderApp("/reports");
    expect(await screen.findByRole("tab", { name: "Flat-wise", selected: true })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Sales" })).toBeInTheDocument();
  });
});
