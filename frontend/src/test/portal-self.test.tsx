import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PortalApp, papi } from "../portal/PortalApp";

beforeEach(() => { vi.restoreAllMocks(); });

const me = { email: "anita@example.com", name: "Anita Desai", units: [{ case_id: 4, project: "Habitat", tower: "Habitat", unit: "1114", status: "Booked" }] };
function routes(map: Record<string, unknown>) {
  return vi.spyOn(papi, "get").mockImplementation(async (url: string) => {
    if (url === "/me") return { data: me } as never;
    if (!(url in map)) throw Object.assign(new Error("404"), { response: { status: 404, data: { detail: "Not found" } } });
    return { data: map[url] } as never;
  });
}
const open = (path: string) => { window.history.pushState({}, "", path); render(<PortalApp />); };

const cats = [{ value: "document", label: "Document download request" }, { value: "payment", label: "Payment or ledger clarification" }];
const ticket = { id: 7, number: "TKT-00007", category: "Document download request", title: "Missing receipt", status: "Resolved: please confirm", open: true,
  raised_at: "2026-12-01T05:00:00Z", promised_by: "2026-12-04T05:00:00Z", escalated: false, resolution: "Uploaded", can_confirm: true, can_reply: true,
  timeline: [{ at: "2026-12-01T05:00:00Z", what: "Request received", text: "Need my receipt" }, { at: "2026-12-02T05:00:00Z", what: "Resolution proposed", text: "Uploaded to My Documents" }] };

describe("portal part 2", () => {
  it("menu has the new sections; a request is raised and a resolution confirmed", async () => {
    routes({ "/cases/4/requests": { items: [ticket], categories: cats } });
    const post = vi.spyOn(papi, "post").mockImplementation(async (url: string) => ({ data: url.endsWith("/requests") ? { message: "Thank you. Your request TKT-00008 has been received.", request: ticket } : ticket }) as never);
    open("/portal/4/requests?category=document&title=Document%20needed");
    const nav = await screen.findByRole("navigation", { name: "Portal" });
    for (const l of ["My Loan", "My Requests", "Possession", "Warranties & Defects"]) expect(within(nav).getByRole("link", { name: l })).toBeInTheDocument();
    expect(await screen.findByLabelText("What is it about?")).toHaveValue("document");
    expect(screen.getByLabelText("Subject")).toHaveValue("Document needed");
    await userEvent.type(screen.getByLabelText("Details"), "Allotment letter please");
    await userEvent.click(screen.getByRole("button", { name: "Send request" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cases/4/requests", { category: "document", title: "Document needed", description: "Allotment letter please" }));
    expect(await screen.findByRole("status")).toHaveTextContent("TKT-00008");
    const list = screen.getByRole("list", { name: "Your requests" });
    await userEvent.click(within(list).getByText(/TKT-00007/));
    expect(within(list).getByText("Uploaded to My Documents")).toBeInTheDocument();
    await userEvent.selectOptions(within(list).getByLabelText("How satisfied are you? (optional)"), "5");
    await userEvent.click(within(list).getByRole("button", { name: "Yes, it’s resolved" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cases/4/requests/7/confirmation", { confirmed: true, rating: 5, comment: null }));
    expect(within(list).getByRole("button", { name: "No, it isn’t" })).toBeDisabled();
  });

  it("documents can be searched and downloaded together", async () => {
    routes({ "/cases/4/documents": [
      { id: 1, title: "Receipt RCT-00001", type: "Receipt", category: "Receipts", date: "2026-11-20", released_at: "2026-11-21T00:00:00Z" },
      { id: 2, title: "Demand DMD-00003", type: "Demand", category: "Demands", date: "2026-12-01", released_at: "2026-12-01T00:00:00Z" },
      { id: 3, title: "Allotment letter", type: "Letter", category: "Booking", date: "2026-11-17", released_at: "2026-11-17T00:00:00Z" }] });
    open("/portal/4/documents");
    await userEvent.type(await screen.findByLabelText("Search (title, demand or receipt number)"), "dmd-00003");
    let list = screen.getByRole("list", { name: "Documents" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    await userEvent.clear(screen.getByLabelText("Search (title, demand or receipt number)"));
    await userEvent.type(screen.getByLabelText("From"), "2026-11-18");
    list = screen.getByRole("list", { name: "Documents" });
    expect(within(list).queryByText("Allotment letter")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Select all shown" }));
    expect(screen.getByRole("link", { name: "Download 2 as a zip" })).toHaveAttribute("href", "/api/portal/cases/4/documents-bundle?ids=1,2");
    expect(screen.getByRole("link", { name: "Request a document" })).toHaveAttribute("href", expect.stringContaining("/portal/4/requests?category=document"));
  });

  it("loan, possession and warranties", async () => {
    routes({
      "/cases/4/loan": { has_loan: true, lender: "HDFC Bank", sanctioned_amount: 2_500_000, sanction_date: "2026-11-20", sanction_valid_until: null, disbursed: 500_000, not_yet_disbursed: 2_000_000,
        technical_check: "Cleared", legal_check: "In progress", bank_contact: "Priya", disbursements: [{ for: "Plinth", requested_on: "2026-11-25", amount: 500_000, received_on: "2026-11-28", status: "Received" }],
        documents_needed: [{ name: "Salary slips", requested_on: "2026-11-20", submitted: false }], note: "For your loan account details, contact your bank." },
      "/cases/4/possession": { started: true, status: "Readiness in progress", pending: ["Inspection pending"], for_you: ["Check the fixed snags and tell us if you accept them"],
        dates: { construction_completed: "2026-11-01", possession_offered: null, legally_eligible: null, actual_possession: null }, appointments: [], inspections: [],
        snags: [{ id: 5, description: "Tile cracked", location: "Bathroom", status: "Closed", due_on: null, your_response: null, can_respond: true }], handover_completed: null },
      "/cases/4/warranties": { warranties: [{ id: 1, name: "Waterproofing", category: "Waterproofing", provider: null, period_months: 60, start: null, end: null, in_warranty: null }],
        possession_on: null, defects: [], categories: [{ value: "plumbing", label: "Plumbing" }] },
    });
    const post = vi.spyOn(papi, "post").mockResolvedValue({ data: { warranties: [], defects: [{ number: "DEF-00002", reported_on: "2026-12-07", category: "Plumbing", description: "Sink leaks", location: null, status: "Received", target_date: null, in_warranty: null }], categories: [], message: "Thank you. Your complaint DEF-00002 has been received." } } as never);
    open("/portal/4/loan");
    expect(await screen.findByText("₹ 20,00,000")).toBeInTheDocument();
    expect(screen.getByText("Salary slips").closest("li")).toHaveTextContent("Needed");
    await userEvent.click(screen.getByRole("link", { name: "Possession" }));
    expect(await screen.findByText("Check the fixed snags and tell us if you accept them")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "It isn’t fixed" }));
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "Request an inspection slot" })).toHaveAttribute("href", expect.stringContaining("category=snagging"));
    await userEvent.click(screen.getByRole("link", { name: "Warranties & Defects" }));
    expect(await screen.findByText("Starts at possession")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Type of problem"), "plumbing");
    await userEvent.type(screen.getByLabelText("What’s wrong?"), "Sink leaks");
    await userEvent.click(screen.getByRole("button", { name: "Report defect" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cases/4/defects", { category: "plumbing", description: "Sink leaks", location: null, warranty_item_id: null }));
    expect(await screen.findByRole("status")).toHaveTextContent("DEF-00002");
  });
});
