import type { UnitType } from "./inventory";
import type { UserBrief } from "./types";

export type BookingStatus = "booked" | "cancelled";
export type PaymentPreference = "self" | "bank";
export interface CustomerDetails {
  customer_name: string | null; applicant_name: string | null; customer_mobile: string | null; customer_email: string | null;
  customer_address: string | null; payment_preference: PaymentPreference | null; bank_name: string | null; banker_name: string | null; banker_phone: string | null;
}
export type Ownership = "individual" | "joint" | "company" | "partnership" | "huf" | "trust" | "other";
export interface CoApplicantInfo { name: string; relation?: string | null; mobile?: string | null; email?: string | null; date_of_birth?: string | null; ownership_pct?: string | null }
/** Stage 1 handover details (what sales hands to post-sales). */
export interface HandoverInfo {
  ownership_type: Ownership | null; entity_name: string | null; customer_dob: string | null; primary_share_pct: string | null; co_applicants: CoApplicantInfo[];
  sales_manager_id: number | null; payment_plan_type: string | null; payment_plan_note: string | null; parking_type: string | null; parking_status: string | null;
  discount_amount: number | null; discount_note: string | null; source_crm_id: string | null; erp_id: string | null; accounting_code: string | null;
  lead_code: string; project_code: string | null; payment_plan_label: string | null; parking_type_label: string | null; parking_status_label: string | null;
}
export const OWNERSHIP_LABELS: Record<Ownership, string> = { individual: "Individual", joint: "Joint", company: "Company", partnership: "Partnership firm / LLP", huf: "HUF", trust: "Trust", other: "Other permitted entity" };
export const PLAN_LABELS: Record<string, string> = { construction_linked: "Construction-linked", time_linked: "Time-linked", down_payment: "Down-payment", subvention: "Subvention", other: "Other approved plan" };
export const PARKING_TYPE_LABELS: Record<string, string> = { covered: "Covered", open: "Open", stilt: "Stilt", basement: "Basement", podium: "Podium", mechanical: "Mechanical / stack", none: "No parking" };
export const PARKING_STATUS_LABELS: Record<string, string> = { allotted: "Allotted", requested: "Requested", waitlisted: "Waitlisted", not_applicable: "Not applicable" };
export type PaymentMode = "cheque" | "bank_transfer" | "upi" | "card" | "cash" | "other";

export interface Booking {
  id: number; booking_code: string; status: BookingStatus;
  lead: { id: number; lead_code: string; name: string; mobile: string; email: string | null; city: string | null };
  project: { id: number; name: string };
  unit: { id: number; unit_no: string; unit_type: UnitType; building: string | null; floor_number: number | null;
    carpet_sqft: string | null; builtup_sqft: string | null; address_note: string | null };
  booking_date: string; agreement_date: string | null; agreed_price: number; booking_amount: number; balance: number;
  payment_mode: PaymentMode | null; payment_reference: string | null; channel_partner: string | null;
  commission_pct: string | null; commission_expected: number | null; commission_received: number; notes: string | null; commitments?: string | null;
  sales_exec: UserBrief | null; recorded_by: UserBrief | null; customer: CustomerDetails;
  sales_manager?: UserBrief | null; handover?: HandoverInfo;
  partner?: { id: number; name: string; company_name: string | null } | null; created_at: string;
  cancelled_at: string | null; cancellation_reason: string | null;
  history: { at: string; action: string; actor: UserBrief | null; details: Record<string, unknown> | null }[];
}

export interface MissingDetails {
  lead_id: number; lead_code: string; name: string; mobile: string; project: { id: number; name: string } | null;
  assigned_to: UserBrief | null; booked_since: string;
}

export interface BookingPage {
  items: Booking[]; total: number; page: number; page_size: number;
  totals: { count: number; agreed_value: number; booking_amount: number; commission_expected: number; commission_received: number };
  missing_details: MissingDetails[];
}

export const PAYMENT_MODES: PaymentMode[] = ["cheque", "bank_transfer", "upi", "card", "cash", "other"];
export const PAYMENT_LABELS: Record<PaymentMode, string> = {
  cheque: "Cheque", bank_transfer: "Bank transfer (NEFT / RTGS / IMPS)", upi: "UPI", card: "Card", cash: "Cash", other: "Other",
};
export const HISTORY_LABELS: Record<string, string> = {
  created: "Booking recorded", customer_updated: "Customer details updated", agreement_done: "Agreement done", agreement_undone: "Agreement undone", edited: "Details changed", commission_received: "Commission received updated", cancelled: "Booking cancelled",
};

/** Any payment mode except cash needs its reference (same rule as the server). */
export function referenceLabel(mode: PaymentMode | ""): string | null {
  if (!mode || mode === "cash") return null;
  return mode === "cheque" ? "Cheque number" : "Payment reference (UTR / transaction ID)";
}
export function referenceOk(mode: PaymentMode | "", ref: string): boolean {
  return referenceLabel(mode) === null || ref.trim().length >= 3;
}
