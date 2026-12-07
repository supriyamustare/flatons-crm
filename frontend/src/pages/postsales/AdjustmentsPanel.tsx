import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Alert, Badge, Button, Modal, SelectInput, TextArea, TextInput } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage, formatDateTime } from "../../lib/api";

type Kind = "credit_note" | "debit_note" | "waiver";
type Target = "stage" | "charge" | "interest";
export interface AdjustmentItem {
  id: number; number: string; kind: Kind; kind_label: string; target: Target; what: string; stage_seq: number | null; head: string | null;
  amount: number; gst: number; waive_pct: number | null; reason: string; status: "pending" | "approved" | "rejected" | "cancelled";
  made_by: string | null; made_at: string | null; checked_by: string | null; checked_at: string | null; check_note: string | null; ledger_version: number | null;
  can_decide: boolean; can_cancel: boolean;
}
export interface Adjustments {
  ledger_status: string | null; gst_pct: number; items: AdjustmentItem[];
  stages: { seq: number; name: string; amount: number; gst: number }[];
  charges: { head: string; label: string; amount: number }[];
  head_labels: Record<string, string>; debit_stage_heads: string[]; charge_heads: string[];
  can_propose: boolean; pending: number;
}

const STATUS: Record<AdjustmentItem["status"], [string, "gold" | "neutral" | "muted" | "danger"]> = {
  pending: ["Waiting for approval", "gold"], approved: ["Approved", "neutral"], rejected: ["Rejected", "danger"], cancelled: ["Withdrawn", "muted"],
};
const num = (v: string) => Math.round(Number(v.replace(/[,₹\s]/g, "")) || 0);

export function useAdjustments(caseId: number) {
  return useQuery({ queryKey: ["adjustments", caseId], queryFn: async () => (await api.get<Adjustments>(`/post-sales/cases/${caseId}/adjustments`)).data });
}

function useAct(caseId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: unknown }) => (await api.post<Adjustments>(`/post-sales/cases/${caseId}/adjustments${path}`, body)).data,
    onSuccess: (d) => {
      qc.setQueryData(["adjustments", caseId], d);
      for (const k of ["ledger", "receipts", "post-sales"]) void qc.invalidateQueries({ queryKey: [k, caseId] });
    },
  });
}

const amountText = (a: AdjustmentItem) => a.target === "interest" ? `${a.waive_pct}% of interest` : `${a.kind === "debit_note" ? "+" : "−"}${inr(a.amount + a.gst)}${a.gst ? ` (incl. GST ${inr(a.gst)})` : ""}`;

/** Credit notes, debit notes and waivers on the Ledger tab: finance proposes, a finance approver approves. */
export function AdjustmentsPanel({ caseId }: { caseId: number }) {
  const q = useAdjustments(caseId);
  const act = useAct(caseId); const toast = useToast();
  const [adding, setAdding] = useState(false);
  const [rejecting, setRejecting] = useState<AdjustmentItem | null>(null);
  if (q.isPending || q.isError) return null;
  const d = q.data;
  if (!d.ledger_status) return null;
  return (
    <section aria-labelledby="adj-h" className="rounded-xl bg-white p-4 ring-1 ring-line">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 id="adj-h" className="font-semibold">Credit notes, debit notes and waivers {d.pending > 0 && <Badge tone="gold">{d.pending} waiting</Badge>}</h3>
          <p className="text-xs text-muted">Finance proposes; a finance approver (someone else) approves. A credit or debit note then changes the approved ledger as a new version; an interest waiver reduces the interest in demand letters.</p>
        </div>
        {d.can_propose && <Button variant="secondary" onClick={() => setAdding(true)}><Plus className="size-4" aria-hidden />New adjustment</Button>}
      </div>
      {d.ledger_status !== "approved" && <p className="mt-2 text-xs text-muted">Adjustments can be made once the ledger is approved. While it’s a draft, finance changes it directly.</p>}
      {act.isError && <div className="mt-2"><Alert>{errorMessage(act.error)}</Alert></div>}
      {d.items.length > 0 && <ul className="mt-3 divide-y divide-line text-sm" aria-label="Adjustments">
        {d.items.map((a) => (
          <li key={a.id} className="flex flex-wrap items-start justify-between gap-2 py-2.5">
            <div>
              <p><b>{a.number}</b> · {a.kind_label} · {a.what} · <b className="tabular-nums">{amountText(a)}</b></p>
              <p className="text-xs text-muted">{a.reason} — {a.made_by ?? "—"}{a.made_at ? `, ${formatDateTime(a.made_at)}` : ""}</p>
              {a.checked_by && <p className="text-xs text-muted">{a.status === "approved" ? "Approved" : "Rejected"} by {a.checked_by}{a.checked_at ? `, ${formatDateTime(a.checked_at)}` : ""}{a.check_note ? `: ${a.check_note}` : ""}{a.ledger_version ? ` · ledger version ${a.ledger_version}` : ""}</p>}
            </div>
            <span className="flex flex-wrap items-center gap-2">
              <Badge tone={STATUS[a.status][1]}>{STATUS[a.status][0]}</Badge>
              {a.can_decide && <>
                <Button loading={act.isPending} onClick={() => act.mutate({ path: `/${a.id}/approve`, body: {} }, { onSuccess: () => toast(`${a.number} approved`) })}>Approve</Button>
                <Button variant="ghost" onClick={() => setRejecting(a)}>Reject…</Button></>}
              {a.can_cancel && <Button variant="ghost" loading={act.isPending} onClick={() => act.mutate({ path: `/${a.id}/cancel` }, { onSuccess: () => toast(`${a.number} withdrawn`) })}>Withdraw</Button>}
            </span>
          </li>))}
      </ul>}
      {adding && <NewAdjustment d={d} caseId={caseId} onClose={() => setAdding(false)} />}
      {rejecting && <RejectDialog a={rejecting} caseId={caseId} onClose={() => setRejecting(null)} />}
    </section>
  );
}

