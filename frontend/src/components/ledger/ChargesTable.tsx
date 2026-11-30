import { AGREEMENT, OTHER, STATUTORY, inr } from "../../hooks/useLedger";
import type { Charge, ChargeHead } from "../../hooks/useLedger";

/** Each charge with what's been paid (confirmed receipts) and the balance. Stage payments are deducted from the
 *  agreement cost (base price first, then other agreement items), GST only after; stamp duty, registration and the
 *  rest take the payments matched to them. */
export function ChargesTable({ charges, gstPct }: { charges: Charge[]; gstPct?: number }) {
  const groups: [string, ChargeHead[]][] = [["Agreement value", AGREEMENT], [gstPct !== undefined ? `GST (${gstPct}%)` : "GST", ["gst"]], ["Statutory", STATUTORY], ["Other charges", OTHER]];
  const sum = (rows: Charge[], k: "amount" | "paid" | "balance") => rows.reduce((a, c) => a + (k === "amount" ? c.amount : (c[k] ?? (k === "balance" ? c.amount : 0))), 0);
  const num = "px-3 py-1.5 text-right tabular-nums";
  return (
    <table className="w-full min-w-[480px] text-sm">
      <caption className="sr-only">Charges</caption>
      <thead className="text-xs text-muted"><tr><th scope="col" className="px-3 py-1.5 text-left font-normal">Charge</th>
        {["Amount", "Paid", "Balance"].map((h) => <th key={h} scope="col" className="px-3 py-1.5 text-right font-normal">{h}</th>)}</tr></thead>
      {groups.map(([label, heads]) => {
        const rows = charges.filter((c) => heads.includes(c.head));
        if (!rows.length) return null;
        return (
          <tbody key={label} aria-label={label}>
            <tr><th colSpan={4} scope="rowgroup" className="bg-paper px-3 py-1.5 text-left text-xs font-semibold text-muted">{label}</th></tr>
            {rows.map((c, i) => <tr key={c.id ?? i} className="border-t border-line"><td className="px-3 py-1.5">{c.label}</td><td className={num}>{inr(c.amount)}</td>
              <td className={num}>{inr(c.paid ?? 0)}</td><td className={num}>{inr(c.balance ?? c.amount)}</td></tr>)}
            {rows.length > 1 && <tr className="border-t border-line font-medium"><td className="px-3 py-1.5">Total {label.startsWith("GST") ? "GST" : label.toLowerCase()}</td>
              <td className={num}>{inr(sum(rows, "amount"))}</td><td className={num}>{inr(sum(rows, "paid"))}</td><td className={num}>{inr(sum(rows, "balance"))}</td></tr>}
          </tbody>
        );
      })}
      <tfoot><tr className="border-t-2 border-ink font-semibold"><td className="px-3 py-2">Total payable</td><td className="px-3 py-2 text-right tabular-nums">{inr(sum(charges, "amount"))}</td>
        <td className="px-3 py-2 text-right tabular-nums">{inr(sum(charges, "paid"))}</td><td className="px-3 py-2 text-right tabular-nums">{inr(sum(charges, "balance"))}</td></tr></tfoot>
    </table>
  );
}
