import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail } from "../hooks/usePostSales";
import type { Receipt, Receipts } from "../hooks/useReceipts";
import type { Tds } from "../pages/postsales/TdsPanel";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const kase = {
  id: 4, case_code: "PSC-00004", status: "accepted", onboarding_status: "documents_pending", customer: "Anita Desai", project: "Habitat", unit_no: "1114",
  booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-11-17", agreed_price: 3_225_000, owner: null, sales_exec: null, created_at: "2026-11-17T05:00:00Z",
  kyc_done: 0, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: "2026-11-17T05:00:00Z", handover: [], profile: null, co_applicants: [],
  requirements: [], documents: [], profile_problems: [], can_edit: false, can_view_kyc: false, history: [],
} as unknown as CaseDetail;
const booking: Receipt = {
  id: 1, receipt_no: "RCT-00001", amount: 322_500, received_on: "2026-11-17", mode: "neft", source: "own", payer_name: "Anita Desai", reference: "BKG-00009",
  bank_name: null, notes: null, from_booking: true, status: "recorded", matched: 322_500, unapplied: 0, matches: [{ stage_seq: 1, charge_head: null, amount: 322_500 }],
  recorded_by: { id: 5, full_name: "Fatima Test", role: "finance" }, recorded_at: "2026-11-17T06:00:00Z", confirmed_by: null, confirmed_at: null,
  void_reason: null, voided_at: null, can_match: false, can_confirm: true, can_bounce: false, can_reverse: false,
};
const data: Receipts = {
  ledger_exists: true, can_record: false, receipts: [booking],
  stages: [{ seq: 1, name: "Booking", due: "2026-11-17", total: 325_725, paid: 0, outstanding: 325_725, is_due: true },
    { seq: 2, name: "Registration", due: "Milestone: Registration", total: 325_725, paid: 0, outstanding: 325_725, is_due: false }],
  other_charges: [{ head: "stamp_duty", label: "Stamp duty", total: 225_800, paid: 0, outstanding: 225_800 }],
  balances: { received: 0, received_own: 0, loan_disbursed: 0, total_outstanding: 3_608_171, currently_demanded: 325_725, overdue: 0, own_contribution_required: 3_608_171,
    loan_not_disbursed: 0, under_dispute: 0, other_charges: 265_800, unapplied: 0, pending_confirmation: 322_500 },
};

async function openReceipts() {
  await userEvent.click(await screen.findByRole("tab", { name: "Receipts" }));
  return screen.findByRole("tabpanel", { name: "Receipts" });
}

const tdsCredit: Receipt = { ...booking, id: 2, receipt_no: "RCT-00002", amount: 32_250, mode: "other", source: "tds", reference: "AB12345678", from_booking: false, can_confirm: false,
  matches: [{ stage_seq: 1, charge_head: null, amount: 32_250 }], matched: 32_250, payer_name: null,
  tds: { ack_no: "AB12345678", buyer_pan: "ABCDE1234F", financial_year: "2026-27", form16b_no: null, certificate: false } };
const entry = { receipt_id: 2, receipt_no: "RCT-00002", amount: 32_250, deposited_on: "2026-12-01", status: "recorded" as const, ack_no: "AB12345678", buyer_pan: "ABCDE1234F",
  financial_year: "2026-27", form16b_no: null, certificate: false, certificate_url: null, can_upload: true };
const tds: Tds = { ledger_exists: true, applicable: true, rate: 1, threshold: 5_000_000, agreement_value: 6_450_000, principal_paid: 3_225_000, expected: 32_250, verified: 0,
  awaiting: 0, shortfall: 32_250, certificates_missing: 0, entries: [], buyer_pans: [{ name: "Anita Desai", pan: "ABCDE1234F" }], can_record: true };

