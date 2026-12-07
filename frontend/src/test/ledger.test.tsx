import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail } from "../hooks/usePostSales";
import type { Ledger } from "../hooks/useLedger";
import type { Adjustments, AdjustmentItem } from "../pages/postsales/AdjustmentsPanel";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const kase = {
  id: 4, case_code: "PSC-00004", status: "accepted", onboarding_status: "documents_pending", customer: "Anita Desai", project: "Habitat", unit_no: "1114",
  booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-11-17", agreed_price: 3_225_000, owner: null, sales_exec: null, created_at: "2026-11-17T05:00:00Z",
  kyc_done: 0, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: "2026-11-17T05:00:00Z", handover: [], profile: null, co_applicants: [],
  requirements: [], documents: [], profile_problems: [], can_edit: false, can_view_kyc: false, history: [],
} as unknown as CaseDetail;
const labels = { base_price: "Base price (agreed)", gst: "GST", stamp_duty: "Stamp duty", parking: "Parking", discount: "Discount" };
const ledger: Ledger = {
  exists: true, status: "draft", version: 1, gst_pct: 1, loan_sanctioned: 2_500_000, lender: "HDFC Bank", loan_reference: null, note: null,
  submitted_by: null, submitted_at: null, approved_by: null, approved_at: null, can_edit: true, can_approve: false, head_labels: labels, problems: [],
  charges: [{ head: "base_price", label: "Base price (agreed)", amount: 3_225_000 }, { head: "gst", label: "GST", amount: 32_250 }, { head: "stamp_duty", label: "Stamp duty", amount: 225_800 }],
  schedule: [{ seq: 1, name: "Booking", amount: 322_500, gst: 3_225, trigger_type: "on_booking", due_date: "2026-11-17", milestone: null, is_due: true },
    { seq: 2, name: "Plinth", amount: 2_902_500, gst: 29_025, trigger_type: "on_milestone", due_date: null, milestone: "Plinth", is_due: false }],
  totals: { agreement_value: 3_225_000, gst: 32_250, statutory: 225_800, other: 0, total_payable: 3_483_050, schedule_amount: 3_225_000, schedule_gst: 32_250 },
  balances: { received: 322_500, received_own: 322_500, loan_disbursed: 0, total_outstanding: 3_160_550, currently_demanded: 3_225, overdue: 0,
    own_contribution_required: 660_550, loan_not_disbursed: 2_500_000, under_dispute: 0, other_charges: 225_800, unapplied: 0, pending_confirmation: 0 },
};

async function openLedger() {
  await userEvent.click(await screen.findByRole("tab", { name: "Ledger" }));
  return screen.findByRole("tabpanel", { name: "Ledger" });
}

const approved: Ledger = { ...ledger, status: "approved", can_edit: false };
const adj: Adjustments = {
  ledger_status: "approved", gst_pct: 1, items: [], pending: 0, can_propose: true,
  stages: [{ seq: 1, name: "Booking", amount: 322_500, gst: 3_225 }, { seq: 2, name: "Plinth", amount: 2_902_500, gst: 29_025 }],
  charges: [{ head: "stamp_duty", label: "Stamp duty", amount: 225_800 }],
  head_labels: { base_price: "Base price", parking: "Parking", stamp_duty: "Stamp duty", legal: "Legal charges" },
  debit_stage_heads: ["base_price", "parking"], charge_heads: ["stamp_duty", "legal"],
};
const cn: AdjustmentItem = { id: 3, number: "CN-00003", kind: "credit_note", kind_label: "Credit note", target: "stage", what: "Plinth", stage_seq: 2, head: null,
  amount: 100_000, gst: 1_000, waive_pct: null, reason: "Festive offer", status: "pending", made_by: "Fiona Finance", made_at: "2026-12-07T06:00:00Z",
  checked_by: null, checked_at: null, check_note: null, ledger_version: null, can_decide: false, can_cancel: true };

