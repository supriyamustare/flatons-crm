import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Plus, Trash2 } from "lucide-react";
import { Alert, Badge, Button, Modal, SelectInput, TextArea, TextInput } from "../../components/ui";
import type { BadgeTone } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { api, errorMessage, formatDateTime } from "../../lib/api";

type Status = "submitted" | "verified" | "approved" | "applied" | "rejected" | "withdrawn";
export interface ChangeItem {
  id: number; number: string; kind: string; kind_label: string; auto: boolean; legal: boolean; old_value: string | null; new_value: string; reason: string | null;
  channel: "staff" | "portal"; raised_by: string; created_at: string; status: Status; status_label: string; verified_by: string | null; verified_at: string | null;
  decided_by: string | null; decided_at: string | null; decision_note: string | null; effective_date: string | null; applied_by: string | null; applied_at: string | null;
  applied_note: string | null; documents: { id: string; name: string; by: string; at: string }[]; history: { at: string; by: string; action: string; note: string | null }[];
  can_upload: boolean; can_remove_docs: boolean; can_verify: boolean; can_decide: boolean; decide_blocker: string | null; can_reject: boolean; can_apply: boolean; can_withdraw: boolean;
}
interface ChangeState { items: ChangeItem[]; kinds: { key: string; label: string; auto: boolean; legal: boolean }[]; can_raise: boolean; open: number; today: string }

const TONE: Record<Status, BadgeTone> = { submitted: "gold", verified: "gold", approved: "solid", applied: "neutral", rejected: "danger", withdrawn: "muted" };
const NEXT: Partial<Record<Status, string>> = {
  submitted: "Next: attach the supporting documents and verify",
  verified: "Next: a CRM manager or admin approves, with an effective date",
};
const fdate = (d: string | null) => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");

export const CHANGE_REQUEST_VIEWERS = ["admin", "crm_manager", "postsales_exec", "legal", "management", "auditor"];

function useAct(caseId: number) {
  const qc = useQueryClient(); const toast = useToast();
  return useMutation({
    mutationFn: async ({ method = "post", path, body, done }: { method?: "post" | "delete"; path: string; body?: unknown; done: string }) => {
      const url = `/post-sales/cases/${caseId}/change-requests${path}`;
      const d = method === "delete" ? (await api.delete<ChangeState>(url)).data : (await api.post<ChangeState>(url, body)).data;
      return { d, done };
    },
    onSuccess: ({ d, done }) => { qc.setQueryData(["change-requests", caseId], d); void qc.invalidateQueries({ queryKey: ["case", caseId] }); toast(done); },
  });
}

