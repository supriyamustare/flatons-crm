import { useParams } from "react-router";
import { Printer } from "lucide-react";
import { ErrorState } from "../../components/ui";
import { inr, useLedger } from "../../hooks/useLedger";
import type { ChargeHead } from "../../hooks/useLedger";
import { MODE_LABELS, statusLabel, useReceipts } from "../../hooks/useReceipts";
import { useCase } from "../../hooks/usePostSales";
import { useAdjustments } from "./AdjustmentsPanel";
import { errorMessage } from "../../lib/api";

/** Paid by the customer straight to the government (or settled at the agreement), so not part of the statement. */
export const NOT_ON_STATEMENT: ChargeHead[] = ["stamp_duty", "legal"];

/** Statement of account: charges, each stage paid and outstanding, every receipt. Print or save as PDF.
 *  Stamp duty and legal charges are left out of every figure. */
export function StatementPage() {
  const id = Number(useParams().caseId);
  const c = useCase(id); const l = useLedger(id, true); const r = useReceipts(id); const adj = useAdjustments(id);
  if (c.isPending || l.isPending || r.isPending) return <p className="p-8 text-muted">Preparing the statement…</p>;
  const err = c.error ?? l.error ?? r.error;
  if (err) return <div className="p-8"><ErrorState message={errorMessage(err, "Couldn’t load the statement.")} onRetry={() => { void c.refetch(); void l.refetch(); void r.refetch(); }} /></div>;
  if (!l.data!.exists) return <p className="p-8 text-muted">There’s no ledger for this case yet.</p>;
  const k = c.data!; const led = l.data!; const rec = r.data!; const b = rec.balances!;
  const left = rec.other_charges.filter((h) => NOT_ON_STATEMENT.includes(h.head));
  const less = (key: "total" | "outstanding") => left.reduce((a, h) => a + h[key], 0);
  const totalPayable = led.totals!.total_payable - less("total");
  const otherCharges = rec.other_charges.filter((h) => !NOT_ON_STATEMENT.includes(h.head));
  const td = "border border-neutral-300 px-2 py-1"; const num = `${td} text-right tabular-nums whitespace-nowrap`;
  const date = new Date().toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric", timeZone: "Asia/Kolkata" });
  return (
    <div className="min-h-screen bg-neutral-100 py-6 print:bg-white print:py-0">
      <div className="mx-auto mb-4 flex max-w-3xl justify-end px-4 print:hidden">
        <button type="button" onClick={() => window.print()} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-forest-900 px-4 text-sm font-medium text-white"><Printer className="size-4" aria-hidden />Print</button>
      </div>
      <article aria-label="Statement of account" className="mx-auto max-w-3xl bg-white p-8 text-[13px] text-black shadow print:max-w-none print:p-0 print:shadow-none">
        <h1 className="text-center text-lg font-bold">STATEMENT OF ACCOUNT</h1>
        <p className="mt-1 text-center text-xs">as on {date}</p>
        <table className="mt-4 w-full border-collapse"><tbody>
          <tr><td className={`${td} w-1/3`}>Customer</td><td className={`${td} font-semibold`}>{k.customer}</td></tr>
          <tr><td className={td}>Project / unit</td><td className={td}>{k.project}, unit {k.unit_no}</td></tr>
          <tr><td className={td}>Booking / case</td><td className={td}>{k.booking_code} (booked {k.booking_date}) · {k.case_code}</td></tr>
          <tr><td className={td}>Funding</td><td className={td}>{led.loan_sanctioned ? `Loan ${inr(led.loan_sanctioned)} from ${led.lender ?? "—"}; own contribution ${inr(Math.max(0, totalPayable - led.loan_sanctioned))}` : "Own funds"}</td></tr>
        </tbody></table>
        <h2 className="mt-5 font-bold">Summary</h2>
        <table className="mt-1 w-full border-collapse"><tbody>
          {([["Total payable", totalPayable], ["Received", b.received], ["Total outstanding", Math.max(0, b.total_outstanding - less("outstanding"))], ["Currently demanded", b.currently_demanded],
            ["Overdue", b.overdue], ["Advance (not yet matched)", b.unapplied], ["Other charges outstanding", Math.max(0, b.other_charges - less("outstanding"))]] as const).map(([lbl, n]) => (
            <tr key={lbl}><td className={td}>{lbl}</td><td className={num}>{inr(n)}</td></tr>))}
        </tbody></table>
        <h2 className="mt-5 font-bold">Payment schedule</h2>
        <table className="mt-1 w-full border-collapse">
          <thead><tr className="bg-neutral-100">{["Stage", "Due", "Amount incl. GST", "Paid", "Outstanding"].map((h) => <th key={h} className={`${td} text-left`}>{h}</th>)}</tr></thead>
          <tbody>{rec.stages.map((s) => <tr key={s.seq}><td className={td}>{s.name}</td><td className={td}>{s.due}</td><td className={num}>{inr(s.total)}</td><td className={num}>{inr(s.paid)}</td><td className={num}>{inr(s.outstanding)}</td></tr>)}
            <tr className="font-bold"><td className={td} colSpan={2}>Total</td><td className={num}>{inr(rec.stages.reduce((a, s) => a + s.total, 0))}</td>
              <td className={num}>{inr(rec.stages.reduce((a, s) => a + s.paid, 0))}</td><td className={num}>{inr(rec.stages.reduce((a, s) => a + s.outstanding, 0))}</td></tr></tbody>
        </table>
        {otherCharges.length > 0 && (<>
          <h2 className="mt-5 font-bold">Other charges (outside the payment plan)</h2>
          <table className="mt-1 w-full border-collapse"><tbody>{otherCharges.map((h) => <tr key={h.head}><td className={td}>{h.label}</td><td className={num}>{inr(h.total)}</td><td className={num}>paid {inr(h.paid)}</td><td className={num}>due {inr(h.outstanding)}</td></tr>)}</tbody></table>
        </>)}
        <h2 className="mt-5 font-bold">Receipts</h2>
        <table className="mt-1 w-full border-collapse">
          <thead><tr className="bg-neutral-100">{["Receipt", "Date", "Mode / reference", "Amount", "Status"].map((h) => <th key={h} className={`${td} text-left`}>{h}</th>)}</tr></thead>
          <tbody>{[...rec.receipts].reverse().map((x) => (
            <tr key={x.id}><td className={td}>{x.receipt_no}</td><td className={td}>{x.received_on}</td><td className={td}>{MODE_LABELS[x.mode]}{x.reference ? ` ${x.reference}` : ""}{x.source === "loan" ? " (loan)" : x.source === "tds" ? " (TDS, Form 26QB)" : x.source === "gst" ? " (GST)" : ""}</td>
              <td className={num}>{inr(x.amount)}</td><td className={td}>{statusLabel(x)}{x.void_reason ? `: ${x.void_reason}` : ""}</td></tr>))}</tbody>
        </table>
        {(() => {
          const done = (adj.data?.items ?? []).filter((x) => x.status === "approved");
          return done.length > 0 && <>
            <h2 className="mt-5 font-bold">Credit notes, debit notes and waivers</h2>
            <table className="mt-1 w-full border-collapse"><thead><tr>{["Reference", "Date", "Type", "On", "Reason", "Amount"].map((h) => <th key={h} className={`${td} text-left font-semibold`}>{h}</th>)}</tr></thead>
              <tbody>{done.map((x) => (
                <tr key={x.id}><td className={td}>{x.number}</td><td className={td}>{x.checked_at ? new Date(x.checked_at).toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata" }) : ""}</td>
                  <td className={td}>{x.kind_label}</td><td className={td}>{x.what}</td><td className={td}>{x.reason}</td>
                  <td className={num}>{x.target === "interest" ? `${x.waive_pct}% of interest` : `${x.kind === "debit_note" ? "+" : "−"} ${inr(x.amount + x.gst)}`}</td></tr>))}</tbody></table>
            <p className="mt-1 text-[11px] text-neutral-600">Credit and debit notes are already included in the charges and payment schedule above.</p>
          </>;
        })()}
        <p className="mt-6 text-[11px] text-neutral-600">Stamp duty and legal charges are not included: they are paid directly at registration. Only confirmed receipts count as received. Receipts waiting for confirmation, bounced or reversed are listed for reference. This statement is computer-generated.</p>
      </article>
    </div>
  );
}
