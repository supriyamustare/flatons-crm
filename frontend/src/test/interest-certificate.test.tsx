import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectMilestones } from "../components/inventory/Milestones";
import type { Milestone } from "../hooks/useDemands";
import { makeUser, mockApi } from "./mockApi";
import { renderApp, renderWithProviders } from "./render";

beforeEach(() => vi.restoreAllMocks());

const ms = (extra: Partial<Milestone> = {}): Milestone => ({ id: 3, name: "5th Slab", status: "verified", completed_on: "2026-12-01", note: null, returned_reason: null,
  reported_by: null, reported_at: null, verified_by: null, verified_at: null, evidence: [], can_report: false, can_verify: false, can_upload_certificate: true, ...extra });

describe("architect's certificate", () => {
  it("a milestone without one says so; uploading a PDF saves it", async () => {
    const { post } = mockApi(makeUser("project_manager"), { get: { "/projects/1/milestones": [ms({ architect_certificate: null })] },
      post: { "/projects/1/milestones/3/architect-certificate": ms() } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    expect(await screen.findByText("Architect’s certificate needed to send demands")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Architect’s certificate for 5th Slab (PDF)"), new File([new Uint8Array([0x25, 0x50, 0x44, 0x46])], "slab5.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const [url, form] = post.mock.calls[0] as [string, FormData];
    expect(url).toBe("/projects/1/milestones/3/architect-certificate");
    expect((form.get("file") as File).name).toBe("slab5.pdf");
    expect(await screen.findByText("Architect’s certificate saved for 5th Slab")).toBeInTheDocument();
  });

  it("an uploaded certificate is linked", async () => {
    mockApi(makeUser("crm_manager"), { get: { "/projects/1/milestones": [ms({ architect_certificate: { file_name: "slab5.pdf", url: "/api/milestones/3/architect-certificate", by: "Sameer PM", at: "2026-12-04T10:00:00Z" } })] } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    expect(await screen.findByRole("link", { name: "slab5.pdf" })).toHaveAttribute("href", "/api/milestones/3/architect-certificate");
    expect(screen.getByText(/Replace certificate/)).toBeInTheDocument();
    expect(screen.queryByText("Architect’s certificate needed to send demands")).not.toBeInTheDocument();
  });

  it("the send preview names milestones still waiting for a certificate", async () => {
    mockApi(makeUser("crm_manager"), { get: { "/projects/1/milestones": [ms({ architect_certificate: null })],
      "/projects/1/demands/send-preview": { missing_certificates: ["5th Slab"], to_send: [], held: [], customers: 0, demands: 0 } } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    await userEvent.click(await screen.findByRole("button", { name: "Approve and send demands" }));
    const d = await screen.findByRole("dialog", { name: "Approve and send demands" });
    expect(await within(d).findByRole("note", { name: "Certificates needed" })).toHaveTextContent("Waiting for the architect’s certificate: 5th Slab.");
    expect(within(d).getByRole("button", { name: /Approve and send 0 demands/ })).toBeDisabled();
  });
});

describe("interest on the demand letter", () => {
  it("shows the interest per late stage and the total with interest", async () => {
    const letter = { demand_no: "DMD-00009", case_code: "PSC-00004", booking_code: "BKG-00009", customer: "Rohit Patil", co_applicants: null, address: "Pune",
      project: "Optima Heights", unit_no: "101", agreed_price: 5_000_000, stage: "5th Slab", stage_base: 875_000, stage_gst: 43_750, stage_amount: 918_750, previous_dues: 315_000,
      total_due: 1_233_750, demanded_on: "2026-12-04", due_date: "2026-12-19", notes: [], status: "issued", draft: false, cancelled: false, cancel_reason: null, version: 1,
      developer: { name: "Avnee Estates LLP", rera: null, address: null, gstin: null, signatory: null, designation: null },
      bank: { name: null, holder: null, account: null, ifsc: null, branch: null },
      interest: { as_of: "2026-12-04", own_rate: 10.95, base_rate: 8.95, margin: 2, gst_rate: 18, total: 1460.96,
        rows: [{ stage: "4th Slab", due_date: "2026-11-19", days: 15, own_unpaid: 300_000, own_interest: 1350, gst_unpaid: 15_000, gst_interest: 110.96 }] } };
    mockApi(makeUser("finance"), { get: { "/post-sales/cases/4/demands/9/letter": letter } });
    renderApp("/demand-letter/4/9");
    const sec = await screen.findByRole("region", { name: "Interest on delayed payment" });
    expect(sec).toHaveTextContent("agreement value due × 10.95% a year (highest MCLR 8.95% + 2%) ÷ 365 × days late");
    const row = within(sec).getByRole("row", { name: /4th Slab/ });
    expect(row).toHaveTextContent("15"); expect(row).toHaveTextContent("₹ 1,350.00"); expect(row).toHaveTextContent("₹ 110.96");
    expect(within(sec).getByRole("row", { name: /^Interest on agreement value/ })).toHaveTextContent("₹ 1,350.00");
    expect(within(sec).getByRole("row", { name: /^Interest on GST/ })).toHaveTextContent("₹ 110.96");
    expect(within(sec).getByRole("row", { name: /Total dues towards interest/ })).toHaveTextContent("₹ 1,460.96");
    expect(within(sec).getByRole("row", { name: /Total payable including interest/ })).toHaveTextContent("₹ 12,35,210.96");
  });
});
