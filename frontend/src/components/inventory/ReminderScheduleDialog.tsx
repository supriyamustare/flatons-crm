import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { Alert, Button, Modal } from "../ui";
import { useToast } from "../Toast";
import { api, errorMessage } from "../../lib/api";

interface Step { days: number; label: string; customer: boolean; task: boolean; escalate: "none" | "supervisor" | "manager" | "management"; when?: string }
interface Schedule { project_id: number; custom: boolean; steps: Step[]; default: Step[]; escalations: Record<string, string>; can_edit: boolean }
type Row = { days: string; label: string; customer: boolean; task: boolean; escalate: Step["escalate"] };
const toRows = (xs: Step[]): Row[] => xs.map((s) => ({ days: String(s.days), label: s.label, customer: s.customer, task: s.task, escalate: s.escalate }));

/** Project › Reminder schedule (spec 4D): what happens on each day before and after a demand's due date. */
export function ReminderScheduleDialog({ projectId, onClose }: { projectId: number; onClose: () => void }) {
  const qc = useQueryClient(); const toast = useToast();
  const url = `/projects/${projectId}/reminder-schedule`;
  const q = useQuery({ queryKey: ["reminder-schedule", projectId], queryFn: async () => (await api.get<Schedule>(url)).data });
  const [rows, setRows] = useState<Row[] | null>(null);
  const save = useMutation({
    mutationFn: async (steps: unknown) => (await api.put<Schedule>(url, { steps })).data,
    onSuccess: (d) => { qc.setQueryData(["reminder-schedule", projectId], d); setRows(null); toast(d.custom ? "Reminder schedule saved" : "Back to the default schedule"); },
  });
  if (!q.data) return <Modal title="Reminder schedule" onClose={onClose}>{q.isError ? <Alert>{errorMessage(q.error)}</Alert> : <div className="h-40 animate-pulse rounded-lg bg-paper" />}</Modal>;
  const s = q.data; const r = rows ?? toRows(s.steps);
  const set = (i: number, patch: Partial<Row>) => setRows(r.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const daysOk = r.every((x) => /^-?\d+$/.test(x.days.trim()) && Number(x.days) >= -60 && Number(x.days) <= 365) && new Set(r.map((x) => Number(x.days))).size === r.length;
  const ok = r.length > 0 && daysOk && r.every((x) => x.label.trim().length >= 2) && r.some((x) => x.customer);
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(r.map((x) => ({ days: Number(x.days), label: x.label.trim(), customer: x.customer, task: x.task, escalate: x.escalate }))); };
  return (
    <Modal title="Reminder schedule" onClose={onClose}>
      <form onSubmit={submit} className="space-y-3">
        <p className="text-sm text-muted">Days from the demand’s due date: negative is before it, 0 is the due date. On every step the customer’s CRM and admins are told; a step can also email the customer, create a follow-up call task, and escalate. Steps that fall on a holiday go out on the next working day.</p>
        <p className="text-xs">{s.custom ? "This project has its own schedule." : "This project uses the default schedule."}</p>
        {save.isError && <Alert>{errorMessage(save.error)}</Alert>}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-xs text-muted"><tr>{["Day", "What", "Email customer", "Call task", "Escalate to", ""].map((h) => <th key={h} scope="col" className="px-1 py-1 text-left font-medium">{h}</th>)}</tr></thead>
            <tbody>{r.map((x, i) => (
              <tr key={i} className="border-t border-line align-middle" aria-label={`Step ${i + 1}`}>
                <td className="w-20 px-1 py-1"><input aria-label={`Day of step ${i + 1}`} className="min-h-11 w-full rounded-lg border border-line bg-white px-2 text-sm disabled:bg-paper" inputMode="numeric" value={x.days} disabled={!s.can_edit} onChange={(e) => set(i, { days: e.target.value })} /></td>
                <td className="px-1 py-1"><input aria-label={`What step ${i + 1} is`} className="min-h-11 w-full rounded-lg border border-line bg-white px-2 text-sm disabled:bg-paper" value={x.label} maxLength={80} disabled={!s.can_edit} onChange={(e) => set(i, { label: e.target.value })} /></td>
                <td className="px-1 py-1 text-center"><input type="checkbox" aria-label={`Email the customer on step ${i + 1}`} className="size-4 accent-forest-900" disabled={!s.can_edit} checked={x.customer} onChange={(e) => set(i, { customer: e.target.checked })} /></td>
                <td className="px-1 py-1 text-center"><input type="checkbox" aria-label={`Call task on step ${i + 1}`} className="size-4 accent-forest-900" disabled={!s.can_edit} checked={x.task} onChange={(e) => set(i, { task: e.target.checked })} /></td>
                <td className="px-1 py-1"><select aria-label={`Escalation on step ${i + 1}`} className="min-h-11 w-full rounded-lg border border-line bg-white px-2 text-sm disabled:bg-paper" value={x.escalate} disabled={!s.can_edit} onChange={(e) => set(i, { escalate: e.target.value as Row["escalate"] })}>
                  {Object.entries(s.escalations).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></td>
                <td className="px-1 py-1">{s.can_edit && <button type="button" aria-label={`Remove step ${i + 1}`} onClick={() => setRows(r.filter((_, j) => j !== i))} className="rounded p-2 text-muted hover:text-danger"><Trash2 className="size-4" aria-hidden /></button>}</td>
              </tr>))}</tbody>
          </table>
        </div>
        {!daysOk && <p className="text-xs text-danger">Each step needs its own day, between −60 and 365.</p>}
        {r.length > 0 && !r.some((x) => x.customer) && <p className="text-xs text-danger">At least one step must email the customer.</p>}
        {s.can_edit && <div className="flex flex-wrap justify-between gap-2">
          <div className="flex gap-2">
            {r.length < 15 && <Button type="button" variant="secondary" onClick={() => setRows([...r, { days: "", label: "", customer: false, task: false, escalate: "none" }])}><Plus className="size-4" aria-hidden />Add step</Button>}
            {s.custom && <Button type="button" variant="secondary" loading={save.isPending} onClick={() => save.mutate(null)}>Use the default</Button>}
          </div>
          <div className="flex gap-2"><Button type="button" variant="secondary" onClick={onClose}>Close</Button><Button type="submit" loading={save.isPending} disabled={!ok}>Save schedule</Button></div>
        </div>}
      </form>
    </Modal>
  );
}
