import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChargesTable } from "../components/ledger/ChargesTable";
import type { Charge } from "../hooks/useLedger";

const charges: Charge[] = [
  { id: 1, head: "base_price", label: "Base price (agreed)", amount: 3_225_000, paid: 319_309, balance: 2_905_691 },
  { id: 2, head: "parking", label: "Parking", amount: 300_000, paid: 0, balance: 300_000 },
  { id: 3, head: "gst", label: "GST", amount: 35_250, paid: 3_191, balance: 32_059 },
  { id: 4, head: "stamp_duty", label: "Stamp duty", amount: 246_800, paid: 246_800, balance: 0 },
  { id: 5, head: "registration", label: "Registration fees", amount: 30_000, paid: 0, balance: 30_000 },
];

describe("charges with paid and balance", () => {
  it("shows what's been paid off each charge, with group and grand totals", () => {
    render(<ChargesTable charges={charges} gstPct={1} />);
    const t = screen.getByRole("table", { name: "Charges" });
    expect(within(t).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Charge", "Amount", "Paid", "Balance"]);
    const row = (name: string) => within(t).getByRole("row", { name: new RegExp(`^${name}`) });
    expect(row("Base price")).toHaveTextContent("₹ 32,25,000₹ 3,19,309₹ 29,05,691");
    expect(row("Stamp duty")).toHaveTextContent("₹ 2,46,800₹ 2,46,800₹ 0");
    expect(row("Total agreement value")).toHaveTextContent("₹ 35,25,000₹ 3,19,309₹ 32,05,691");
    expect(row("Total payable")).toHaveTextContent("₹ 38,37,050₹ 5,69,300₹ 32,67,750");
  });
});
