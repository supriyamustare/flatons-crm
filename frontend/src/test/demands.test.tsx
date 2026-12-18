import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectMilestones } from "../components/inventory/Milestones";
import type { Demand, Demands, Milestone } from "../hooks/useDemands";
import type { CaseDetail } from "../hooks/usePostSales";
import { makeUser, mockApi } from "./mockApi";
import { renderApp, renderWithProviders } from "./render";

beforeEach(() => vi.restoreAllMocks());

const kase = {
  id: 4, case_code: "PSC-00004", status: "accepted", onboarding_status: "documents_pending", customer: "Anita Desai", project: "Habitat", unit_no: "1114",
  booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-11-17", agreed_price: 3_225_000, owner: null, sales_exec: null, created_at: "2026-11-17T05:00:00Z",
  kyc_done: 0, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: "2026-11-17T05:00:00Z", handover: [], profile: null, co_applicants: [],
  requirements: [], documents: [], profile_problems: [], can_edit: false, can_view_kyc: false, history: [],
} as unknown as CaseDetail;
const draft: Demand = {
  id: 7, demand_no: "DMD-00007", version: 1, stage_seq: 3, stage_name: "Plinth", stage_amount: 325_725, previous_dues: 3_225, total_due: 328_950,
  demanded_on: "2026-11-17", due_date: "2026-12-02", status: "draft", payment: "—", outstanding_now: 325_725, note: null, cancel_reason: null, issue_method: null,
  prepared_by: null, submitted_by: null, approved_by: null, issued_by: null, issued_at: null, supersedes: null,
  can_submit: true, can_approve: false, can_issue: false, can_cancel: false,
};
const ready: Demands = { demands: [draft], can_create: [], ledger_approved: true, readiness: { ready: true, missing: [] } };

async function openDemands() {
  await userEvent.click(await screen.findByRole("tab", { name: "Demands" }));
  return screen.findByRole("tabpanel", { name: "Demands" });
}

