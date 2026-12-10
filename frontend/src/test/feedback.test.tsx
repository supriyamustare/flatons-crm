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
const fb = (o: Record<string, unknown> = {}) => ({
  id: 1, number: "FB-00001", event: "possession", event_label: "Possession handover", ref: "POS-3", about: "possession handover", department: "crm", department_label: "CRM",
  requested_at: "2026-12-09T05:00:00Z", requested_by: "Automatic", rating: null, comments: null, unresolved: null, unresolved_detail: null, responded_at: null,
  response_channel: null, recorded_by: null, repeat_complaints: null, negative: false, review_status: null, review_owner: null, review_owner_id: null, review_due: null,
  review_overdue: false, corrective_action: null, action_owner: null, action_due: null, closed_at: null, closed_by: null, closure_note: null,
  history: [{ at: "2026-12-09T05:00:00Z", by: "CRM (automatic)", action: "requested", note: "possession handover" }],
  can_record: true, can_act: false, can_close: false, can_reassign: false, ...o,
});
const st = (items: unknown[]) => ({ items, events: [{ key: "possession", label: "Possession handover" }, { key: "other", label: "Other" }],
  departments: [{ key: "crm", label: "CRM" }, { key: "after_sales", label: "After-sales" }], can_request: true,
  staff: [{ id: 5, name: "Priya", role: "crm_manager" }, { id: 8, name: "Sam (site)", role: "after_sales" }], today: "2026-12-10" });
const URL = "/post-sales/cases/4/feedback";