function RaiseDialog({ caseId, s, onClose }: { caseId: number; s: ChangeState; onClose: () => void }) {
  const act = useAct(caseId);
  const [kind, setKind] = useState("mobile"); const [value, setValue] = useState(""); const [reason, setReason] = useState("");
  const k = s.kinds.find((x) => x.key === kind)!;
  const submit = (e: FormEvent) => { e.preventDefault(); act.mutate({ path: "", body: { kind, new_value: value, reason: reason || null }, done: "Change request raised" }, { onSuccess: onClose }); };
  return (
    <Modal title="Raise a change request" onClose={onClose}>
      <form onSubmit={submit} className="space-y-3">
        {act.isError && <Alert>{errorMessage(act.error, "Couldn’t raise the request.")}</Alert>}
        <SelectInput label="What should change?" value={kind} onChange={(e) => setKind(e.target.value)}>{s.kinds.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</SelectInput>
        <p className="text-xs text-muted">{k.auto ? "Once approved, the customer’s record is updated on the effective date." : k.legal
          ? "This follows the legal and contractual process (for example a supplementary agreement or deed). It never changes the executed agreement by itself; record what was done when it’s complete."
          : "Once approved, carry it out and record what was done."}</p>
        {k.auto && kind !== "correspondence_address"
          ? <TextInput label="New value" value={value} onChange={(e) => setValue(e.target.value)} inputMode={kind === "mobile" ? "tel" : "email"} required />
          : <TextArea label={k.auto ? "New address" : "What is requested"} value={value} onChange={(e) => setValue(e.target.value)} rows={3} maxLength={2000} required />}
        <TextArea label="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={1000} />
        <div className="flex justify-end gap-2"><Button variant="secondary" type="button" onClick={onClose}>Cancel</Button><Button type="submit" loading={act.isPending} disabled={value.trim().length < 2}>Raise request</Button></div>
      </form>
    </Modal>
  );
}

type Dialog = { kind: "verify" | "approve" | "reject" | "apply" | "withdraw"; item: ChangeItem };
const DIALOG: Record<Dialog["kind"], { title: string; cta: string; done: string; needNote: boolean; label: string }> = {
  verify: { title: "Verify", cta: "Mark verified", done: "Verified", needNote: false, label: "What did you check? (optional)" },
  approve: { title: "Approve", cta: "Approve", done: "Approved", needNote: false, label: "Note (optional)" },
  reject: { title: "Reject", cta: "Reject", done: "Rejected", needNote: true, label: "Why is it rejected?" },
  apply: { title: "Mark as done", cta: "Mark as done", done: "Completed", needNote: true, label: "What was done (document, number, date)" },
  withdraw: { title: "Withdraw", cta: "Withdraw", done: "Withdrawn", needNote: true, label: "Why is it withdrawn?" },
};

function ActionDialog({ caseId, d, today, onClose }: { caseId: number; d: Dialog; today: string; onClose: () => void }) {
  const act = useAct(caseId); const cfg = DIALOG[d.kind];
  const [note, setNote] = useState(""); const [eff, setEff] = useState(today);
  const needNote = cfg.needNote && !(d.kind === "apply" && d.item.auto);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body = d.kind === "approve" ? { effective_date: eff, note: note || null } : { note: note || null };
    act.mutate({ path: `/${d.item.id}/${d.kind}`, body, done: `${d.item.number}: ${cfg.done.toLowerCase()}` }, { onSuccess: onClose });
  };
  return (
    <Modal title={`${cfg.title} ${d.item.number}`} onClose={onClose}>
      <form onSubmit={submit} className="space-y-3">
        {act.isError && <Alert>{errorMessage(act.error, "That didn’t work.")}</Alert>}
        <p className="text-sm"><span className="font-medium">{d.item.kind_label}:</span> {d.item.new_value}</p>
        {d.kind === "approve" && <>
          <TextInput label="Effective date" type="date" value={eff} onChange={(e) => setEff(e.target.value)} required />
          {d.item.auto && <p className="text-xs text-muted">{eff <= today ? "The customer’s record is updated as soon as you approve." : "The customer’s record is updated automatically on this date."}</p>}
        </>}
        {d.kind === "apply" && d.item.auto
          ? <p className="text-sm">The customer’s record will be updated now.</p>
          : <TextArea label={cfg.label} value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={1000} required={needNote} />}
        <div className="flex justify-end gap-2"><Button variant="secondary" type="button" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant={d.kind === "reject" || d.kind === "withdraw" ? "danger" : "primary"} loading={act.isPending} disabled={needNote && note.trim().length < 3}>{cfg.cta}</Button></div>
      </form>
    </Modal>
  );
}

function Upload({ caseId, item }: { caseId: number; item: ChangeItem }) {
  const qc = useQueryClient(); const toast = useToast();
  const up = useMutation({
    mutationFn: async (file: File) => { const f = new FormData(); f.append("file", file); return (await api.post<ChangeState>(`/post-sales/cases/${caseId}/change-requests/${item.id}/documents`, f)).data; },
    onSuccess: (d) => { qc.setQueryData(["change-requests", caseId], d); toast("Document attached"); },
  });
  return (
    <div>
      <label className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 rounded-lg bg-white px-3 text-sm ring-1 ring-line hover:bg-forest-50">
        <Plus className="size-4" aria-hidden />{up.isPending ? "Uploading…" : "Attach document"}
        <input type="file" accept=".pdf,.jpg,.jpeg,.png" className="sr-only" aria-label={`Supporting document for ${item.number}`}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) up.mutate(f); e.target.value = ""; }} />
      </label>
      {up.isError && <p className="mt-1 text-xs text-danger">{errorMessage(up.error, "Upload failed.")}</p>}
    </div>
  );
}