describe("milestones", () => {
  const plinth: Milestone = { id: null, name: "Plinth", status: "planned", completed_on: null, note: null, returned_reason: null, reported_by: null, reported_at: null,
    verified_by: null, verified_at: null, evidence: [], can_report: true, can_verify: false };
  it("site staff report a milestone with evidence", async () => {
    const { post } = mockApi(makeUser("site"), { get: { "/projects/1/milestones": [plinth] }, post: { "/projects/1/milestones/report": { ...plinth, status: "reported" } } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    await userEvent.click(await screen.findByRole("button", { name: "Report complete" }));
    const d = await screen.findByRole("dialog", { name: "Report complete: Plinth" });
    expect(within(d).getByRole("button", { name: "Report complete" })).toBeDisabled();  // evidence needed
    await userEvent.upload(within(d).getByLabelText("Evidence (photos or certificates)"), new File([new Uint8Array([0x89, 0x50])], "slab.png", { type: "image/png" }));
    await userEvent.click(within(d).getByRole("button", { name: "Report complete" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const [url, form] = post.mock.calls[0] as [string, FormData];
    expect(url).toBe("/projects/1/milestones/report");
    expect([form.get("name"), (form.get("files") as File).name]).toEqual(["Plinth", "slab.png"]);
  });

  it("a CRM manager verifies and sees what it did", async () => {
    const reported = { ...plinth, id: 3, status: "reported" as const, completed_on: "2026-11-16", can_report: false, can_verify: true };
    mockApi(makeUser("crm_manager"), { get: { "/projects/1/milestones": [reported] },
      post: { "/projects/1/milestones/3/verify": { cases: 3, demands: 2, ledgers_not_approved: 1, due_date: "2026-12-02" } } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    await userEvent.click(await screen.findByRole("button", { name: "Verify" }));
    expect(await screen.findByText("Plinth verified: 3 bookings demanded (due 2026-12-02), 2 draft demands; 1 ledgers not yet approved")).toBeInTheDocument();
  });
});

describe("demands tab", () => {
  it("submitting is blocked until the project's details are complete", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, readiness: { ready: false, missing: ["GSTIN", "Account number"] } } } });
    renderApp("/post-sales/4");
    const panel = await openDemands();
    expect(panel).toHaveTextContent("Demand letters need the project’s details first: GSTIN, Account number");
    expect(within(panel).getByRole("button", { name: "Submit for approval" })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: "Letter" })).toBeInTheDocument();
  });

  it("approve, then issue with how it was sent", async () => {
    const pending = { ...draft, status: "pending_approval" as const, can_submit: false, can_approve: true, can_cancel: true };
    const approved = { ...pending, status: "approved" as const, can_approve: false, can_issue: true };
    const { post } = mockApi(makeUser("finance_approver"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [pending] } },
      post: { "/post-sales/cases/4/demands/7/approve": { ...ready, demands: [approved] }, "/post-sales/cases/4/demands/7/issue": { ...ready, demands: [{ ...approved, status: "issued", can_issue: false, payment: "unpaid", issue_method: "courier" }] } } });
    renderApp("/post-sales/4");
    const panel = await openDemands();
    await userEvent.click(within(panel).getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("DMD-00007 approved")).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Send to customer" }));
    const d = await screen.findByRole("dialog", { name: "Send DMD-00007 to the customer" });
    await userEvent.selectOptions(within(d).getByLabelText("Sent by"), "courier");
    await userEvent.click(within(d).getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/demands/7/issue", { method: "courier" }));
    expect(await within(panel).findByText("Unpaid")).toBeInTheDocument();
  });

  it("an approved demand waits for the registered agreement before it can be sent", async () => {
    const held = { ...draft, status: "approved" as const, can_submit: false, can_issue: false, waiting_for_agreement: true, can_cancel: true };
    mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [held], send_ready: false,
      send_blocked: "Demand letters can be sent once the agreement is registered.", agreement_date: null } } });
    renderApp("/post-sales/4");
    const panel = await openDemands();
    expect(within(panel).getByRole("note", { name: "Demand letters on hold" })).toHaveTextContent("Demand letters can be sent once the agreement is registered.");
    const send = within(panel).getByRole("button", { name: "Send to customer" });
    expect(send).toBeDisabled();
    expect(send).toHaveAccessibleDescription("Waits for the registered agreement");
  });

  it("cancel needs a reason and drafts a new version by default", async () => {
    const issued = { ...draft, status: "issued" as const, can_submit: false, can_cancel: true, payment: "unpaid" };
    const { post } = mockApi(makeUser("finance_approver"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [issued] } },
      post: { "/post-sales/cases/4/demands/7/cancel": ready } });
    renderApp("/post-sales/4");
    const panel = await openDemands();
    await userEvent.click(within(panel).getByRole("button", { name: "Cancel…" }));
    const d = await screen.findByRole("dialog", { name: "Cancel DMD-00007" });
    expect(within(d).getByRole("button", { name: "Cancel demand" })).toBeDisabled();
    await userEvent.type(within(d).getByLabelText("Reason"), "Wrong address");
    await userEvent.click(within(d).getByRole("button", { name: "Cancel demand" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/demands/7/cancel", { reason: "Wrong address", reissue: true }));
  });

  it("the letter is marked DRAFT before approval", async () => {
    const letter = { demand_no: "DMD-00007", case_code: "PSC-00004", booking_code: "BKG-00009", customer: "Anita Desai", co_applicants: null, address: "Baner, Pune",
      project: "Habitat", unit_no: "1114", agreed_price: 3_225_000, stage: "Plinth", stage_base: 322_500, stage_gst: 3_225, stage_amount: 325_725, previous_dues: 3_225,
      total_due: 328_950, demanded_on: "2026-11-17", due_date: "2026-12-02", notes: [], status: "draft", draft: true, cancelled: false, cancel_reason: null, version: 1,
      developer: { name: "Avnee Estates LLP", rera: "P52100099999", address: "Kharadi", gstin: "27ABCFA1234K1ZP", signatory: "Rahul Test", designation: "Partner" },
      bank: { name: "HDFC Bank", holder: "Avnee Estates LLP", account: "50200012345678", ifsc: "HDFC0001234", branch: "Kharadi" } };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4/demands/7/letter": letter } });
    renderApp("/demand-letter/4/7");
    const art = await screen.findByRole("article", { name: "Demand letter" });
    expect(art).toHaveTextContent("DRAFT · NOT FOR ISSUE");
    expect(art).toHaveTextContent("Total payable by 2 December 2026₹ 3,28,950");
    expect(art).toHaveTextContent("50200012345678");
  });
});

