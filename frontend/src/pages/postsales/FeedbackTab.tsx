import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Alert, Badge, Button, Modal, SelectInput, TextArea, TextInput } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { api, errorMessage, formatDateTime } from "../../lib/api";

export interface FeedbackItem {
  id: number; number: string; event: string; event_label: string; ref: string; about: string; department: string; department_label: string;
  requested_at: string; requested_by: string; rating: number | null; comments: string | null; unresolved: boolean | null; unresolved_detail: string | null;
  responded_at: string | null; response_channel: string | null; recorded_by: string | null; repeat_complaints: number | null; negative: boolean;
  review_status: "open" | "action" | "closed" | null; review_owner: string | null; review_owner_id: number | null; review_due: string | null; review_overdue: boolean;
  corrective_action: string | null; action_owner: string | null; action_due: string | null; closed_at: string | null; closed_by: string | null; closure_note: string | null;
  history: { at: string; by: string; action: string; note: string | null }[];
  can_record: boolean; can_act: boolean; can_close: boolean; can_reassign: boolean;
}
interface FeedbackState { items: FeedbackItem[]; events: { key: string; label: string }[]; departments: { key: string; label: string }[]; can_request: boolean; staff: { id: number; name: string; role: string }[]; today: string }

export const FEEDBACK_VIEWERS = ["admin", "crm_manager", "postsales_exec", "after_sales", "service", "legal", "management", "auditor"];
const fdate = (d: string | null) => (d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const REVIEW: Record<string, string> = { open: "Review open", action: "Corrective action in progress", closed: "Review closed" };

function useAct(caseId: number) {
  const qc = useQueryClient(); const toast = useToast();
  return useMutation({
    mutationFn: async ({ path, body, done }: { path: string; body: unknown; done: string }) => ({ d: (await api.post<FeedbackState>(`/post-sales/cases/${caseId}/feedback${path}`, body)).data, done }),
    onSuccess: ({ d, done }) => { qc.setQueryData(["feedback", caseId], d); toast(done); },
  });
}

type Dlg = { kind: "ask" } | { kind: "record" | "action" | "close" | "owner"; item: FeedbackItem };

function Dialog({ caseId, s, d, onClose }: { caseId: number; s: FeedbackState; d: Dlg; onClose: () => void }) {
  const act = useAct(caseId);
  const [f, setF] = useState<Record<string, string>>({ event: "other", department: "crm", about: "", rating: "", channel: "phone", comments: "", unresolved: "", detail: "",
    action: "", owner: String(s.staff[0]?.id ?? ""), due: s.today, note: "" });
  const set = (k: string) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  const item = d.kind === "ask" ? null : d.item;
  const title = { ask: "Ask for feedback", record: `Record the answer to ${item?.number}`, action: `Corrective action for ${item?.number}`, close: `Close the review of ${item?.number}`, owner: `Reassign the review of ${item?.number}` }[d.kind];
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const go = (path: string, body: unknown, msg: string) => act.mutate({ path, body, done: msg }, { onSuccess: onClose });
    if (d.kind === "ask") go("", { event: f.event, department: f.department, about: f.about }, "Feedback requested");
    else if (d.kind === "record") go(`/${d.item.id}/response`, { rating: Number(f.rating), comments: f.comments || null, unresolved: f.unresolved === "yes", unresolved_detail: f.unresolved === "yes" ? f.detail : null, channel: f.channel }, "Answer recorded");
    else if (d.kind === "action") go(`/${d.item.id}/action`, { corrective_action: f.action, action_owner_id: Number(f.owner), action_due: f.due }, "Corrective action recorded");
    else if (d.kind === "close") go(`/${d.item.id}/close`, { note: f.note }, "Review closed");
    else go(`/${d.item.id}/owner`, { owner_id: Number(f.owner) }, "Review reassigned");
  };
  const ok = { ask: f.about.trim().length >= 3, record: !!f.rating && (f.unresolved !== "yes" || f.detail.trim().length >= 3), action: f.action.trim().length >= 5 && !!f.owner && !!f.due, close: f.note.trim().length >= 5, owner: !!f.owner }[d.kind];
  return (
    <Modal title={title} onClose={onClose}>
      <form onSubmit={submit} className="space-y-3">
        {act.isError && <Alert>{errorMessage(act.error, "That didn’t work.")}</Alert>}
        {d.kind === "ask" && <>
          <SelectInput label="After" value={f.event} onChange={set("event")}>{s.events.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</SelectInput>
          <SelectInput label="Department" value={f.department} onChange={set("department")}>{s.departments.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</SelectInput>
          <TextInput label="What we ask about (the customer sees this)" placeholder="e.g. site visit on 12 Dec" value={f.about} onChange={set("about")} maxLength={300} required />
          <p className="text-xs text-muted">The customer is asked by email/SMS (once the template is approved under Communications) and under My Feedback on the portal.</p>
        </>}
        {d.kind === "record" && <>
          <SelectInput label="Rating" value={f.rating} onChange={set("rating")} required><option value="">Choose…</option>{[5, 4, 3, 2, 1].map((n) => <option key={n} value={n}>{n} / 5</option>)}</SelectInput>
          <SelectInput label="How the customer told us" value={f.channel} onChange={set("channel")}><option value="phone">Phone</option><option value="visit">In person</option><option value="email">Email</option></SelectInput>
          <TextArea label="Comments (optional)" value={f.comments} onChange={set("comments")} rows={2} maxLength={2000} />
          <SelectInput label="Anything still unresolved?" value={f.unresolved} onChange={set("unresolved")}><option value="">No</option><option value="yes">Yes</option></SelectInput>
          {f.unresolved === "yes" && <TextArea label="What is still unresolved" value={f.detail} onChange={set("detail")} rows={2} maxLength={2000} required />}
          <p className="text-xs text-muted">A rating of 1–2, or anything unresolved, opens a review.</p>
        </>}
        {d.kind === "action" && <>
          <TextArea label="Corrective action" value={f.action} onChange={set("action")} rows={3} maxLength={2000} required />
          <SelectInput label="Owner of the action" value={f.owner} onChange={set("owner")}>{s.staff.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</SelectInput>
          <TextInput label="Due by" type="date" value={f.due} min={s.today} onChange={set("due")} required />
        </>}
        {d.kind === "close" && <TextArea label="What was done and how it was confirmed" value={f.note} onChange={set("note")} rows={3} maxLength={2000} required />}
        {d.kind === "owner" && <SelectInput label="Review owner" value={f.owner} onChange={set("owner")}>{s.staff.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</SelectInput>}
        <div className="flex justify-end gap-2"><Button variant="secondary" type="button" onClick={onClose}>Cancel</Button><Button type="submit" loading={act.isPending} disabled={!ok}>Save</Button></div>
      </form>
    </Modal>
  );
}

function Item({ item, onAction }: { item: FeedbackItem; onAction: (d: Dlg) => void }) {
  return (
    <li aria-label={item.number} className={`rounded-xl bg-white p-4 ring-1 ${item.negative ? "ring-danger/40" : "ring-line"}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-semibold">{item.number} · {item.event_label} <span className="text-sm font-normal text-muted">({item.ref})</span></p>
          <p className="text-xs text-muted">{item.department_label} · asked {formatDateTime(item.requested_at)}{item.requested_by !== "Automatic" ? ` by ${item.requested_by}` : " automatically"}</p>
        </div>
        {item.responded_at
          ? <Badge tone={item.negative ? "danger" : "solid"}>{item.rating}/5{item.unresolved ? " · unresolved" : ""}</Badge>
          : <Badge tone="muted">Waiting for the customer</Badge>}
      </div>
      {item.responded_at && <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
        {item.comments && <div><dt className="text-xs text-muted">Comments</dt><dd>{item.comments}</dd></div>}
        {item.unresolved && <div><dt className="text-xs text-muted">Still unresolved</dt><dd>{item.unresolved_detail}</dd></div>}
        <div><dt className="text-xs text-muted">Answered</dt><dd>{formatDateTime(item.responded_at)} via {item.response_channel}{item.recorded_by ? ` (recorded by ${item.recorded_by})` : ""}</dd></div>
        {(item.repeat_complaints ?? 0) > 0 && <div><dt className="text-xs text-muted">Other complaints in the last 6 months</dt><dd>{item.repeat_complaints}</dd></div>}
      </dl>}
      {item.review_status && (
        <section aria-label={`Review of ${item.number}`} className="mt-3 rounded-lg bg-paper p-3 text-sm">
          <p className="font-medium">{REVIEW[item.review_status]}{item.review_overdue && <span className="ml-2 text-danger">Overdue</span>}</p>
          <p className="text-xs text-muted">Owner {item.review_owner ?? "—"} · review by {fdate(item.review_due)}</p>
          {item.corrective_action && <p className="mt-2"><span className="text-xs text-muted">Corrective action: </span>{item.corrective_action}<span className="block text-xs text-muted">{item.action_owner} · by {fdate(item.action_due)}</span></p>}
          {item.closure_note && <p className="mt-2"><span className="text-xs text-muted">Closed by {item.closed_by}: </span>{item.closure_note}</p>}
        </section>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        {item.can_record && <Button variant="secondary" onClick={() => onAction({ kind: "record", item })}>Record answer</Button>}
        {item.can_act && <Button variant={item.corrective_action ? "secondary" : "primary"} onClick={() => onAction({ kind: "action", item })}>{item.corrective_action ? "Change corrective action" : "Record corrective action"}</Button>}
        {item.can_close && <Button onClick={() => onAction({ kind: "close", item })}>Close review</Button>}
        {item.can_reassign && <Button variant="secondary" onClick={() => onAction({ kind: "owner", item })}>Reassign</Button>}
      </div>
      <details className="mt-3 text-sm"><summary className="cursor-pointer text-xs text-forest-800">History ({item.history.length})</summary>
        <ol className="mt-2 space-y-1 border-l border-line pl-3 text-xs">{item.history.map((h, i) => <li key={i}><span className="font-medium capitalize">{h.action}</span> · {h.by} · {formatDateTime(h.at)}{h.note && <span className="block text-muted">{h.note}</span>}</li>)}</ol>
      </details>
    </li>
  );
}

/** Feedback after agreement, complaint closure, inspection and possession; negative answers open a review. */
export function FeedbackTab({ caseId }: { caseId: number }) {
  const q = useQuery({ queryKey: ["feedback", caseId], queryFn: async () => (await api.get<FeedbackState>(`/post-sales/cases/${caseId}/feedback`)).data });
  const [dlg, setDlg] = useState<Dlg | null>(null);
  if (q.isPending) return <div className="h-40 animate-pulse rounded-xl bg-white" />;
  if (q.isError) return <Alert>{errorMessage(q.error, "Couldn’t load the feedback.")}</Alert>;
  const s = q.data;
  return (
    <section aria-label="Feedback" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-sm text-muted">The customer is asked automatically after agreement registration, a closed complaint or repair, an inspection and the possession handover. A rating of 1–2 or anything unresolved opens a review with an owner, a task and a corrective action.</p>
        {s.can_request && <Button variant="secondary" onClick={() => setDlg({ kind: "ask" })}><Plus className="size-4" aria-hidden />Ask for feedback</Button>}
      </div>
      {s.items.length === 0 ? <p className="rounded-xl bg-white p-6 text-center text-sm text-muted ring-1 ring-line">No feedback asked for yet.</p>
        : <ul className="space-y-3">{s.items.map((i) => <Item key={i.id} item={i} onAction={setDlg} />)}</ul>}
      {dlg && <Dialog caseId={caseId} s={s} d={dlg} onClose={() => setDlg(null)} />}
    </section>
  );
}
