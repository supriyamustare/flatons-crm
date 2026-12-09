import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectMilestones } from "../components/inventory/Milestones";
import type { Milestone } from "../hooks/useDemands";
import { makeUser, mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

beforeEach(() => vi.restoreAllMocks());

const ms = (id: number, name: string, status: Milestone["status"]): Milestone => ({ id, name, status, completed_on: status === "verified" ? "2026-12-01" : null, note: null,
  returned_reason: null, reported_by: null, reported_at: null, verified_by: null, verified_at: null, evidence: [], can_report: false, can_verify: false });
const milestones = [ms(3, "Plinth", "verified"), ms(4, "5th Slab", "verified"), ms(5, "6th Slab", "planned")];
const preview = {
  customers: 2, demands: 2, stages: 3,
  to_send: [
    { case_id: 1, case_code: "PSC-00001", customer: "Anita Desai", unit: "301", stages: ["Plinth", "5th Slab"], total: 651_450, reason: null },
    { case_id: 2, case_code: "PSC-00002", customer: "Rohit Patil", unit: "702", stages: ["5th Slab"], total: 325_725, reason: null },
  ],
  held: [{ case_id: 3, case_code: "PSC-00003", customer: "Sneha Kulkarni", unit: "601", stages: ["Plinth", "5th Slab"], total: 651_450, reason: "Demand letters can be sent once the agreement is registered." }],
};

describe("approve and send demands", () => {
  it("a CRM manager previews who gets what, sees who is on hold, and sends in one click", async () => {
    const { get, post } = mockApi(makeUser("crm_manager"), { get: { "/projects/1/milestones": milestones, "/projects/1/demands/send-preview": preview },
      post: { "/projects/1/demands/send": { ...preview, sent: 2, message: "Sent 2 demands to 2 customers" } } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    await userEvent.click(await screen.findByRole("button", { name: "Approve and send demands" }));
    const d = await screen.findByRole("dialog", { name: "Approve and send demands" });
    const table = await within(d).findByRole("table", { name: "Demands to send" });
    expect(within(table).getByRole("row", { name: /Rohit Patil/ })).toHaveTextContent("Unit 702");  // a 7th-floor flat gets the 5th slab
    expect(within(table).getByRole("row", { name: /Anita Desai/ })).toHaveTextContent("Plinth, 5th Slab");
    expect(within(d).getByRole("note", { name: "On hold" })).toHaveTextContent("Sneha Kulkarni (Unit 601): Plinth, 5th Slab — Demand letters can be sent once the agreement is registered.");
    await userEvent.click(within(d).getByRole("button", { name: "Approve and send 2 demands to 2 customers" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/projects/1/demands/send", {}));
    expect(await screen.findByText("Sent 2 demands to 2 customers")).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("/projects/1/demands/send-preview", expect.objectContaining({ params: undefined }));
  });

  it("one milestone's demands from its row", async () => {
    const { get, post } = mockApi(makeUser("admin"), { get: { "/projects/1/milestones": milestones, "/projects/1/demands/send-preview": preview },
      post: { "/projects/1/demands/send": { ...preview, sent: 2, message: "Sent 2 demands to 2 customers" } } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    const sends = await screen.findAllByRole("button", { name: "Send demands" });
    expect(sends).toHaveLength(2);  // only the verified milestones
    await userEvent.click(sends[1]);
    const d = await screen.findByRole("dialog", { name: "Send demands: 5th Slab" });
    expect(get).toHaveBeenCalledWith("/projects/1/demands/send-preview", expect.objectContaining({ params: { milestone_id: 4 } }));
    await userEvent.click(await within(d).findByRole("button", { name: /Approve and send/ }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/projects/1/demands/send", { milestone_id: 4 }));
  });

  it("only CRM managers and admins see the button", async () => {
    mockApi(makeUser("finance"), { get: { "/projects/1/milestones": milestones } });
    renderWithProviders(<ProjectMilestones projectId={1} />);
    await screen.findByText("5th Slab");
    expect(screen.queryByRole("button", { name: "Approve and send demands" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send demands" })).not.toBeInTheDocument();
  });
});