function NewAdjustment({ d, caseId, onClose }: { d: Adjustments; caseId: number; onClose: () => void }) {
  const act = useAct(caseId); const toast = useToast();
  const [kind, setKind] = useState<Kind>("credit_note");
  const [target, setTarget] = useState<Target>("stage");
  const [seq, setSeq] = useState(String(d.stages[d.stages.length - 1]?.seq ?? ""));
  const [head, setHead] = useState("");
  const [amount, setAmount] = useState("");
  const [pct, setPct] = useState("100");
  const [reason, setReason] = useState("");
  const targets: [Target, string][] = kind === "waiver" ? [["interest", "Interest on a late stage"], ["charge", "A statutory or other charge"]] : [["stage", "A payment stage (agreement value + GST)"], ["charge", "A statutory or other charge"]];
  const t = targets.some(([v]) => v === target) ? target : targets[0][0];
  const heads = t === "charge" ? (kind === "debit_note" ? d.charge_heads : d.charges.map((c) => c.head)) : d.debit_stage_heads;
  const needsHead = t === "charge" || (t === "stage" && kind === "debit_note");
  const gst = t === "stage" ? Math.round(num(amount) * d.gst_pct / 100) : 0;
  const stage = d.stages.find((s) => String(s.seq) === seq);
  const ready = reason.trim().length >= 3 && (t === "interest" ? !!seq && Number(pct) > 0 && Number(pct) <= 100 : num(amount) > 0 && (!needsHead || !!head) && (t !== "stage" || !!seq));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body = { kind, target: t, reason: reason.trim(), ...(t !== "charge" ? { stage_seq: Number(seq) } : {}), ...(needsHead ? { head } : {}),
      ...(t === "interest" ? { waive_pct: Number(pct) } : { amount: num(amount) }) };
    act.mutate({ path: "", body }, { onSuccess: (r) => { toast(`${r.items[0].number} sent for approval`); onClose(); } });
  };
  return (
    <Modal title="New adjustment" onClose={onClose}>
      <form className="space-y-3" onSubmit={submit}>
        <SelectInput label="Type" value={kind} onChange={(e) => { setKind(e.target.value as Kind); setHead(""); }}>
          <option value="credit_note">Credit note (lowers what the customer owes)</option>
          <option value="debit_note">Debit note (raises it)</option>
          <option value="waiver">Waiver (interest or a charge)</option>
        </SelectInput>
        <SelectInput label="On" value={t} onChange={(e) => { setTarget(e.target.value as Target); setHead(""); }}>
          {targets.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </SelectInput>
        {t !== "charge" && <SelectInput label="Stage" value={seq} onChange={(e) => setSeq(e.target.value)}>
          {d.stages.map((s) => <option key={s.seq} value={s.seq}>{s.name} — {inr(s.amount)} + GST {inr(s.gst)}</option>)}
        </SelectInput>}
        {needsHead && <SelectInput label={t === "stage" ? "What it’s for" : "Charge"} value={head} onChange={(e) => setHead(e.target.value)}>
          <option value="">Choose…</option>
          {heads.map((h) => <option key={h} value={h}>{d.head_labels[h] ?? h}{t === "charge" && kind !== "debit_note" ? ` — ${inr(d.charges.find((c) => c.head === h)?.amount ?? 0)}` : ""}</option>)}
        </SelectInput>}
        {t === "interest"
          ? <TextInput label="Share of the interest waived (%)" type="number" min={1} max={100} value={pct} onChange={(e) => setPct(e.target.value)} />
          : <TextInput label={t === "stage" ? "Amount, excluding GST (₹)" : "Amount (₹)"} inputMode="numeric" value={amount} onChange={(e) => setAmount(e.target.value)}
              hint={t === "stage" && num(amount) > 0 ? `GST of about ${inr(gst)} at ${d.gst_pct}% moves with it${stage ? `; ${stage.name} becomes ${inr(stage.amount + (kind === "debit_note" ? 1 : -1) * num(amount))} + GST` : ""}` : undefined} />}
        <TextArea label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={500} hint="e.g. festive offer approved by management, extra covered parking, legal fee revised" />
        {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
        <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={act.isPending} disabled={!ready}>Send for approval</Button></div>
      </form>
    </Modal>
  );
}

function RejectDialog({ a, caseId, onClose }: { a: AdjustmentItem; caseId: number; onClose: () => void }) {
  const act = useAct(caseId); const toast = useToast();
  const [note, setNote] = useState("");
  return (
    <Modal title={`Reject ${a.number}`} onClose={onClose}>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); act.mutate({ path: `/${a.id}/reject`, body: { note: note.trim() } }, { onSuccess: () => { toast(`${a.number} rejected`); onClose(); } }); }}>
        <TextArea label="Why?" value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={300} autoFocus />
        {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
        <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={act.isPending} disabled={note.trim().length < 3}>Reject</Button></div>
      </form>
    </Modal>
  );
}