describe("demand countdown", () => {
  const issued = (id: number, days_left: number | null, payment = "unpaid"): Demand => ({ ...draft, id, demand_no: `DMD-0000${id}`, stage_name: `Stage ${id}`, status: "issued", payment, days_left });
  const list = { ...ready, demands: [issued(1, 15), issued(2, 2), issued(3, 0), issued(4, -4, "overdue"), issued(5, null, "paid"), { ...draft, id: 6, demand_no: "DMD-00006" }] };

  it("shows days left, the last 3 days, due today and overdue; nothing once paid or before issue", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": list } });
    renderApp("/post-sales/4?tab=demands");
    const row = async (no: string) => (await screen.findByText(new RegExp(`${no} ·`))).closest("li")!;
    expect(await row("DMD-00001")).toHaveTextContent("15 days left");
    expect((await row("DMD-00002")).textContent).toContain("2 days left");
    expect(await row("DMD-00003")).toHaveTextContent("Due today");
    expect(await row("DMD-00004")).toHaveTextContent("Overdue 4 days");
    expect(await row("DMD-00005")).not.toHaveTextContent(/days left|Overdue \d|Due today/);
    expect(await row("DMD-00006")).not.toHaveTextContent(/days left|Overdue \d|Due today/);
  });

  it("the Show filter narrows to overdue demands", async () => {
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": list } });
    renderApp("/post-sales/4?tab=demands");
    await userEvent.selectOptions(await screen.findByLabelText("Show"), "overdue");
    expect(screen.getByText(/DMD-00004 ·/)).toBeInTheDocument();
    expect(screen.queryByText(/DMD-00001 ·/)).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Show"), "soon");
    expect(screen.getByText(/DMD-00002 ·/)).toBeInTheDocument(); expect(screen.getByText(/DMD-00003 ·/)).toBeInTheDocument();
    expect(screen.queryByText(/DMD-00004 ·/)).not.toBeInTheDocument();
  });
});

