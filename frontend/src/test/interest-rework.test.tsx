import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Demand, Demands } from "../hooks/useDemands";
import type { CaseDetail } from "../hooks/usePostSales";
import type { Receipts } from "../hooks/useReceipts";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const kase = {
  id: 4, case_code: "PSC-00004", status: "accepted", onboarding_status: "documents_pending", customer: "Anita Desai", project: "Habitat", unit_no: "1114",
  booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-11-17", agreed_price: 3_225_000, owner: null, sales_exec: null, created_at: "2026-11-17T05:00:00Z",
  kyc_done: 0, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: "2026-11-17T05:00:00Z", handover: [], profile: null, co_applicants: [],
  requirements: [], documents: [], profile_problems: [], can_edit: false, can_view_kyc: false, history: [],
} as unknown as CaseDetail;
const receipts: Receipts = {
  ledger_exists: true, can_record: true, receipts: [],
  stages: [{ seq: 1, name: "Booking", due: "2026-11-17", total: 325_725, paid: 325_725, outstanding: 0, is_due: true }],
  other_charges: [],
  balances: { received: 325_725, received_own: 325_725, loan_disbursed: 0, total_outstanding: 3_000_000, currently_demanded: 0, overdue: 0, own_contribution_required: 0,
    loan_not_disbursed: 0, under_dispute: 0, other_charges: 0, unapplied: 0, pending_confirmation: 0 },
  interest: { accrued: 1461, received: 0, received_gross: 0, total: 1461, gst_on_interest: 262.98, payable: 1723.98 },
};

describe("Interest receipts", () => {
  it("shows interest due and records an interest payment without matching it to stages", async () => {
    const { post } = mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": receipts }, post: { "/post-sales/cases/4/receipts": receipts } });
    renderApp("/post-sales/4");
    await userEvent.click(await screen.findByRole("tab", { name: "Receipts" }));
    const panel = await screen.findByRole("tabpanel", { name: "Receipts" });
    expect(panel).toHaveTextContent("Interest due (incl. GST)₹ 1,724");
    await userEvent.click(within(panel).getByRole("button", { name: "Record receipt" }));
    const d = await screen.findByRole("dialog", { name: "Record receipt" });
    await userEvent.type(within(d).getByLabelText("Amount (₹)"), "1724");
    await userEvent.selectOptions(within(d).getByLabelText("Mode"), "upi");
    await userEvent.type(within(d).getByLabelText("UTR / transaction reference"), "upi-int");
    await userEvent.selectOptions(within(d).getByLabelText("Paid from"), "interest");
    expect(d).toHaveTextContent("isn’t matched to the flat’s stages");
    expect(d).toHaveTextContent("Interest due now: ₹ 1,724");
    expect(within(d).queryByRole("group", { name: "Matching" })).not.toBeInTheDocument();
    await userEvent.click(within(d).getByRole("button", { name: "Record receipt" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/receipts", expect.objectContaining({ amount: 1724, source: "interest" })));
    expect((post.mock.calls[0][1] as Record<string, unknown>).matches).toBeUndefined();
  });
});

const base: Demand = {
  id: 7, demand_no: "DMD-00007", version: 1, stage_seq: 3, stage_name: "Plinth", stage_amount: 325_725, previous_dues: 0, total_due: 325_725,
  demanded_on: "2026-11-17", due_date: "2026-12-02", status: "issued", payment: "part paid", outstanding_now: 225_725, note: null, cancel_reason: null, issue_method: "email",
  prepared_by: null, submitted_by: null, approved_by: null, issued_by: null, issued_at: null, supersedes: null,
  can_submit: false, can_approve: false, can_issue: false, can_cancel: true, interest_due: 0,
};

describe("Demands: interest, revisions and cancellation", () => {
  it("shows a revision prepared after a part payment, with its interest", async () => {
    const rev = { ...base, id: 8, demand_no: "DMD-00008 v2", version: 2, status: "pending_approval" as const, total_due: 225_725, interest_due: 1_724,
      revised_for: "part_payment" as const, supersedes: "DMD-00007", note: "Revised after part payment RCT-00012", can_cancel: false, can_approve: true };
    const list: Demands = { demands: [rev, base], can_create: [], ledger_approved: true, readiness: { ready: true, missing: [] } };
    mockApi(makeUser("finance_approver"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": list } });
    renderApp("/post-sales/4?tab=demands");
    const item = (await screen.findAllByRole("listitem")).find((li) => li.textContent?.includes("DMD-00008 v2"))!;
    expect(item).toHaveTextContent("Interest on delayed payment ₹ 1,724");
    expect(item).toHaveTextContent("total with interest ₹ 2,27,449");
    expect(item).toHaveTextContent("Revised after a part payment (RCT-00012): when it’s sent, DMD-00007 is cancelled and the customer is told.");
  });

  it("cancelling an issued demand says the customer will be emailed", async () => {
    mockApi(makeUser("finance_approver"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { demands: [base], can_create: [], ledger_approved: true, readiness: { ready: true, missing: [] } } } });
    renderApp("/post-sales/4?tab=demands");
    await userEvent.click(await screen.findByRole("button", { name: "Cancel…" }));
    const d = await screen.findByRole("dialog", { name: "Cancel DMD-00007" });
    expect(d).toHaveTextContent("emailed automatically that DMD-00007 is cancelled, with your reason and that a revised demand will follow");
    await userEvent.click(within(d).getByLabelText("Draft a corrected new version"));
    expect(d).not.toHaveTextContent("a revised demand will follow");
  });
});

describe("Interest till today", () => {
  it("an issued demand past its due date shows today's interest, not the figure from the day it was sent", async () => {
    const issued = { ...base, payment: "overdue", interest_due: 0, interest_today: 900 };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { demands: [issued], can_create: [], ledger_approved: true, readiness: { ready: true, missing: [] } } } });
    renderApp("/post-sales/4?tab=demands");
    const item = (await screen.findAllByRole("listitem")).find((li) => li.textContent?.includes("DMD-00007"))!;
    expect(item).toHaveTextContent("Interest on delayed payment till today ₹ 900");
  });

  it("an issued demand with no interest says why", async () => {
    const issued = { ...base, payment: "unpaid", interest_due: 0, interest_today: 0, interest_note: "Not past its due date yet (due 01 Jan 2027)" };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { demands: [issued], can_create: [], ledger_approved: true, readiness: { ready: true, missing: [] } } } });
    renderApp("/post-sales/4?tab=demands");
    const item = (await screen.findAllByRole("listitem")).find((li) => li.textContent?.includes("DMD-00007"))!;
    expect(item).toHaveTextContent("No interest on this demand today: Not past its due date yet (due 01 Jan 2027)");
  });
});

