import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mobileNavFor } from "../lib/nav";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const slab = (amount: number, demanded: number, paid: number, due_date: string | null = null) => ({ amount, demanded, paid, due: demanded - paid, due_date });
const data = {
  as_of: "2026-12-03", slabs: ["Booking", "Plinth", "1st Slab", "Possession"],
  rows: [
    { case_id: 1, case_code: "PSC-00001", customer: "Anita Desai", project: "Habitat", unit: "1114", booking_date: "2026-11-17", agreement_no: "HVL-12345-2026", agreement_date: "2026-11-25", agreement_status: "registered",
      total_payable: 3_600_000, has_ledger: true, demanded: 650_000, paid: 322_500, dues: 327_500, overdue: 325_000, interest: 1_215,
      stages: { Booking: slab(325_000, 325_000, 322_500, "2026-11-17"), Plinth: slab(325_000, 325_000, 0, "2026-11-20"), "1st Slab": slab(325_000, 0, 0) } },
    { case_id: 2, case_code: "PSC-00002", customer: "Rohan Mehta", project: "Optima Heights", unit: "G1-101", booking_date: "2026-11-30", agreement_no: null, agreement_date: null, agreement_status: "not started",
      total_payable: 4_000_000, has_ledger: true, demanded: 600_000, paid: 600_000, dues: 0, overdue: 0, interest: 0, stages: { Booking: slab(600_000, 600_000, 600_000), Possession: slab(400_000, 0, 0) } },
  ],
  totals: { demanded: 1_250_000, paid: 922_500, dues: 327_500, overdue: 325_000, interest: 1_215 },
};

describe("Collections", () => {
  it("lists every customer with dates and slab-wise demanded and paid", async () => {
    mockApi(makeUser("finance"), { get: { "/collections": data } });
    renderApp("/collections");
    const table = await screen.findByRole("table", { name: "Collections by customer and slab" });
    expect(within(table).getAllByRole("columnheader", { name: /^(Booking|Plinth|1st Slab|Possession)$/ }).map((h) => h.textContent)).toEqual(["Booking", "Plinth", "1st Slab", "Possession"]);
    const anita = within(table).getByRole("row", { name: /Anita Desai/ });
    expect(anita).toHaveTextContent("Habitat · 1114"); expect(anita).toHaveTextContent("17 Nov 2026"); expect(anita).toHaveTextContent("25 Nov 2026");
    expect(anita).toHaveTextContent("₹ 3,25,000₹ 3,22,500");  // Booking: demanded, paid
    const heads = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads.slice(2, 5)).toEqual(["Booking date", "Agreement no.", "Agreement date"]);
    expect(anita).toHaveTextContent("17 Nov 2026HVL-12345-202625 Nov 2026");
    expect(within(anita).getByRole("link", { name: "Anita Desai" })).toHaveAttribute("href", "/post-sales/1?tab=ledger");
    expect(within(table).getByRole("row", { name: /Rohan Mehta/ })).toHaveTextContent("not started");
    expect(screen.getByLabelText("Totals")).toHaveTextContent("Customers2");
    expect(within(table).getByRole("columnheader", { name: "Interest" })).toBeInTheDocument();  // the last column
    expect(within(anita).getAllByRole("cell").at(-1)).toHaveTextContent("₹ 1,215");
    expect(screen.getByLabelText("Totals")).toHaveTextContent("Interest₹ 1,215");
    await userEvent.type(screen.getByLabelText("Search"), "hvl-12345");
    expect(within(table).queryByRole("row", { name: /Rohan Mehta/ })).not.toBeInTheDocument();
  });

  it("filters by project and search", async () => {
    mockApi(makeUser("crm_manager"), { get: { "/collections": data } });
    renderApp("/collections");
    await screen.findByRole("table", { name: "Collections by customer and slab" });
    await userEvent.selectOptions(screen.getByLabelText("Project"), "Optima Heights");
    expect(screen.queryByRole("row", { name: /Anita Desai/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Plinth" })).not.toBeInTheDocument();  // only that project's slabs
    await userEvent.selectOptions(screen.getByLabelText("Project"), "");
    await userEvent.type(screen.getByLabelText("Search"), "1114");
    expect(screen.getAllByRole("row", { name: /PSC-/ })).toHaveLength(1);
  });

  it("finds customers by agreement year", async () => {
    const older = { ...data.rows[0], case_id: 3, case_code: "PSC-00003", customer: "Kavita Rao", unit: "905", agreement_date: "2025-03-10" };
    mockApi(makeUser("finance"), { get: { "/collections": { ...data, rows: [...data.rows, older] } } });
    renderApp("/collections");
    await screen.findByRole("table", { name: "Collections by customer and slab" });
    const sel = screen.getByLabelText("Agreement year");
    expect(within(sel).getAllByRole("option").map((o) => o.textContent)).toEqual(["All years", "2026", "2025", "No agreement yet"]);
    await userEvent.selectOptions(sel, "2025");
    expect(screen.getAllByRole("row", { name: /PSC-/ }).map((r) => within(r).getByRole("link").textContent)).toEqual(["Kavita Rao"]);
    expect(screen.getByRole("link", { name: /Export CSV/ })).toHaveAttribute("href", "/api/collections/export?year=2025");
    await userEvent.selectOptions(sel, "none");
    expect(screen.getAllByRole("row", { name: /PSC-/ }).map((r) => within(r).getByRole("link").textContent)).toEqual(["Rohan Mehta"]);
  });

  it("is in the menu for post-sales, finance and management, not sales", () => {
    const has = (r: Parameters<typeof mobileNavFor>[0]) => [...mobileNavFor(r).bar, ...mobileNavFor(r).more].some((i) => i.label === "Centralize");
    expect(has("finance")).toBe(true); expect(has("postsales_exec")).toBe(true); expect(has("management")).toBe(true);
    expect(has("executive")).toBe(false); expect(has("site")).toBe(false);
  });
});
