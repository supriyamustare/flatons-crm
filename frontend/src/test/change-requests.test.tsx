import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail } from "../hooks/usePostSales";
import { PortalApp, papi } from "../portal/PortalApp";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const kase = {
  id: 4, case_code: "PSC-00004", status: "accepted", onboarding_status: "approved", customer: "Anita Desai", project: "Habitat", unit_no: "1114",
  booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-11-17", agreed_price: 3_225_000, owner: null, sales_exec: null, created_at: "2026-11-17T05:00:00Z",
  kyc_done: 4, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: "2026-11-17T05:00:00Z", handover: [], profile: null, co_applicants: [],
  requirements: [], documents: [], profile_problems: [], can_edit: true, can_view_kyc: true, history: [],
} as unknown as CaseDetail;
const kinds = [{ key: "mobile", label: "Mobile number", auto: true, legal: false }, { key: "ownership", label: "Ownership or purchaser-name change", auto: false, legal: true }];
const item = (o: Record<string, unknown> = {}) => ({
  id: 1, number: "CR-00001", kind: "mobile", kind_label: "Mobile number", auto: true, legal: false, old_value: "9000000001", new_value: "9820012345", reason: "Lost SIM",
  channel: "portal", raised_by: "Customer (anita@example.com)", created_at: "2026-12-09T05:00:00Z", status: "submitted", status_label: "Submitted",
  verified_by: null, verified_at: null, decided_by: null, decided_at: null, decision_note: null, effective_date: null, applied_by: null, applied_at: null, applied_note: null,
  documents: [], history: [{ at: "2026-12-09T05:00:00Z", by: "Customer (anita@example.com)", action: "raised", note: "Lost SIM" }],
  can_upload: true, can_remove_docs: true, can_verify: false, can_decide: false, decide_blocker: null, can_reject: true, can_apply: false, can_withdraw: true, ...o,
});
const state = (items: unknown[], o: Record<string, unknown> = {}) => ({ items, kinds, can_raise: true, open: items.length, today: "2026-12-09", ...o });
const URL = "/post-sales/cases/4/change-requests";

