import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";
import { Printer } from "lucide-react";
import { ErrorState } from "../../components/ui";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";

interface Letter {
  demand_no: string; case_code: string; booking_code: string; customer: string; co_applicants: string | null; address: string | null; project: string; unit_no: string;
  agreed_price: number; stage: string; stage_base: number | null; stage_gst: number | null; stage_amount: number; previous_dues: number; total_due: number;
  demanded_on: string; due_date: string; notes: string[]; status: string; draft: boolean; cancelled: boolean; cancel_reason: string | null; version: number;
  developer: { name: string | null; rera: string | null; address: string | null; gstin: string | null; signatory: string | null; designation: string | null };
  bank: { name: string | null; holder: string | null; account: string | null; ifsc: string | null; branch: string | null };
  interest?: { as_of: string; own_rate: number; base_rate: number; margin: number; gst_rate: number; total: number; accrued?: number; received?: number; gst_on_interest?: number; gst_on_interest_rate?: number; payable?: number; agreement_on?: string | null;
    rows: { paid_late?: boolean; stage: string; due_date: string; interest_from?: string; days: number; own_unpaid: number; own_interest: number; gst_unpaid: number; gst_interest: number }[] };
  interest_today?: { as_of: string; own_rate: number; gst_rate: number; total: number; gst_on_interest: number; gst_on_interest_rate: number; payable: number; rows: { stage: string; due_date: string; days: number; own_unpaid: number; gst_unpaid: number; own_interest: number; gst_interest: number; paid_late?: boolean }[] } | null;
}
const paise = (n: number) => `₹ ${n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const day = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });

/** The demand letter: frozen once approved; DRAFT-marked before that; CANCELLED-stamped if cancelled. Print or save as PDF. */
export function DemandLetterPage() {
  const { caseId, demandId } = useParams();
  const q = useQuery({ queryKey: ["demand-letter", caseId, demandId], queryFn: async () => (await api.get<Letter>(`/post-sales/cases/${caseId}/demands/${demandId}/letter`)).data });
  if (q.isPending) return <p className="p-8 text-muted">Preparing the letter…</p>;
  if (q.isError) return <div className="p-8"><ErrorState message={errorMessage(q.error, "Couldn’t load the letter.")} onRetry={() => void q.refetch()} /></div>;
  const l = q.data; const dev = l.developer; const td = "border border-neutral-300 px-2 py-1"; const num = `${td} text-right tabular-nums`;
  const stamp = l.cancelled ? "CANCELLED" : l.draft ? "DRAFT · NOT FOR ISSUE" : null;
  return (
    <div className="min-h-screen bg-neutral-100 py-6 print:bg-white print:py-0">
      <div className="mx-auto mb-4 flex max-w-3xl items-center justify-between px-4 print:hidden">
        <p className="text-sm text-neutral-600">{l.cancelled ? `Cancelled: ${l.cancel_reason}` : l.draft ? "Draft: becomes final once a finance approver approves it." : "Approved letter (frozen)."}</p>
        <button type="button" onClick={() => window.print()} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-forest-900 px-4 text-sm font-medium text-white"><Printer className="size-4" aria-hidden />Print</button>
      </div>
      {l.interest_today && l.interest_today.payable > 0 && (
        <section aria-label="Interest till today" className="mx-auto mb-4 max-w-3xl rounded-xl bg-white p-4 text-sm ring-1 ring-line print:hidden">
          <p className="font-semibold">Interest till today ({day(l.interest_today.as_of)}): {paise(l.interest_today.payable)} <span className="font-normal text-muted">incl. GST on the interest. Not part of the letter as it was sent.</span></p>
          <table className="mt-2 w-full text-xs"><thead><tr className="text-muted">{["Stage", "Due on", "Days late", "Consideration unpaid", "Interest", "GST unpaid", "Interest"].map((h, i) => <th key={i} scope="col" className={`py-1 ${i >= 2 ? "text-right" : "text-left"} font-medium`}>{h}</th>)}</tr></thead>
            <tbody>{l.interest_today.rows.map((r) => <tr key={r.stage} className="border-t border-line"><td className="py-1">{r.stage}{r.paid_late ? " (paid late)" : ""}</td><td className="py-1">{day(r.due_date)}</td><td className="py-1 text-right">{r.days}</td>
              <td className="py-1 text-right tabular-nums">{inr(r.own_unpaid)}</td><td className="py-1 text-right tabular-nums">{paise(r.own_interest)}</td><td className="py-1 text-right tabular-nums">{inr(r.gst_unpaid)}</td><td className="py-1 text-right tabular-nums">{paise(r.gst_interest)}</td></tr>)}
              <tr className="border-t border-line"><td className="py-1" colSpan={6}>Interest on agreement value + interest on GST</td><td className="py-1 text-right tabular-nums">{paise(l.interest_today.total)}</td></tr>
              <tr><td className="py-1" colSpan={6}>GST on interest ({l.interest_today.gst_on_interest_rate}% a year ÷ 365 × days late)</td><td className="py-1 text-right tabular-nums">{paise(l.interest_today.gst_on_interest)}</td></tr>
              <tr className="font-semibold"><td className="py-1" colSpan={6}>Total dues towards interest till today</td><td className="py-1 text-right tabular-nums">{paise(l.interest_today.payable)}</td></tr></tbody></table>
        </section>
      )}
      <article aria-label="Demand letter" className="relative mx-auto max-w-3xl overflow-hidden bg-white p-10 text-[13px] leading-relaxed text-black shadow print:max-w-none print:p-0 print:shadow-none">
        {stamp && <div aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center"><span className="-rotate-[24deg] text-6xl font-bold text-red-600/15">{stamp}</span></div>}
        {stamp && <p className="sr-only">{stamp}</p>}
        <header className="border-b-2 border-black pb-2">
          <p className="text-lg font-bold">{dev.name ?? "—"}</p>
          <p className="text-xs">{dev.address}</p>
          <p className="text-xs">{dev.gstin ? `GSTIN ${dev.gstin}` : ""}{dev.rera ? ` · Project RERA ${dev.rera}` : ""}</p>
        </header>
        <div className="mt-4 flex justify-between text-xs"><span>Ref: {l.demand_no}{l.version > 1 ? ` (replaces an earlier letter)` : ""} · {l.booking_code}</span><span>Date: {day(l.demanded_on)}</span></div>
        <div className="mt-4"><p>To,</p><p className="font-semibold">{l.customer}</p>{l.co_applicants && <p>{l.co_applicants}</p>}<p className="whitespace-pre-line">{l.address}</p></div>
        <p className="mt-4 font-semibold">Subject: Demand for payment: {l.stage}, Unit {l.unit_no}, {l.project}</p>
        <p className="mt-3">Dear {l.customer},</p>
        <p className="mt-2">We are pleased to inform you that the <b>{l.stage}</b> stage of construction has been completed. As per the payment schedule of your booking for Unit {l.unit_no} in {l.project}, the following amount is now due:</p>
        <table className="mt-3 w-full border-collapse"><tbody>
          {l.stage_base != null && <tr><td className={td}>{l.stage} instalment</td><td className={num}>{inr(l.stage_base)}</td></tr>}
          {l.stage_gst != null && <tr><td className={td}>GST on the instalment</td><td className={num}>{inr(l.stage_gst)}</td></tr>}
          <tr><td className={td}>Amount for this stage still payable</td><td className={num}>{inr(l.stage_amount)}</td></tr>
          {l.previous_dues > 0 && <tr><td className={td}>Earlier dues still unpaid</td><td className={num}>{inr(l.previous_dues)}</td></tr>}
          <tr className="font-bold"><td className={td}>Total payable by {day(l.due_date)}</td><td className={num}>{inr(l.total_due)}</td></tr>
        </tbody></table>
        {l.interest && l.interest.total > 0 && <section aria-label="Interest on delayed payment" className="mt-4">
          <p className="font-semibold">Interest on delayed payment</p>
          <p className="text-xs">Interest on agreement value = agreement value due × {l.interest.own_rate}% a year (highest MCLR {l.interest.base_rate}% + {l.interest.margin}%) ÷ 365 × days late; interest on GST = GST due × {l.interest.gst_rate}% ÷ 365 × days late; GST on interest = (both interests) × {l.interest.gst_on_interest_rate ?? 18}% ÷ 365 × days late. Interest runs from the due date, or from the agreement registration date if that is later; none before registration. Day by day: a part payment stops interest on the part paid from its date. Interest on a stage paid late stays payable until it’s paid. Interest counts only from the agreement date{l.interest.agreement_on ? ` (${day(l.interest.agreement_on)})` : ""}, never before it. Calculated up to {day(l.interest.as_of)}.</p>
          <table className="mt-1 w-full border-collapse text-xs"><thead><tr>
            {["Stage", "Due on", "Days late", "Consideration unpaid now", "Interest", "GST unpaid now", "Interest"].map((h, i) => <th key={i} scope="col" className={`${td} ${i >= 2 ? "text-right" : "text-left"} font-semibold`}>{h}</th>)}
          </tr></thead><tbody>
            {l.interest.rows.map((r) => <tr key={r.stage}><td className={td}>{r.stage}{r.paid_late ? " (paid late)" : ""}</td><td className={td}>{day(r.due_date)}{r.interest_from && r.interest_from !== r.due_date ? ` (interest from ${day(r.interest_from)}, the agreement date)` : ""}</td><td className={num}>{r.days}</td>
              <td className={num}>{inr(r.own_unpaid)}</td><td className={num}>{paise(r.own_interest)}</td><td className={num}>{inr(r.gst_unpaid)}</td><td className={num}>{paise(r.gst_interest)}</td></tr>)}
            {(l.interest.received ?? 0) > 0 && <><tr><td className={td} colSpan={6}>Interest accrued</td><td className={num}>{paise(l.interest.accrued ?? l.interest.total)}</td></tr>
              <tr><td className={td} colSpan={6}>Less interest already paid</td><td className={num}>−{paise(l.interest.received!)}</td></tr></>}
            <tr><td className={td} colSpan={6}>Interest on agreement value</td><td className={num}>{paise(l.interest.rows.reduce((a, r) => a + r.own_interest, 0) * (l.interest.accrued ? l.interest.total / l.interest.accrued : 1))}</td></tr>
            <tr><td className={td} colSpan={6}>Interest on GST</td><td className={num}>{paise(l.interest.total - l.interest.rows.reduce((a, r) => a + r.own_interest, 0) * (l.interest.accrued ? l.interest.total / l.interest.accrued : 1))}</td></tr>
            {(l.interest.gst_on_interest ?? 0) > 0 && <tr><td className={td} colSpan={6}>GST on interest ({l.interest.gst_on_interest_rate}% a year ÷ 365 × days late)</td><td className={num}>{paise(l.interest.gst_on_interest!)}</td></tr>}
            <tr className="font-bold"><td className={td} colSpan={6}>Total dues towards interest</td><td className={num}>{paise(l.interest.payable ?? l.interest.total)}</td></tr>
            <tr className="font-bold"><td className={td} colSpan={6}>Total payable including interest</td><td className={num}>{paise(l.total_due + (l.interest.payable ?? l.interest.total))}</td></tr>
          </tbody></table>
        </section>}
        <p className="mt-4 font-semibold">Please pay to:</p>
        <table className="mt-1 w-full border-collapse"><tbody>
          {([["Account name", l.bank.holder], ["Bank", l.bank.name], ["Account number", l.bank.account], ["IFSC", l.bank.ifsc], ["Branch", l.bank.branch]] as const).map(([k, v]) =>
            <tr key={k}><td className={`${td} w-1/3`}>{k}</td><td className={`${td} font-medium`}>{v ?? "—"}</td></tr>)}
        </tbody></table>
        <p className="mt-3">Kindly quote <b>{l.booking_code}</b> with your payment. If you have already paid, please ignore this letter and share the payment details with us.</p>
        {l.notes.length > 0 && <ul className="mt-2 list-disc pl-5 text-xs">{l.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
        <div className="mt-10"><p>For {dev.name ?? "the developer"},</p><div className="mt-10 w-56 border-t border-black pt-1"><p>{dev.signatory}</p><p className="text-xs">{dev.designation}</p></div></div>
      </article>
    </div>
  );
}