describe("interest starts at the agreement", () => {
  it("says so on the letter and shows when a stage's interest started", async () => {
    const letter = { demand_no: "DMD-00070", case_code: "PSC-00070", booking_code: "BKG-00070", customer: "Ankur Raj", co_applicants: null, address: "Pune",
      project: "Habitat", unit_no: "A-101", agreed_price: 5_000_000, stage: "Plinth", stage_base: 100_000, stage_gst: 0, stage_amount: 100_000, previous_dues: 0,
      total_due: 100_000, demanded_on: "2026-12-17", due_date: "2027-01-01", notes: [], status: "issued", draft: false, cancelled: false, cancel_reason: null, version: 1,
      developer: { name: "Avnee Estates LLP", rera: null, address: null, gstin: null, signatory: null, designation: null },
      bank: { name: null, holder: null, account: null, ifsc: null, branch: null },
      interest: { as_of: "2026-12-17", own_rate: 10.95, base_rate: 8.95, margin: 2, gst_rate: 18, total: 300, accrued: 300, payable: 300.9, gst_on_interest: 0.9, gst_on_interest_rate: 18, agreement_on: "2026-12-07",
        rows: [{ stage: "Plinth", due_date: "2026-11-17", interest_from: "2026-12-07", days: 10, own_unpaid: 100_000, own_interest: 300, gst_unpaid: 0, gst_interest: 0 }] } };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4/demands/9/letter": letter } });
    renderApp("/demand-letter/4/9");
    const sec = await screen.findByRole("region", { name: "Interest on delayed payment" });
    expect(sec).toHaveTextContent("Interest counts only from the agreement date (7 December 2026), never before it.");
    expect(within(sec).getByRole("row", { name: /Plinth/ })).toHaveTextContent("interest from 7 December 2026, the agreement date");
  });
});
