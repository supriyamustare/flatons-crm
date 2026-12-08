import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PortalApp } from "../portal/PortalApp";
import { oapi } from "../portal/Onboarding";

beforeEach(() => { vi.restoreAllMocks(); });

const info = (signed_in = false) => ({ first_name: "Anita", project: "Habitat", unit: "1101", email: "an*******@example.com", mobile: "******0001", email_verified: false, mobile_required: false, mobile_verified: false, signed_in });
const req = (key: string, label: string, status = "missing") => ({ applicant_id: null, applicant: "Anita Desai", key, label, accepted_types: key === "identity" ? ["aadhaar", "passport"] : [key],
  accepted: key === "identity" ? [{ value: "aadhaar", label: "Aadhaar" }, { value: "passport", label: "Passport" }] : [{ value: key, label }], status, document_id: null, note: null });
const details = (over: Record<string, unknown> = {}) => ({
  status: "documents_pending", clarification_reason: null, can_edit: true, project: "Habitat", unit: "1101",
  profile: { ownership_type: "individual", legal_name: "Anita Desai", entity_name: null, date_of_birth: null, pan: null, mobile: "+919000000001", email: "anita@example.com",
    correspondence_address: null, permanent_address: null, ownership_pct: null, preferred_language: null, communication_needs: null, contact_email: true, contact_sms: true, contact_whatsapp: false,
    nominee_name: null, nominee_relation: null, nominee_mobile: null },
  locked: ["legal_name", "mobile", "email"], consents: { portal: false, electronic: false, data: false }, co_applicants: [],
  requirements: [req("pan", "PAN card"), req("identity", "Identity proof")], corrections: [],
  field_labels: { legal_name: "Name (as on PAN)", date_of_birth: "Date of birth", pan: "PAN", mobile: "Mobile", email: "Email", correspondence_address: "Correspondence address", permanent_address: "Permanent address", ownership_pct: "Your ownership share (%)" },
  still_needed: [], details_confirmed: false, submitted_at: null, ...over });
const open = (path: string) => { window.history.pushState({}, "", path); render(<PortalApp />); };

describe("onboarding link", () => {
  it("verifies the email with a code, then shows the steps", async () => {
    let signedIn = false;
    vi.spyOn(oapi, "get").mockImplementation(async (url: string) => ({ data: url.endsWith("/details") ? details() : info(signedIn) }) as never);
    const post = vi.spyOn(oapi, "post").mockImplementation(async (url: string) => {
      if (url.endsWith("/verify")) { signedIn = true; return { data: { verified: true, mobile_required: false } } as never; }
      return { data: { message: "We've sent a 6-digit code to an*******@example.com." } } as never;
    });
    open("/portal/onboarding/tok123");
    expect(await screen.findByText("Welcome, Anita")).toBeInTheDocument();
    expect(screen.getByText("an*******@example.com")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send me a code" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/tok123/code", { channel: "email" }));
    await userEvent.type(await screen.findByLabelText("6-digit code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/tok123/verify", { channel: "email", code: "123456" }));
    expect(await screen.findByRole("region", { name: "1. Your details" })).toBeInTheDocument();
    for (const t of ["2. Joint purchasers", "3. KYC documents", "4. Preferences and consents", "Submit"]) expect(screen.getByRole("region", { name: t })).toBeInTheDocument();
  });

  it("an expired link explains what to do", async () => {
    vi.spyOn(oapi, "get").mockRejectedValue(Object.assign(new Error("404"), { response: { status: 404, data: { detail: "This link isn't valid any more. Please ask your relationship executive for a new one." } } }));
    open("/portal/onboarding/old");
    expect(await screen.findByRole("alert")).toHaveTextContent("ask your relationship executive for a new one");
  });

  it("fills empty details, requests a correction for one on file, uploads a document and submits", async () => {
    vi.spyOn(oapi, "get").mockImplementation(async (url: string) => ({ data: url.endsWith("/details") ? details() : info(true) }) as never);
    const put = vi.spyOn(oapi, "put").mockResolvedValue({ data: details({ profile: { ...details().profile, pan: "ABCDE1234F" }, locked: ["legal_name", "mobile", "email", "pan"] }) } as never);
    const post = vi.spyOn(oapi, "post").mockImplementation(async (url: string) => {
      if (url.endsWith("/corrections")) return { data: { ...details(), message: "Thank you. Your request TKT-00009 has been sent; our team will verify and update your details." } } as never;
      if (url.endsWith("/submit")) throw Object.assign(new Error("422"), { response: { status: 422, data: { detail: "Still needed: Consent for processing your data" } } });
      return { data: details({ requirements: [req("pan", "PAN card", "pending"), req("identity", "Identity proof")] }) } as never;
    });
    open("/portal/onboarding/tok123");
    const mine = await screen.findByRole("region", { name: "1. Your details" });
    await userEvent.type(within(mine).getByLabelText("PAN"), "ABCDE1234F");
    await userEvent.click(within(mine).getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/tok123/details", { pan: "ABCDE1234F" }));
    await userEvent.click(within(mine).getAllByRole("button", { name: "Request a correction" })[0]);
    await userEvent.type(within(mine).getByLabelText("What it should be"), "Anita R. Desai");
    await userEvent.click(within(mine).getByRole("button", { name: "Send correction" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/tok123/corrections", { field: "legal_name", new_value: "Anita R. Desai", note: null }));
    expect(await within(mine).findByRole("status")).toHaveTextContent("TKT-00009");

    const docs = screen.getByRole("region", { name: "3. KYC documents" });
    await userEvent.upload(within(docs).getByLabelText("File for PAN card (Anita Desai)"), new File(["%PDF-1.4"], "pan.pdf", { type: "application/pdf" }));
    await userEvent.click(within(docs).getAllByRole("button", { name: "Upload" })[0]);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/tok123/kyc", expect.any(FormData)));
    const fd = post.mock.calls.find((c) => c[0] === "/tok123/kyc")![1] as FormData;
    expect(fd.get("doc_type")).toBe("pan");
    expect(await within(docs).findByText("Uploaded")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Submit for review" }));
    expect(await within(screen.getByRole("region", { name: "Submit" })).findByRole("alert")).toHaveTextContent("Consent for processing your data");
  });

  it("after submitting it thanks the customer and locks the form", async () => {
    vi.spyOn(oapi, "get").mockImplementation(async (url: string) => ({ data: url.endsWith("/details") ? details({ status: "under_review", can_edit: false }) : info(true) }) as never);
    open("/portal/onboarding/tok123");
    expect(await screen.findByText(/are with our team for review/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit for review" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Request a correction" })).not.toBeInTheDocument();
  });
});
