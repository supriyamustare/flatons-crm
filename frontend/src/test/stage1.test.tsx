import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Booking, HandoverInfo } from "../lib/bookings";
import type { CaseDetail } from "../hooks/usePostSales";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

const ravi = { id: 7, full_name: "Ravi Kumar", role: "executive" as const };
const empty: HandoverInfo = {
  ownership_type: null, entity_name: null, customer_dob: null, primary_share_pct: null, co_applicants: [], sales_manager_id: null, payment_plan_type: null,
  payment_plan_note: null, parking_type: null, parking_status: null, discount_amount: null, discount_note: null, source_crm_id: null, erp_id: null, accounting_code: null,
  lead_code: "L-5", project_code: "GM", payment_plan_label: null, parking_type_label: null, parking_status_label: null,
};
const booking: Booking = {
  id: 9, booking_code: "BKG-00009", status: "booked",
  lead: { id: 5, lead_code: "L-5", name: "Anita Desai", mobile: "+919876543210", email: null, city: "Baner" },
  project: { id: 1, name: "Green Meadows" },
  unit: { id: 201, unit_no: "201", unit_type: "2bhk", building: "A Wing", floor_number: 2, carpet_sqft: "680", builtup_sqft: "890", address_note: null },
  booking_date: "2026-10-27", agreement_date: null, agreed_price: 7_200_000, booking_amount: 200_000, balance: 7_000_000, payment_mode: null, payment_reference: null,
  channel_partner: null, commission_pct: null, commission_expected: null, commission_received: 0, notes: null, sales_exec: ravi, recorded_by: ravi,
  customer: { customer_name: "Anita Desai", applicant_name: null, customer_mobile: "+919876543210", customer_email: null, customer_address: null, payment_preference: null, bank_name: null, banker_name: null, banker_phone: null },
  created_at: "2026-10-27T08:00:00Z", cancelled_at: null, cancellation_reason: null, history: [], sales_manager: null, handover: empty,
};
const filled: Booking = {
  ...booking, sales_manager: { id: 3, full_name: "Meena Shah", role: "manager" },
  handover: { ...empty, ownership_type: "joint", primary_share_pct: "60.00", customer_dob: "1985-04-12", co_applicants: [{ name: "Rahul Desai", relation: "Spouse", ownership_pct: "40.00", mobile: "9876500000" }],
    sales_manager_id: 3, payment_plan_type: "construction_linked", payment_plan_label: "Construction-linked", parking_type: "stilt", parking_type_label: "Stilt", parking_status: "allotted",
    parking_status_label: "Allotted", discount_amount: 50_000, discount_note: "Festive offer", erp_id: "SAP-11223" },
};

describe("Stage 1 handover details on the booking", () => {
  it("the salesperson records ownership, co-applicants, plan, parking, discount and IDs", async () => {
    const { patch } = mockApi(makeUser("executive", { id: 7 }), {
      get: { "/bookings/9": booking, "/post-sales/by-booking/9": new Error("none"), "/bookings/sales-managers": [{ id: 3, full_name: "Meena Shah", role: "manager" }] },
      patch: { "/bookings/9/handover-details": filled },
    });
    renderApp("/bookings/9");
    const sec = await screen.findByRole("region", { name: "Handover details" });
    expect(sec).toHaveTextContent("OwnershipNot recorded");
    await userEvent.click(within(sec).getByRole("button", { name: "Edit handover details" }));
    const d = await screen.findByRole("dialog", { name: "Handover details" });
    await userEvent.selectOptions(within(d).getByLabelText("Ownership type"), "joint");
    await userEvent.type(within(d).getByLabelText("Primary applicant's share (%)"), "60");
    await userEvent.click(within(d).getByRole("button", { name: /Add co-applicant/ }));
    const co = within(d).getByRole("group", { name: "Co-applicant 1" });
    await userEvent.type(within(co).getByLabelText("Co-applicant name"), "Rahul Desai");
    await userEvent.type(within(co).getByLabelText("Relation"), "Spouse");
    await userEvent.type(within(co).getByLabelText("Share (%)"), "30");
    expect(d).toHaveTextContent("Shares total 90% (must be 100%)");
    await userEvent.clear(within(co).getByLabelText("Share (%)")); await userEvent.type(within(co).getByLabelText("Share (%)"), "40");
    await userEvent.selectOptions(await within(d).findByLabelText("Sales manager"), "3");
    await userEvent.selectOptions(within(d).getByLabelText("Payment plan type"), "construction_linked");
    await userEvent.selectOptions(within(d).getByLabelText("Parking type"), "stilt");
    await userEvent.selectOptions(within(d).getByLabelText("Parking allocation"), "allotted");
    await userEvent.type(within(d).getByLabelText("Discount (₹)"), "50000");
    await userEvent.type(within(d).getByLabelText("What it is and who approved it"), "Festive offer");
    await userEvent.type(within(d).getByLabelText("ERP ID"), "SAP-11223");
    await userEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("/bookings/9/handover-details", expect.objectContaining({
      ownership_type: "joint", primary_share_pct: "60", sales_manager_id: 3, payment_plan_type: "construction_linked", parking_type: "stilt", parking_status: "allotted",
      discount_amount: 50000, discount_note: "Festive offer", erp_id: "SAP-11223", entity_name: null,
      co_applicants: [{ name: "Rahul Desai", relation: "Spouse", mobile: null, email: null, date_of_birth: null, ownership_pct: "40" }],
    })));
    const after = await screen.findByRole("region", { name: "Handover details" });
    await waitFor(() => expect(after).toHaveTextContent("Joint (primary 60%)"));
    expect(after).toHaveTextContent("Rahul Desai · Spouse · 40% · 9876500000");
    expect(after).toHaveTextContent("Stilt, allotted");
  });

  it("another executive can see but not edit", async () => {
    mockApi(makeUser("executive", { id: 99 }), { get: { "/bookings/9": filled, "/post-sales/by-booking/9": new Error("none") } });
    renderApp("/bookings/9");
    const sec = await screen.findByRole("region", { name: "Handover details" });
    expect(within(sec).queryByRole("button", { name: "Edit handover details" })).not.toBeInTheDocument();
  });

  it("post-sales sees what sales recorded on the case's Handover tab", async () => {
    const kase = {
      id: 4, case_code: "PSC-00004", status: "handover_pending", onboarding_status: "not_started", customer: "Anita Desai", project: "Green Meadows", unit_no: "201",
      booking_id: 9, booking_code: "BKG-00009", booking_date: "2026-10-27", agreed_price: 7_200_000, owner: null, sales_exec: null, created_at: "2026-10-27T05:00:00Z",
      kyc_done: 0, kyc_total: 4, returned_reason: null, clarification_reason: null, accepted_at: null, profile: null, co_applicants: [], requirements: [], documents: [],
      profile_problems: [], can_edit: false, can_view_kyc: true, history: [],
      handover: [{ item: "Co-applicant(s) for joint ownership", ok: true, required: true }, { item: "Booking document: Booking form", ok: false, required: false }],
    } as unknown as CaseDetail;
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4": kase, "/bookings/9": filled, "/post-sales/cases/4/customer-emails": new Error("x"), "/post-sales/cases/4/parking": new Error("x") } });
    renderApp("/post-sales/4?tab=handover");
    const from = await screen.findByRole("region", { name: "From sales" });
    expect(from).toHaveTextContent("Joint (primary 60%)"); expect(from).toHaveTextContent("Meena Shah"); expect(from).toHaveTextContent("Construction-linked");
    expect(screen.getByRole("tabpanel", { name: "Handover" })).toHaveTextContent("Booking document: Booking form");
  });
});