function Item({ caseId, item, onAction }: { caseId: number; item: ChangeItem; onAction: (d: Dialog) => void }) {
  const act = useAct(caseId);
  const base = `/api/post-sales/cases/${caseId}/change-requests/${item.id}/documents`;
  return (
    <li aria-label={item.number} className="rounded-xl bg-white p-4 ring-1 ring-line">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-semibold">{item.number} · {item.kind_label} {item.legal && <span className="text-xs font-normal text-muted">(legal process)</span>}</p>
          <p className="text-xs text-muted">Raised {formatDateTime(item.created_at)} by {item.raised_by}{item.channel === "portal" ? " on the portal" : ""}</p>
        </div>
        <Badge tone={TONE[item.status]}>{item.status_label}</Badge>
      </div>
      <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
        {item.auto && <div><dt className="text-xs text-muted">{item.status === "applied" ? "Was" : "Now"}</dt><dd className="whitespace-pre-wrap">{item.old_value ?? "—"}</dd></div>}
        <div><dt className="text-xs text-muted">{item.auto ? "Change to" : "Requested"}</dt><dd className="whitespace-pre-wrap font-medium">{item.new_value}</dd></div>
        {item.reason && <div><dt className="text-xs text-muted">Reason</dt><dd>{item.reason}</dd></div>}
        {item.effective_date && <div><dt className="text-xs text-muted">Effective date</dt><dd>{fdate(item.effective_date)}</dd></div>}
        {item.decision_note && <div><dt className="text-xs text-muted">{item.status === "rejected" ? "Rejected because" : "Approver’s note"}</dt><dd>{item.decision_note}</dd></div>}
        {item.applied_note && <div><dt className="text-xs text-muted">Done</dt><dd>{item.applied_note}</dd></div>}
      </dl>
      <div className="mt-3">
        <p className="text-xs font-medium text-muted">Supporting documents</p>
        {item.documents.length === 0 ? <p className="text-sm text-muted">None yet.</p> : (
          <ul className="mt-1 space-y-1 text-sm">{item.documents.map((d) => (
            <li key={d.id} className="flex items-center gap-2">
              <FileText className="size-4 text-muted" aria-hidden /><a href={`${base}/${d.id}`} target="_blank" rel="noopener" className="text-forest-700 hover:underline">{d.name}</a>
              <span className="text-xs text-muted">{d.by}</span>
              {item.can_remove_docs && <button type="button" aria-label={`Remove ${d.name}`} onClick={() => act.mutate({ method: "delete", path: `/${item.id}/documents/${d.id}`, done: "Document removed" })}
                className="rounded p-1 text-muted hover:text-danger"><Trash2 className="size-4" aria-hidden /></button>}
            </li>))}</ul>)}
      </div>
      {NEXT[item.status] && <p className="mt-3 text-xs text-muted">{item.status === "verified" && item.decide_blocker && item.can_reject ? item.decide_blocker : NEXT[item.status]}{item.status === "submitted" && item.documents.length === 0 ? " (no documents yet)" : ""}</p>}
      {item.status === "approved" && !item.can_apply && item.effective_date && <p className="mt-3 text-xs text-muted">{item.auto ? `Updated automatically on ${fdate(item.effective_date)}.` : `Can be completed from ${fdate(item.effective_date)}.`}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        {item.can_upload && <Upload caseId={caseId} item={item} />}
        {item.can_verify && <Button variant="secondary" onClick={() => onAction({ kind: "verify", item })}>Verify</Button>}
        {item.can_decide && <Button onClick={() => onAction({ kind: "approve", item })}>Approve</Button>}
        {item.can_reject && <Button variant="secondary" onClick={() => onAction({ kind: "reject", item })}>Reject</Button>}
        {item.can_apply && <Button onClick={() => onAction({ kind: "apply", item })}>{item.auto ? "Update the record now" : "Mark as done"}</Button>}
        {item.can_withdraw && <Button variant="secondary" onClick={() => onAction({ kind: "withdraw", item })}>Withdraw</Button>}
      </div>
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer text-xs text-forest-800">History ({item.history.length})</summary>
        <ol className="mt-2 space-y-1 border-l border-line pl-3 text-xs">{item.history.map((h, i) => (
          <li key={i}><span className="font-medium capitalize">{h.action}</span> · {h.by} · {formatDateTime(h.at)}{h.note ? <span className="block text-muted">{h.note}</span> : null}</li>))}</ol>
      </details>
    </li>
  );
}

/** Customer change requests: contact details, co-applicants, ownership, nominee, unit, payment plan and corrections. */
export function ChangeRequestsTab({ caseId }: { caseId: number }) {
  const q = useQuery({ queryKey: ["change-requests", caseId], queryFn: async () => (await api.get<ChangeState>(`/post-sales/cases/${caseId}/change-requests`)).data });
  const [raising, setRaising] = useState(false); const [dlg, setDlg] = useState<Dialog | null>(null);
  if (q.isPending) return <div className="h-40 animate-pulse rounded-xl bg-white" />;
  if (q.isError) return <Alert>{errorMessage(q.error, "Couldn’t load the change requests.")}</Alert>;
  const s = q.data;
  return (
    <section aria-label="Change requests" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-sm text-muted">Every change after booking: documents, verification, approval by someone else, an effective date and history. Contact details update the customer’s record on the effective date; everything else follows the legal process and is marked done.</p>
        {s.can_raise && <Button onClick={() => setRaising(true)}><Plus className="size-4" aria-hidden />Raise change request</Button>}
      </div>
      {s.items.length === 0 ? <p className="rounded-xl bg-white p-6 text-center text-sm text-muted ring-1 ring-line">No change requests yet.</p>
        : <ul className="space-y-3">{s.items.map((i) => <Item key={i.id} caseId={caseId} item={i} onAction={setDlg} />)}</ul>}
      {raising && <RaiseDialog caseId={caseId} s={s} onClose={() => setRaising(false)} />}
      {dlg && <ActionDialog caseId={caseId} d={dlg} today={s.today} onClose={() => setDlg(null)} />}
    </section>
  );
}