describe("change requests on the case", () => {
  it("raises a request and shows what's next", async () => {
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4": kase, [URL]: state([]) },
      post: { [URL]: state([item({ channel: "staff", raised_by: "Priya" })]) } });
    renderApp("/post-sales/4?tab=changes");
    const tab = await screen.findByRole("region", { name: "Change requests" });
    expect(within(tab).getByText("No change requests yet.")).toBeInTheDocument();
    await userEvent.click(within(tab).getByRole("button", { name: /Raise change request/ }));
    const d = await screen.findByRole("dialog", { name: "Raise a change request" });
    await userEvent.selectOptions(within(d).getByLabelText("What should change?"), "ownership");
    expect(d).toHaveTextContent("never changes the executed agreement");
    await userEvent.selectOptions(within(d).getByLabelText("What should change?"), "mobile");
    await userEvent.type(within(d).getByLabelText("New value"), "9820012345");
    await userEvent.click(within(d).getByRole("button", { name: "Raise request" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(URL, { kind: "mobile", new_value: "9820012345", reason: null }));
    const li = await screen.findByRole("listitem", { name: "CR-00001" });
    expect(li).toHaveTextContent("Next: attach the supporting documents and verify (no documents yet)");
  });

  it("a manager approves with an effective date; the person who verified is told someone else approves", async () => {
    const verified = item({ status: "verified", status_label: "Verified", documents: [{ id: "d1", name: "sim.pdf", by: "Priya", at: "2026-12-09T05:00:00Z" }], can_decide: true, can_remove_docs: false });
    const { post } = mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, [URL]: state([verified]) },
      post: { [`${URL}/1/approve`]: state([item({ status: "applied", status_label: "Completed", effective_date: "2026-12-09", can_upload: false, can_reject: false, can_withdraw: false })]) } });
    renderApp("/post-sales/4?tab=changes");
    const li = await screen.findByRole("listitem", { name: "CR-00001" });
    expect(within(li).getByRole("link", { name: "sim.pdf" })).toHaveAttribute("href", `/api${URL}/1/documents/d1`);
    await userEvent.click(within(li).getByRole("button", { name: "Approve" }));
    const d = await screen.findByRole("dialog", { name: "Approve CR-00001" });
    expect(d).toHaveTextContent("updated as soon as you approve");
    await userEvent.clear(within(d).getByLabelText("Effective date"));
    await userEvent.type(within(d).getByLabelText("Effective date"), "2026-12-15");
    expect(d).toHaveTextContent("updated automatically on this date");
    await userEvent.clear(within(d).getByLabelText("Effective date"));
    await userEvent.type(within(d).getByLabelText("Effective date"), "2026-12-09");
    await userEvent.click(within(d).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${URL}/1/approve`, { effective_date: "2026-12-09", note: null }));
    expect(await screen.findByText("Completed")).toBeInTheDocument();
  });

  it("blocks the verifier from approving and needs a note to mark a legal change done", async () => {
    const mine = item({ status: "verified", status_label: "Verified", decide_blocker: "You verified it, so someone else approves" });
    const legal = item({ id: 2, number: "CR-00002", kind: "ownership", kind_label: "Ownership or purchaser-name change", auto: false, legal: true, status: "approved",
      status_label: "Approved", effective_date: "2026-12-09", can_apply: true, can_reject: false, can_withdraw: false });
    const { post } = mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, [URL]: state([legal, mine]) }, post: { [`${URL}/2/apply`]: state([legal, mine]) } });
    renderApp("/post-sales/4?tab=changes");
    const first = await screen.findByRole("listitem", { name: "CR-00001" });
    expect(within(first).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(first).toHaveTextContent("You verified it, so someone else approves");
    const second = screen.getByRole("listitem", { name: "CR-00002" });
    expect(second).toHaveTextContent("(legal process)");
    await userEvent.click(within(second).getByRole("button", { name: "Mark as done" }));
    const d = await screen.findByRole("dialog", { name: "Mark as done CR-00002" });
    expect(within(d).getByRole("button", { name: "Mark as done" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText("What was done (document, number, date)"), "Deed registered 4567/2026");
    await userEvent.click(within(d).getByRole("button", { name: "Mark as done" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${URL}/2/apply`, { note: "Deed registered 4567/2026" }));
  });

  it("is hidden from finance", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase } });
    renderApp("/post-sales/4?tab=changes");
    const tabs = await screen.findByRole("tablist", { name: "Case" });
    expect(within(tabs).queryByRole("tab", { name: "Change requests" })).not.toBeInTheDocument();
    expect(within(tabs).getByRole("tab", { name: "Customer" })).toBeInTheDocument();
  });
});

describe("portal", () => {
  it("lists the customer's change requests on My Profile", async () => {
    const me = { email: "anita@example.com", name: "Anita Desai", units: [{ case_id: 4, project: "Habitat", tower: "Habitat", unit: "1114", status: "Booked" }] };
    const map: Record<string, unknown> = {
      "/me": me,
      "/cases/4/profile": { name: "Anita Desai", email: "a@example.com", mobile: "9000000001", correspondence_address: null, preferred_language: null, contact: { email: true, sms: false, whatsapp: false }, note: "We verify changes." },
      "/cases/4/profile/change-requests": [{ number: "CR-00003", what: "Mobile number", new_value: "9820012345", status: "Verified", requested_on: "2026-12-09", effective_date: null, note: null }],
    };
    vi.spyOn(papi, "get").mockImplementation(async (url: string) => {
      if (!(url in map)) throw Object.assign(new Error("404"), { response: { status: 404, data: { detail: "Not found" } } });
      return { data: map[url] } as never;
    });
    window.history.pushState({}, "", "/portal/4/profile");
    render(<PortalApp />);
    const card = await screen.findByRole("region", { name: "Your change requests" });
    expect(card).toHaveTextContent("CR-00003 · Mobile number · Verified");
  });
});
