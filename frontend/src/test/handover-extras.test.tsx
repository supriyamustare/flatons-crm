import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CustomerBankDocuments, ParkingInfo } from "../pages/postsales/HandoverExtras";
import { makeUser, mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

beforeEach(() => vi.restoreAllMocks());

const doc = (id: number, category: string, title: string, approval = "under_approval") => ({ id, doc_no: `DOC-0000${id}`, category, doc_type: title, title, doc_number: null, doc_date: null,
  expiry_date: null, linked_ref: null, file_name: "x.pdf", file_type: "application/pdf", file_size: 10, sha256: "", verification: "pending", approval, visibility: "internal", status_reason: null });
const folder = { system: [], categories: [{ key: "kyc", label: "02 KYC & Customer Details", count: 1, can_upload: true }, { key: "loan", label: "06 Home Loan & Bank", count: 1, can_upload: true },
  { key: "construction", label: "07 Construction Updates", count: 1, can_upload: true }],
  documents: [doc(1, "kyc", "PAN card"), doc(2, "loan", "Sanction letter"), doc(3, "construction", "Site photos"), doc(4, "kyc", "Old Aadhaar", "withdrawn")] };

describe("handover: customer & bank documents", () => {
  it("lists only the customer and bank folders, with links", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/documents": folder } });
    renderWithProviders(<CustomerBankDocuments caseId={4} />);
    const sec = await screen.findByRole("region", { name: "Customer and bank documents" });
    expect(within(sec).getByRole("link", { name: "PAN card" })).toHaveAttribute("href", "/api/post-sales/documents/1/file");
    expect(within(sec).getByRole("link", { name: "Sanction letter" })).toBeInTheDocument();
    expect(sec).not.toHaveTextContent("Site photos"); expect(sec).not.toHaveTextContent("Old Aadhaar");
    expect(within(sec).getAllByText(/^\d\. /, { selector: "p" }).map((e) => e.textContent)).toEqual(["1. KYC & Customer Details", "2. Home Loan & Bank"]);  // numbered in order, no gaps
  });

  it("sends a document to the customer or the bank", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/documents": folder },
      post: { "/post-sales/documents/2/send": { message: "Sanction letter queued for suresh@example.com", to: "suresh@example.com" } } });
    renderWithProviders(<CustomerBankDocuments caseId={4} />);
    const row = (await screen.findByRole("link", { name: "Sanction letter" })).closest("li")!;
    await userEvent.click(within(row).getByRole("button", { name: "Send to bank" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/documents/2/send", { to: "bank" }));
  });

  it("uploads to a chosen folder", async () => {
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/documents": folder }, post: { "/post-sales/cases/4/documents": folder } });
    renderWithProviders(<CustomerBankDocuments caseId={4} />);
    const form = await screen.findByRole("form", { name: "Upload a document" });
    expect(within(form).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose…", "1. KYC & Customer Details", "2. Home Loan & Bank"]);
    await userEvent.selectOptions(within(form).getByLabelText("Folder"), "kyc");
    await userEvent.type(within(form).getByLabelText("Document name"), "Aadhaar card");
    await userEvent.upload(within(form).getByLabelText("File"), new File(["%PDF"], "a.pdf", { type: "application/pdf" }));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const fd = post.mock.calls[0][1] as FormData;
    expect([fd.get("category"), fd.get("title")]).toEqual(["kyc", "Aadhaar card"]);
  });

  it("site staff see the documents but can't send", async () => {
    mockApi(makeUser("site"), { get: { "/post-sales/cases/4/documents": folder } });
    renderWithProviders(<CustomerBankDocuments caseId={4} />);
    await screen.findByRole("link", { name: "PAN card" });
    expect(screen.queryByRole("button", { name: "Send to customer" })).not.toBeInTheDocument();
  });
});

describe("handover: parking", () => {
  it("shows the parking no. and cost", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/parking": { parking_no: "P-12", parking_cost: 300_000, source: "ledger" } } });
    renderWithProviders(<ParkingInfo caseId={4} />);
    const sec = await screen.findByRole("region", { name: "Parking" });
    expect(sec).toHaveTextContent("Parking no.P-12"); expect(sec).toHaveTextContent("Parking cost₹ 3,00,000");
  });
});