describe("credit notes, debit notes and waivers", () => {
  it("finance proposes a credit note on a stage", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": approved, "/post-sales/cases/4/adjustments": adj },
      post: { "/post-sales/cases/4/adjustments": { ...adj, items: [cn], pending: 1 } },
    });
    renderApp("/post-sales/4");
    const tab = await openLedger();
    await userEvent.click(await within(tab).findByRole("button", { name: "New adjustment" }));
    const d = await screen.findByRole("dialog", { name: "New adjustment" });
    expect(within(d).getByLabelText("Stage")).toHaveValue("2");
    await userEvent.type(within(d).getByLabelText("Amount, excluding GST (₹)"), "100000");
    expect(within(d).getByText(/GST of about ₹ 1,000 at 1% moves with it; Plinth becomes ₹ 28,02,500 \+ GST/)).toBeInTheDocument();
    expect(within(d).getByRole("button", { name: "Send for approval" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText(/Reason/), "Festive offer");
    await userEvent.click(within(d).getByRole("button", { name: "Send for approval" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/adjustments", { kind: "credit_note", target: "stage", stage_seq: 2, amount: 100_000, reason: "Festive offer" }));
    const list = await within(tab).findByRole("list", { name: "Adjustments" });
    expect(within(list).getByText("Waiting for approval")).toBeInTheDocument();
    expect(within(list).getByText("−₹ 1,01,000 (incl. GST ₹ 1,000)")).toBeInTheDocument();
  });

  it("a waiver on interest asks for the share, and a debit note on a charge for the charge", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": approved, "/post-sales/cases/4/adjustments": adj },
      post: { "/post-sales/cases/4/adjustments": { ...adj, items: [{ ...cn, id: 4, number: "WV-00004", kind: "waiver", kind_label: "Waiver", target: "interest", what: "50% of the interest on Plinth", waive_pct: 50, amount: 0, gst: 0 }] } },
    });
    renderApp("/post-sales/4");
    const tab = await openLedger();
    await userEvent.click(await within(tab).findByRole("button", { name: "New adjustment" }));
    let d = await screen.findByRole("dialog", { name: "New adjustment" });
    await userEvent.selectOptions(within(d).getByLabelText("Type"), "debit_note");
    await userEvent.selectOptions(within(d).getByLabelText("On"), "charge");
    expect(within(d).getAllByRole("option").map((o) => o.textContent)).toEqual(expect.arrayContaining(["Stamp duty", "Legal charges"]));
    await userEvent.selectOptions(within(d).getByLabelText("Type"), "waiver");
    await userEvent.selectOptions(within(d).getByLabelText("On"), "interest");
    await userEvent.selectOptions(within(d).getByLabelText("Stage"), "2");
    await userEvent.clear(within(d).getByLabelText("Share of the interest waived (%)"));
    await userEvent.type(within(d).getByLabelText("Share of the interest waived (%)"), "50");
    await userEvent.type(within(d).getByLabelText(/Reason/), "Delay due to bank");
    await userEvent.click(within(d).getByRole("button", { name: "Send for approval" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/adjustments", { kind: "waiver", target: "interest", stage_seq: 2, waive_pct: 50, reason: "Delay due to bank" }));
    d = await within(tab).findByRole("list", { name: "Adjustments" });
    expect(within(d).getByText("50% of interest")).toBeInTheDocument();
  });

  it("the approver approves or rejects with a reason", async () => {
    const { post } = mockApi(makeUser("finance_approver"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": approved, "/post-sales/cases/4/adjustments": { ...adj, can_propose: false, pending: 1, items: [{ ...cn, can_decide: true, can_cancel: false }] } },
      post: { "/post-sales/cases/4/adjustments/3/approve": { ...adj, items: [{ ...cn, status: "approved", checked_by: "Asha Approver", checked_at: "2026-12-07T07:00:00Z", ledger_version: 2 }] },
        "/post-sales/cases/4/adjustments/3/reject": { ...adj, items: [{ ...cn, status: "rejected" }] } },
    });
    renderApp("/post-sales/4");
    const tab = await openLedger();
    expect(await within(tab).findByText("1 waiting")).toBeInTheDocument();
    expect(within(tab).queryByRole("button", { name: "New adjustment" })).not.toBeInTheDocument();
    await userEvent.click(within(tab).getByRole("button", { name: "Reject…" }));
    const d = await screen.findByRole("dialog", { name: "Reject CN-00003" });
    expect(within(d).getByRole("button", { name: "Reject" })).toBeDisabled();
    await userEvent.click(within(d).getByRole("button", { name: "Cancel" }));
    await userEvent.click(within(tab).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/adjustments/3/approve", {}));
    expect(await within(tab).findByText(/Approved by Asha Approver.*ledger version 2/)).toBeInTheDocument();
  });
});

describe("ledger tab", () => {
  it("shows the seven balances, charges by group and the schedule", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": ledger } });
    renderApp("/post-sales/4");
    const panel = await openLedger();
    const balances = within(panel).getByRole("region", { name: "Balances" });
    for (const [label, value] of [["Total outstanding", "₹ 31,60,550"], ["Currently demanded", "₹ 3,225"], ["Own contribution still required", "₹ 6,60,550"],
      ["Loan not yet disbursed", "₹ 25,00,000"], ["Other charges (outside the plan)", "₹ 2,25,800"]]) {
      expect(within(balances).getByText(label).nextSibling).toHaveTextContent(value);
    }
    const charges = within(panel).getByRole("table", { name: "Charges" });
    expect(within(charges).getByRole("rowgroup", { name: "Agreement value" })).toHaveTextContent("Base price (agreed)₹ 32,25,000");
    expect(charges).toHaveTextContent("Total payable₹ 34,83,050");
    const schedule = within(panel).getByRole("table", { name: "Payment schedule" });
    expect(within(schedule).getByRole("row", { name: /Booking/ })).toHaveTextContent("Due");
    expect(within(schedule).getByRole("row", { name: /Plinth/ })).toHaveTextContent("Milestone: Plinth");
  });

  it("problems are listed and block submitting", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": { ...ledger, problems: ["The payment schedule is empty"] } } });
    renderApp("/post-sales/4");
    const panel = await openLedger();
    expect(within(panel).getByText("The payment schedule is empty")).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Submit for approval" })).toBeDisabled();
  });

  it("finance generates a ledger when there is none", async () => {
    const { post } = mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": { exists: false, can_edit: true, head_labels: labels } },
      post: { "/post-sales/cases/4/ledger/generate": ledger } });
    renderApp("/post-sales/4");
    const panel = await openLedger();
    await userEvent.click(within(panel).getByRole("button", { name: "Generate ledger" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/ledger/generate", undefined));
    expect(await screen.findByText("Ledger generated from the cost sheet")).toBeInTheDocument();
  });

  it("an approver approves; the submitter can't", async () => {
    const pending = { ...ledger, status: "pending_approval" as const, can_edit: false, submitted_by: { id: 5, full_name: "Fatima Khan", role: "finance" as const } };
    const { post } = mockApi(makeUser("finance_approver"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": { ...pending, can_approve: true } },
      post: { "/post-sales/cases/4/ledger/approve": { ...pending, status: "approved" } } });
    renderApp("/post-sales/4");
    const panel = await openLedger();
    expect(panel).toHaveTextContent("Submitted by Fatima Khan");
    await userEvent.click(within(panel).getByRole("button", { name: "Approve ledger" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/ledger/approve", undefined));
    expect(await screen.findByText("Ledger approved")).toBeInTheDocument();
  });

  it("legal staff don't get the Ledger tab", async () => {
    mockApi(makeUser("legal"), { get: { "/post-sales/cases/4": kase } });
    renderApp("/post-sales/4");
    await screen.findByRole("tab", { name: "KYC" });
    expect(screen.queryByRole("tab", { name: "Ledger" })).not.toBeInTheDocument();
  });
});

describe("ledger: paid and balance", () => {
  it("the payment schedule shows paid and balance for each stage", async () => {
    const paid = { ...ledger, schedule: [{ ...ledger.schedule[0], paid: 322_500, balance: 3_225 }, { ...ledger.schedule[1], paid: 0, balance: 2_931_525 }] };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": paid } });
    renderApp("/post-sales/4");
    const panel = await openLedger();
    const sched = within(panel).getByRole("table", { name: "Payment schedule" });
    expect(within(sched).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Stage", "Due", "Amount", "GST", "Total", "Paid", "Balance"]);
    expect(within(sched).getByRole("row", { name: /^Booking/ })).toHaveTextContent("₹ 3,22,500₹ 3,225");
    expect(within(panel).getByRole("table", { name: "Charges" })).toBeInTheDocument();
  });
});

describe("ledger: agreement cost", () => {
  it("shows payments deducted from the agreement cost", async () => {
    const withAgreement = { ...ledger, balances: { ...ledger.balances!, agreement_value: 3_225_000, agreement_paid: 372_500, agreement_balance: 2_852_500 } };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/ledger": withAgreement } });
    renderApp("/post-sales/4");
    const panel = await openLedger();
    const a = within(panel).getByLabelText("Agreement cost");
    expect(a).toHaveTextContent("Agreement cost₹ 32,25,000"); expect(a).toHaveTextContent("Paid₹ 3,72,500"); expect(a).toHaveTextContent("Balance₹ 28,52,500");
  });
});
