import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mobileNavFor } from "../lib/nav";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const projects = [{ id: 1, name: "Optima Heights" }];
const txn = (o: object) => ({ id: 7, txn_date: "2026-11-20", value_date: null, narration: "NEFT/UTR123/RAHUL SHARMA", reference: "UTR123", amount: 500000,
  status: "unmatched", match_method: null, receipt: null, suggested_receipt: null, case: { id: 4, case_code: "PSC-00004", customer: "Rahul Sharma", unit: "A-502" },
  suggestion: "Customer named in the narration", ignored_reason: null, matched_at: null, ...o });
const list = (items: object[], can_act = true, can_reopen = false) => ({ items, can_act, can_reopen,
  totals: { unmatched: { count: 1, amount: 500000 }, matched: { count: 3, amount: 1500000 }, ignored: { count: 0, amount: 0 } } });

describe("Bank reconciliation", () => {
  it("imports a statement and shows the result", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/projects": projects, "/bank/transactions": list([txn({})]) },
      post: { "/bank/statements": { message: "12 credits imported, 3 matched automatically" } },
    });
    renderApp("/bank");
    expect(await screen.findByText("NEFT/UTR123/RAHUL SHARMA")).toBeInTheDocument();
    expect(screen.getByText(/Suggested: Customer named in the narration/)).toHaveTextContent("Rahul Sharma, A-502");
    const file = new File(["Date,Narration,Credit\n"], "nov.csv", { type: "text/csv" });
    await userEvent.upload(screen.getByLabelText("Bank statement file"), file);
    await userEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/bank/statements", expect.any(FormData)));
    const body = post.mock.calls.find((c) => c[0] === "/bank/statements")![1] as FormData;
    expect(body.get("project_id")).toBe("1"); expect((body.get("file") as File).name).toBe("nov.csv");
    expect(await screen.findByText("12 credits imported, 3 matched automatically")).toBeInTheDocument();
  });

  it("matches a credit to a same-amount receipt", async () => {
    const { post } = mockApi(makeUser("finance"), {
      get: { "/projects": projects, "/bank/transactions": list([txn({})]),
        "/bank/transactions/7/candidates": { cases: [], receipts: [{ id: 30, receipt_no: "RCT-00030", case_id: 4, customer: "Rahul Sharma", unit: "A-502", received_on: "2026-11-19", reference: null, status: "recorded", days_apart: 1 }] } },
      post: { "/bank/transactions/7/match": txn({ status: "matched", receipt: { id: 30, receipt_no: "RCT-00030", case_id: 4, status: "recorded" } }) },
    });
    renderApp("/bank");
    await userEvent.click(await screen.findByRole("button", { name: "Match…" }));
    const dlg = await screen.findByRole("dialog");
    await userEvent.click(await within(dlg).findByRole("radio"));
    await userEvent.click(within(dlg).getByRole("button", { name: "Match" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/bank/transactions/7/match", { receipt_id: 30 }));
  });

  it("creates a receipt for the suggested customer, and ignore needs a reason", async () => {
    const { post } = mockApi(makeUser("admin"), {
      get: { "/projects": projects, "/bank/transactions": list([txn({})]),
        "/bank/transactions/7/candidates": { receipts: [], cases: [{ id: 4, case_code: "PSC-00004", customer: "Rahul Sharma", unit: "A-502", booking_code: "BK-1" }] } },
      post: { "/bank/transactions/7/create-receipt": txn({ status: "matched", receipt: { id: 31, receipt_no: "RCT-00031", case_id: 4, status: "recorded" } }),
        "/bank/transactions/7/ignore": txn({ status: "ignored" }) },
    });
    renderApp("/bank");
    await userEvent.click(await screen.findByRole("button", { name: "Create receipt…" }));
    let dlg = await screen.findByRole("dialog");
    await waitFor(() => expect(within(dlg).getByLabelText("Customer")).toHaveValue("4"));
    await userEvent.selectOptions(within(dlg).getByLabelText("Paid from"), "loan");
    await userEvent.click(within(dlg).getByRole("button", { name: "Create receipt" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/bank/transactions/7/create-receipt", { case_id: 4, source: "loan" }));
    await userEvent.click(await screen.findByRole("button", { name: "Ignore…" }));
    dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByRole("button", { name: "Ignore" })).toBeDisabled();
    await userEvent.type(within(dlg).getByLabelText(/Reason/), "Bank interest");
    await userEvent.click(within(dlg).getByRole("button", { name: "Ignore" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/bank/transactions/7/ignore", { reason: "Bank interest" }));
  });

  it("read-only roles see no actions; the approver can reopen", async () => {
    mockApi(makeUser("auditor"), { get: { "/projects": projects, "/bank/transactions": list([txn({})], false, false) } });
    renderApp("/bank");
    await screen.findByText("NEFT/UTR123/RAHUL SHARMA");
    expect(screen.queryByRole("button", { name: "Match…" })).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Import a bank statement" })).not.toBeInTheDocument();
    vi.restoreAllMocks();
    const has = (r: Parameters<typeof mobileNavFor>[0]) => [...mobileNavFor(r).bar, ...mobileNavFor(r).more].some((i) => i.label === "Bank reconciliation");
    expect(has("finance_approver")).toBe(true); expect(has("auditor")).toBe(true); expect(has("postsales_exec")).toBe(false); expect(has("executive")).toBe(false);
  });
});