describe("demand timeline and follow-up mails", () => {
  const issuedD = (over: Partial<Demand>): Demand => ({ ...draft, id: 1, demand_no: "DMD-00001", status: "issued", payment: "unpaid", issued_on: "2026-11-20", due_date: "2026-12-05",
    days_passed: 5, period_days: 15, days_left: 10, can_follow_up: true, follow_ups: [], ...over });

  it("shows the demand date to today, days passed and remaining", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [issuedD({})] } } });
    renderApp("/post-sales/4?tab=demands");
    const tl = await screen.findByLabelText("Demand timeline");
    expect(tl).toHaveTextContent("Demand date 2026-11-20"); expect(tl).toHaveTextContent("Due 2026-12-05");
    expect(tl).toHaveTextContent("5 days passed · 10 days remaining");
    expect(within(tl).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "5");
  });

  it("shows overdue days", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [issuedD({ days_passed: 18, days_left: -3 })] } } });
    renderApp("/post-sales/4?tab=demands");
    expect(await screen.findByLabelText("Demand timeline")).toHaveTextContent("18 days passed · overdue 3 days");
  });

  it("sends a follow-up mail after confirming, and lists it", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const sent = { ...ready, demands: [issuedD({ follow_ups: [{ sent_at: "2026-11-25T05:00:00Z", by: "Pooja Test", days_passed: 5, days_left: 10, status: "queued", reason: null }] })] };
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [issuedD({})] } },
      post: { "/post-sales/cases/4/demands/1/follow-up": sent } });
    renderApp("/post-sales/4?tab=demands");
    await userEvent.click(await screen.findByRole("button", { name: "Send follow-up mail" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/demands/1/follow-up", undefined));
    await userEvent.click(await screen.findByText("Follow-up mails (1)"));
    expect(screen.getByText(/by Pooja Test · 5 days passed, 10 days remaining/)).toBeInTheDocument();
  });

  it("no follow-up button when it isn't allowed", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": { ...ready, demands: [issuedD({ can_follow_up: false })] } } });
    renderApp("/post-sales/4?tab=demands");
    await screen.findByLabelText("Demand timeline");
    expect(screen.queryByRole("button", { name: "Send follow-up mail" })).not.toBeInTheDocument();
  });

  it("Letter opens the demand letter in the company format: review in Word, PDF, fill again", async () => {
    const v = (version: number, source: string) => ({ id: version, version, source, created_at: "2026-12-07T06:00:00Z", by: "Supriya Mustare", sent_at: null, sent_to: null, sent_by: null,
      url: `/api/post-sales/cases/4/demands/7/doc/${version}/download`, pdf_url: `/api/post-sales/cases/4/demands/7/doc/${version}/pdf`, pdf_error: null });
    const st = (versions: unknown[]) => ({ demand_no: "DMD-00007", status: "approved", template_available: true, editor_problem: null, can_edit: true, versions });
    const { post } = mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": ready, "/post-sales/cases/4/demands/7/doc": st([v(1, "template")]) },
      post: { "/post-sales/cases/4/demands/7/doc/create": st([v(2, "template"), v(1, "template")]) } });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/post-sales/4");
    const panel = await openDemands();
    await userEvent.click(within(panel).getByRole("button", { name: "Letter" }));
    const d = await screen.findByRole("dialog", { name: "Demand letter: DMD-00007" });
    expect(await within(d).findByRole("link", { name: "Review in Word editor" })).toHaveAttribute("href", "/demand-editor/4/7");
    expect(within(d).getByRole("link", { name: "View PDF" })).toHaveAttribute("href", "/api/post-sales/cases/4/demands/7/doc/1/pdf");
    expect(within(d).getByRole("link", { name: "Download Word" })).toHaveAttribute("href", "/api/post-sales/cases/4/demands/7/doc/1/download");
    await userEvent.click(within(d).getByRole("button", { name: "Fill the format again" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/demands/7/doc/create", { replace: true }));
    expect(await within(d).findByText("Version 2")).toBeInTheDocument();
  });

  it("a sent demand's letter can be updated with today's interest and emailed", async () => {
    const v = (version: number, source: string, as_of: string | null = null, sent = false) => ({ id: version, version, source, as_of, created_at: "2026-12-18T06:00:00Z", by: "Supriya Mustare",
      sent_at: sent ? "2026-12-18T07:00:00Z" : null, sent_to: sent ? "anita@example.com" : null, sent_by: null,
      url: `/api/post-sales/cases/4/demands/7/doc/${version}/download`, pdf_url: `/api/post-sales/cases/4/demands/7/doc/${version}/pdf`, pdf_error: null });
    const st = (versions: unknown[], message?: string) => ({ demand_no: "DMD-00007", status: "issued", issued: true, template_available: true, editor_problem: null, can_edit: true, versions, message });
    const { post } = mockApi(makeUser("crm_manager"), { get: { "/post-sales/cases/4": kase, "/post-sales/cases/4/demands": ready, "/post-sales/cases/4/demands/7/doc": st([v(1, "template")]) },
      post: { "/post-sales/cases/4/demands/7/doc/create": st([v(2, "interest", "2026-12-18"), v(1, "template")]),
        "/post-sales/cases/4/demands/7/doc/2/send": st([v(2, "interest", "2026-12-18", true), v(1, "template")], "Sent to the customer: DMD-00007 with interest of Rs 493") } });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/post-sales/4");
    const panel = await openDemands();
    await userEvent.click(within(panel).getByRole("button", { name: "Letter" }));
    const d = await screen.findByRole("dialog", { name: "Demand letter: DMD-00007" });
    const box = await within(d).findByLabelText("Interest on delayed payment");
    expect(within(box).queryByRole("button", { name: "Email to customer" })).not.toBeInTheDocument();
    await userEvent.click(within(box).getByRole("button", { name: "Update with today’s interest" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/demands/7/doc/create", { replace: true, as_of_today: true }));
    expect(await within(d).findByText("Interest till 18 Dec 2026")).toBeInTheDocument();
    expect(within(d).getByText(/Version 2 · updated with interest till 18 Dec 2026/)).toBeInTheDocument();
    await userEvent.click(within(box).getByRole("button", { name: "Email to customer" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/demands/7/doc/2/send", undefined));
    expect(await within(d).findByText(/emailed to anita@example.com/)).toBeInTheDocument();
    expect(within(box).queryByRole("button", { name: "Email to customer" })).not.toBeInTheDocument();  // sent once
  });

  it("the demand letter's Word editor has Save but no Send (it goes out with the demand)", async () => {
    const DocEditor = vi.fn(() => ({ destroyEditor: vi.fn() }));
    (window as unknown as { DocsAPI: unknown }).DocsAPI = { DocEditor };
    mockApi(makeUser("crm_manager"), { get: {
      "/post-sales/cases/4/demands/7/doc": { demand_no: "DMD-00007", status: "approved", template_available: true, editor_problem: null, can_edit: true, versions: [] },
      "/post-sales/cases/4/demands/7/doc/editor": { config: { document: { key: "d1" }, editorConfig: {}, token: "t" }, api_js: "x", version: 1 } } });
    renderApp("/demand-editor/4/7");
    await waitFor(() => expect(DocEditor).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send to customer" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the case" })).toHaveAttribute("href", "/post-sales/4?tab=demands");
    delete (window as unknown as { DocsAPI?: unknown }).DocsAPI;
  });
});
