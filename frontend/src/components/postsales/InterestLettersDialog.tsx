import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Mail } from "lucide-react";
import { Alert, Button, ErrorState, Modal, Spinner } from "../ui";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";

interface LetterRow { case_id: number; customer: string; project: string; unit: string | null; demand_id: number; demand_no: string; stage: string; interest: number }
interface Preview { as_of: string; rows: LetterRow[]; total: number }

const fdate = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });

/** Update every customer's latest demand letter with the interest on delayed payment till today (and email it). */
export function InterestLettersDialog({ onClose }: { onClose: () => void }) {
  const q = useQuery({ queryKey: ["interest-letters"], queryFn: async () => (await api.get<Preview>("/collections/interest-letters")).data });
  const [email, setEmail] = useState(false);
  const run = useMutation({
    mutationFn: async () => (await api.post<{ queued: number; message: string }>("/collections/interest-letters", { email })).data,
  });
  const rows = q.data?.rows ?? [];
  return (
    <Modal title="Update demand letters with today’s interest" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <p className="text-muted">Every sent demand letter with interest on delayed payment due is filled again as of today: (A) all unpaid dues, and (C) interest on the agreement value, on GST and GST on interest @18%. Each letter charges interest on everything unpaid on it, counted from the date printed on it. The letters sent before stay as they were.</p>
        {q.isPending && <Spinner />}
        {q.isError && <ErrorState message={errorMessage(q.error, "Couldn’t load the list.")} onRetry={() => void q.refetch()} />}
        {q.data && rows.length === 0 && <p className="rounded-lg bg-paper p-3">No customer has interest due today.</p>}
        {rows.length > 0 && <div className="max-h-72 overflow-auto rounded-lg ring-1 ring-line">
          <table className="w-full text-xs" aria-label="Letters to update">
            <thead className="sticky top-0 bg-paper text-left"><tr><th className="px-2 py-1.5">Customer</th><th className="px-2 py-1.5">Unit</th><th className="px-2 py-1.5">Demand</th><th className="px-2 py-1.5 text-right">Interest till {fdate(q.data!.as_of)}</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.demand_id} className="border-t border-line"><td className="px-2 py-1.5">{r.customer}</td><td className="px-2 py-1.5">{r.project} {r.unit ?? ""}</td><td className="px-2 py-1.5">{r.demand_no} · {r.stage}</td><td className="px-2 py-1.5 text-right tabular-nums">{inr(r.interest)}</td></tr>)}</tbody>
            <tfoot><tr className="border-t border-line font-semibold"><td className="px-2 py-1.5" colSpan={3}>{rows.length} customer(s)</td><td className="px-2 py-1.5 text-right tabular-nums">{inr(q.data!.total)}</td></tr></tfoot>
          </table>
        </div>}
        {rows.length > 0 && !run.data && <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5 size-4" checked={email} onChange={(e) => setEmail(e.target.checked)} />
          <span>Also email each customer their updated letter (PDF). Leave unticked to check the letters first; you can email one at a time from the demand’s Letter.</span></label>}
        {run.isError && <Alert>{errorMessage(run.error, "Couldn’t start the update.")}</Alert>}
        {run.data && <Alert tone="success">{run.data.message}</Alert>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{run.data ? "Close" : "Cancel"}</Button>
          {rows.length > 0 && !run.data && <Button loading={run.isPending} onClick={() => { if (!email || window.confirm(`Email the updated letter to ${rows.length} customer(s)?`)) run.mutate(); }}>
            {email && <Mail className="size-4" aria-hidden />}{email ? `Update and email ${rows.length} letter(s)` : `Update ${rows.length} letter(s)`}</Button>}
        </div>
      </div>
    </Modal>
  );
}