describe("TDS on the receipts tab", () => {
  it("TDS in Record receipt's Paid from asks for the Form 26QB details and saves a TDS credit", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": { ...data, can_record: true }, "/post-sales/cases/4/tds": tds },
      post: { "/post-sales/cases/4/tds": { ...tds, entries: [entry], awaiting: 32_250, shortfall: 0 } },
    });
    renderApp("/post-sales/4");
    const panel = await openReceipts();
    await userEvent.click(within(panel).getByRole("button", { name: "Record receipt" }));
    const d = await screen.findByRole("dialog", { name: "Record receipt" });
    await userEvent.selectOptions(within(d).getByLabelText("Paid from"), "tds");
    expect(within(d).queryByLabelText("Mode")).not.toBeInTheDocument();
    expect(within(d).queryByLabelText("Paid by")).not.toBeInTheDocument();
    await userEvent.type(within(d).getByLabelText("TDS amount (₹)"), "32250");
    await waitFor(() => expect(within(d).getByLabelText("Buyer’s PAN")).toHaveValue("ABCDE1234F"));
    expect(within(d).getByRole("button", { name: "Record TDS" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText("Form 26QB acknowledgement no."), "AB12345678");
    await userEvent.click(within(d).getByRole("button", { name: "Record TDS" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/tds", expect.objectContaining({ amount: 32_250, ack_no: "AB12345678", buyer_pan: "ABCDE1234F", form16b_no: null })));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Record receipt" })).not.toBeInTheDocument());
  });

  it("shows what's expected and records a Form 26QB deposit", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": data, "/post-sales/cases/4/tds": tds },
      post: { "/post-sales/cases/4/tds": { ...tds, awaiting: 32_250, shortfall: 0, certificates_missing: 1, entries: [entry] } },
    });
    renderApp("/post-sales/4");
    const panel = await openReceipts();
    await within(panel).findByText("Expected so far");
    const box = within(panel).getByRole("region", { name: "TDS on the purchase (section 194-IA)" });
    expect(within(box).getByText("1% of ₹ 32,25,000 paid")).toBeInTheDocument();
    await userEvent.click(within(box).getByRole("button", { name: "Record TDS" }));
    const d = await screen.findByRole("dialog", { name: "Record TDS (Form 26QB)" });
    expect(within(d).getByLabelText("TDS amount (₹)")).toHaveValue("32250");
    expect(within(d).getByLabelText("Buyer’s PAN")).toHaveValue("ABCDE1234F");
    expect(within(d).getByRole("button", { name: "Record TDS" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText("Form 26QB acknowledgement no."), "AB12345678");
    await userEvent.click(within(d).getByRole("button", { name: "Record TDS" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/tds", expect.objectContaining({ amount: 32_250, ack_no: "AB12345678", buyer_pan: "ABCDE1234F", form16b_no: null })));
    expect(await within(box).findByText("Form 16B needed")).toBeInTheDocument();
  });

  it("uploads the Form 16B; until then the receipt says it's needed", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": { ...data, receipts: [tdsCredit, booking] }, "/post-sales/cases/4/tds": { ...tds, entries: [entry], awaiting: 32_250, shortfall: 0, certificates_missing: 1 } },
      post: { "/post-sales/cases/4/tds/2/certificate": { ...tds, entries: [{ ...entry, certificate: true, form16b_no: "QWERTY1", certificate_url: "/api/post-sales/cases/4/tds/2/certificate" }] } },
    });
    renderApp("/post-sales/4");
    const panel = await openReceipts();
    expect(within(panel).getByText("Needs the Form 16B (TDS section below)")).toBeInTheDocument();
    expect(within(panel).getByText(/TDS \(Form 26QB\) · FY 2026-27/)).toBeInTheDocument();
    await userEvent.click(await within(panel).findByRole("button", { name: "Upload Form 16B" }));
    const d = await screen.findByRole("dialog");
    await userEvent.upload(within(d).getByLabelText("Form 16B file"), new File(["%PDF-1.4"], "16b.pdf", { type: "application/pdf" }));
    await userEvent.type(within(d).getByLabelText("Certificate no."), "QWERTY1");
    await userEvent.click(within(d).getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/tds/2/certificate", expect.any(FormData)));
    const fd = post.mock.calls.find((c) => c[0] === "/post-sales/cases/4/tds/2/certificate")![1] as FormData;
    expect(fd.get("form16b_no")).toBe("QWERTY1");
    expect(await within(panel).findByRole("link", { name: "Form 16B" })).toHaveAttribute("href", "/api/post-sales/cases/4/tds/2/certificate");
  });

  it("below the threshold it says TDS isn't required", async () => {
    mockApi(makeUser("auditor"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": data,
      "/post-sales/cases/4/tds": { ...tds, applicable: false, agreement_value: 3_225_000, expected: 0, shortfall: 0, can_record: false } } });
    renderApp("/post-sales/4");
    const panel = await openReceipts();
    expect(await within(panel).findByText(/Not required: the agreement value \(₹ 32,25,000\) is below ₹ 50,00,000/)).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Record TDS" })).not.toBeInTheDocument();
  });
});
