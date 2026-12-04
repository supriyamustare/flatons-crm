import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail } from "../hooks/usePostSales";
import type { Receipt, Receipts } from "../hooks/useReceipts";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const kase = {
  id: 4, case_code: "PSC-00004", status: "accepted", onboarding_status: "approved", customer: "Anita Desai", project: "Habitat", unit_no: "1114",
  booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-11-17", agreed_price: 3_225_000, owner: null, sales_exec: null, created_at: "2026-11-17T05:00:00Z",
  kyc_done: 4, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: "2026-11-17T05:00:00Z", handover: [], profile: null, co_applicants: [],
  requirements: [], documents: [], profile_problems: [], can_edit: false, can_view_kyc: false, history: [],
} as unknown as CaseDetail;
const r = (status: Receipt["status"], extra: Partial<Receipt> = {}): Receipt => ({
  id: 12, receipt_no: "RCT-00012", amount: 587_500, received_on: "2026-12-04", mode: "cheque", source: "own", payer_name: "Rohit Patil", reference: "004512",
  bank_name: "ICICI Bank", notes: null, from_booking: false, status, matched: 587_500, unapplied: 0, matches: [{ stage_seq: 1, charge_head: null, amount: 587_500 }],
  recorded_by: { id: 5, full_name: "Priya Finance", role: "finance" }, recorded_at: "2026-12-04T06:00:00Z", confirmed_by: null, confirmed_at: null,
  void_reason: null, voided_at: null, can_match: false, can_confirm: false, can_bounce: false, can_reverse: false, ...extra,
});
const list = (receipts: Receipt[]): Receipts => ({
  ledger_exists: true, can_record: false, receipts, stages: [], other_charges: [],
  balances: { received: 0, received_own: 0, loan_disbursed: 0, total_outstanding: 0, currently_demanded: 0, overdue: 0, own_contribution_required: 0,
    loan_not_disbursed: 0, under_dispute: 0, other_charges: 0, unapplied: 0, pending_confirmation: 0 },
});
const v = (version: number, extra = {}) => ({ id: version, version, source: version === 1 ? "template" : "edited", created_at: "2026-12-04T07:00:00Z", by: "Supriya Mustare",
  sent_at: null, sent_to: null, sent_by: null, url: `/api/post-sales/cases/4/receipts/12/doc/${version}/download`,
  pdf_url: `/api/post-sales/cases/4/receipts/12/doc/${version}/pdf`, pdf_error: null, ...extra });
const st = (versions: unknown[], extra = {}) => ({ receipt_no: "RCT-00012", confirmed: true, template_available: true, editor_problem: null, can_edit: true,
  can_send: versions.length > 0, versions, ...extra });

async function openReceipts() {
  await userEvent.click(await screen.findByRole("tab", { name: "Receipts" }));
  return screen.findByRole("tabpanel", { name: "Receipts" });
}

describe("receipt document", () => {
  it("a confirmed receipt is filled from the company format, reviewed in Word, and sent as a PDF", async () => {
    const { post } = mockApi(makeUser("admin"), {
      get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": list([r("confirmed")]), "/post-sales/cases/4/receipts/12/doc": st([]) },
      post: { "/post-sales/cases/4/receipts/12/doc/create": st([v(1)]),
        "/post-sales/cases/4/receipts/12/doc/send": st([v(1, { sent_at: "2026-12-04T08:00:00Z", sent_to: "rohit@example.com" })], { message: "Receipt RCT-00012 queued for rohit@example.com" }) },
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/post-sales/4");
    const panel = await openReceipts();
    await userEvent.click(within(panel).getByRole("button", { name: "Receipt" }));
    const d = await screen.findByRole("dialog", { name: "Receipt document: RCT-00012" });
    await userEvent.click(within(d).getByRole("button", { name: "Create receipt" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/receipts/12/doc/create", {}));
    expect(await within(d).findByRole("link", { name: "Review in Word editor" })).toHaveAttribute("href", "/receipt-editor/4/12");
    expect(within(d).getByRole("link", { name: "View PDF" })).toHaveAttribute("href", "/api/post-sales/cases/4/receipts/12/doc/1/pdf");
    await userEvent.click(within(d).getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/receipts/12/doc/send", undefined));
    expect(await screen.findByText("Receipt RCT-00012 queued for rohit@example.com")).toBeInTheDocument();
    expect(within(d).getByRole("list", { name: "Versions" })).toHaveTextContent("sent to rohit@example.com");
  });

  it("only confirmed receipts get a receipt document; a sent one is marked", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/receipts": list([r("recorded", { id: 13, receipt_no: "RCT-00013" }), r("confirmed", { doc_sent_at: "2026-12-04T08:00:00Z" })]) } });
    renderApp("/post-sales/4");
    const panel = await openReceipts();
    expect(within(panel).getAllByRole("button", { name: "Receipt" })).toHaveLength(1);
    expect(within(within(panel).getByRole("row", { name: /RCT-00012/ })).getByText("Receipt sent")).toBeInTheDocument();
    expect(within(within(panel).getByRole("row", { name: /RCT-00013/ })).queryByText("Receipt sent")).not.toBeInTheDocument();
  });

  it("the receipt opens in the Word editor; Save, then Send", async () => {
    const DocEditor = vi.fn(() => ({ destroyEditor: vi.fn() }));
    (window as unknown as { DocsAPI: unknown }).DocsAPI = { DocEditor };
    let versions = [v(1)];
    const { get, post } = mockApi(makeUser("finance"), { get: {} });
    const origGet = get.getMockImplementation() as any; // eslint-disable-line @typescript-eslint/no-explicit-any
    get.mockImplementation(async (url: string, ...rest: unknown[]) => {
      if (url === "/post-sales/cases/4/receipts/12/doc") return { data: st(versions) } as never;
      if (url === "/post-sales/cases/4/receipts/12/doc/editor") return { data: { config: { document: { key: "r1" }, editorConfig: {}, token: "t" }, api_js: "x", version: 1 } } as never;
      return origGet(url, ...rest);
    });
    post.mockImplementation(async (url: string) => {
      if (url.endsWith("/save")) { versions = [v(2), v(1)]; return { data: { ...st(versions), message: "Saving…" } } as never; }
      return { data: st(versions, { message: "Receipt RCT-00012 queued" }) } as never;
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/receipt-editor/4/12");
    await waitFor(() => expect(DocEditor).toHaveBeenCalledWith("onlyoffice-editor", expect.objectContaining({ token: "t" })));
    expect(screen.getByText(/Receipt RCT-00012/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the case" })).toHaveAttribute("href", "/post-sales/4?tab=receipts");
    const send = screen.getByRole("button", { name: "Send to customer" });
    expect(send).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/receipts/12/doc/save", undefined));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send to customer" })).toBeEnabled(), { timeout: 5000 });
    await userEvent.click(screen.getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/receipts/12/doc/send", undefined));
    delete (window as unknown as { DocsAPI?: unknown }).DocsAPI;
  });
});