describe("Feedback tab", () => {
  it("records a phone answer; a low rating shows the review", async () => {
    const negative = fb({ rating: 2, comments: "Keys late", responded_at: "2026-12-10T05:00:00Z", response_channel: "phone", recorded_by: "Priya", negative: true,
      review_status: "open", review_owner: "Priya", review_due: "2026-12-08", review_overdue: true, can_record: false, can_act: true, can_reassign: true });
    const { post } = mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, [URL]: st([fb()]) }, post: { [`${URL}/1/response`]: st([negative]) } });
    renderApp("/post-sales/4?tab=feedback");
    const li = await screen.findByRole("listitem", { name: "FB-00001" });
    expect(li).toHaveTextContent("Waiting for the customer");
    await userEvent.click(within(li).getByRole("button", { name: "Record answer" }));
    const d = await screen.findByRole("dialog");
    expect(within(d).getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.selectOptions(within(d).getByLabelText("Rating"), "2");
    await userEvent.type(within(d).getByLabelText("Comments (optional)"), "Keys late");
    await userEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${URL}/1/response`, { rating: 2, comments: "Keys late", unresolved: false, unresolved_detail: null, channel: "phone" }));
    const review = await screen.findByRole("region", { name: "Review of FB-00001" });
    expect(review).toHaveTextContent("Review open"); expect(review).toHaveTextContent("Overdue"); expect(review).toHaveTextContent("Owner Priya");
    expect(screen.getByRole("button", { name: "Record corrective action" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close review" })).not.toBeInTheDocument();  // action first
  });

  it("records the corrective action with an owner and due date, then closes", async () => {
    const open = fb({ rating: 1, responded_at: "2026-12-10T05:00:00Z", response_channel: "portal", negative: true, review_status: "open", review_owner: "Priya", review_due: "2026-12-12", can_record: false, can_act: true });
    const acting = { ...open, review_status: "action", corrective_action: "Hand over the second key", action_owner: "Sam (site)", action_due: "2026-12-12", can_close: true };
    const { post } = mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, [URL]: st([open]) },
      post: { [`${URL}/1/action`]: st([acting]), [`${URL}/1/close`]: st([{ ...acting, review_status: "closed", closure_note: "Key handed over", closed_by: "Priya", can_act: false, can_close: false }]) } });
    renderApp("/post-sales/4?tab=feedback");
    await userEvent.click(await screen.findByRole("button", { name: "Record corrective action" }));
    let d = await screen.findByRole("dialog");
    await userEvent.type(within(d).getByLabelText("Corrective action"), "Hand over the second key");
    await userEvent.selectOptions(within(d).getByLabelText("Owner of the action"), "8");
    await userEvent.clear(within(d).getByLabelText("Due by")); await userEvent.type(within(d).getByLabelText("Due by"), "2026-12-12");
    await userEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${URL}/1/action`, { corrective_action: "Hand over the second key", action_owner_id: 8, action_due: "2026-12-12" }));
    await userEvent.click(await screen.findByRole("button", { name: "Close review" }));
    d = await screen.findByRole("dialog");
    await userEvent.type(within(d).getByLabelText("What was done and how it was confirmed"), "Key handed over");
    await userEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${URL}/1/close`, { note: "Key handed over" }));
    await waitFor(() => expect(screen.getByRole("region", { name: "Review of FB-00001" })).toHaveTextContent("Review closed"));
  });

  it("is not shown to finance", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase } });
    renderApp("/post-sales/4");
    const tabs = await screen.findByRole("tablist", { name: "Case" });
    expect(within(tabs).queryByRole("tab", { name: "Feedback" })).not.toBeInTheDocument();
  });
});

describe("Reports › Satisfaction", () => {
  const block = { requests: 3, responses: 2, response_rate: 67, avg_rating: 3, distribution: {}, negative: 1, unresolved: 0, repeat_complainants: 0, reviews_open: 1, reviews_overdue: 1, actions_closed: 0 };
  it("shows overall figures, open reviews and departments for the CRM manager", async () => {
    mockApi(makeUser("crm_manager"), { get: { "/flat-report": { as_of: "2026-12-10", projects: [], rows: [] }, "/feedback-report": {
      as_of: "2026-12-10", overall: block, by_department: [{ key: "projects", label: "Projects / site", ...block, avg_rating: 1, response_rate: null }], by_project: [], by_event: [],
      open_reviews: [{ number: "FB-00002", case_id: 4, customer: "Anita Desai", project: "Habitat", event_label: "Unit inspection", department_label: "Projects / site", rating: 1, unresolved: false, status: "To review", owner: "Priya", due: "2026-12-08", overdue: true }],
      projects: [{ id: 1, name: "Habitat" }] } } });
    renderApp("/reports?view=satisfaction");
    expect(await screen.findByRole("tab", { name: "Satisfaction", selected: true })).toBeInTheDocument();
    expect(await screen.findByLabelText("Overall")).toHaveTextContent("Average rating3 / 5");
    const reviews = screen.getByRole("table", { name: "Reviews still open" });
    expect(within(reviews).getByRole("link", { name: "FB-00002" })).toHaveAttribute("href", "/post-sales/4?tab=feedback");
    expect(reviews).toHaveTextContent("(overdue)");
    const dept = screen.getByRole("table", { name: "By department" });
    expect(within(dept).getByRole("row", { name: /Projects \/ site/ })).toHaveTextContent("N/A");
  });
});

describe("portal My Feedback", () => {
  it("rates a waiting request, and asks what's unresolved", async () => {
    const me = { email: "anita@example.com", name: "Anita Desai", units: [{ case_id: 4, project: "Habitat", tower: "Habitat", unit: "1114", status: "Booked" }] };
    const item = { id: 3, number: "FB-00003", about: "possession handover", event: "Possession handover", asked_on: "2026-12-09", answered: false, rating: null, comments: null, unresolved: null, unresolved_detail: null, being_reviewed: false };
    vi.spyOn(papi, "get").mockImplementation(async (url: string) => {
      const map: Record<string, unknown> = { "/me": me, "/cases/4/feedback": [item] };
      if (!(url in map)) throw Object.assign(new Error("404"), { response: { status: 404, data: { detail: "Not found" } } });
      return { data: map[url] } as never;
    });
    const post = vi.spyOn(papi, "post").mockResolvedValue({ data: { ...item, answered: true, rating: 4, being_reviewed: true, message: "Thank you. Your CRM team will look into what is still not right." } } as never);
    window.history.pushState({}, "", "/portal/4/feedback");
    render(<PortalApp />);
    const form = await screen.findByRole("form", { name: "Feedback on your possession handover" });
    await userEvent.click(within(form).getByLabelText("4 – Good"));
    await userEvent.click(within(form).getByLabelText("Something is still not resolved"));
    expect(within(form).getByRole("button", { name: "Send feedback" })).toBeDisabled();
    await userEvent.type(within(form).getByLabelText("What is still not resolved?"), "Second key missing");
    await userEvent.click(within(form).getByRole("button", { name: "Send feedback" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cases/4/feedback/3", { rating: 4, comments: null, unresolved: true, unresolved_detail: "Second key missing" }));
    expect(await screen.findByRole("status")).toHaveTextContent("look into");
  });
});
