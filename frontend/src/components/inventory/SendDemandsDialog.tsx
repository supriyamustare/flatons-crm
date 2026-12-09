import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { Alert, Button, Modal, Spinner } from "../ui";
import { useToast } from "../Toast";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";

interface Row { case_id: number; case_code: string; customer: string; unit: string; stages: string[]; total: number; reason: string | null }
interface Preview { missing_certificates?: string[]; to_send: Row[]; held: Row[]; customers: number; demands: number; message?: string; sent?: number }

/** Approve and send the demands of completed milestones to every booked customer, after a preview. */
export function SendDemandsDialog({ projectId, milestone, onClose }: { projectId: number; milestone?: { id: number; name: string }; onClose: () => void }) {
  const toast = useToast(); const qc = useQueryClient();
  const params = milestone ? { milestone_id: milestone.id } : undefined;
  const q = useQuery({ queryKey: ["send-demands", projectId, milestone?.id ?? null], retry: false,
    queryFn: async () => (await api.get<Preview>(`/projects/${projectId}/demands/send-preview`, { params })).data });
  const send = useMutation({
    mutationFn: async () => (await api.post<Preview>(`/projects/${projectId}/demands/send`, milestone ? { milestone_id: milestone.id } : {})).data,
    onSuccess: (r) => { toast(r.message ?? "Sent"); void qc.invalidateQueries({ queryKey: ["demands"] }); void qc.invalidateQueries({ queryKey: ["milestones", projectId] }); onClose(); },
  });
  const p = q.data;
  return (
    <Modal title={milestone ? `Send demands: ${milestone.name}` : "Approve and send demands"} onClose={onClose}>
      {q.isPending ? <Spinner label="Checking who is due" /> : q.isError ? <Alert>{errorMessage(q.error)}</Alert> : p && (
        <div className="space-y-3 text-sm">
          <p>{milestone ? <>The <b>{milestone.name}</b> demand</> : <>Every completed milestone’s demand</>} is approved and emailed to every booked customer in this project, whatever floor the flat is on. Each customer gets <b>one demand</b> covering every stage due now (a new booking’s first demand covers every completed slab), with anything unpaid from earlier demands added as earlier dues. It is due within the project’s payment period from today.</p>
          {p.to_send.length === 0 ? <p className="rounded-lg bg-paper p-3 text-muted">Nothing to send: every completed milestone’s demand has already gone out{p.held.length ? ", or the customers are on hold (below)" : ""}.</p> : (
            <div className="max-h-64 overflow-auto rounded-lg ring-1 ring-line">
              <table className="w-full text-sm"><caption className="sr-only">Demands to send</caption>
                <thead className="sticky top-0 bg-white text-xs text-muted"><tr><th scope="col" className="px-2 py-1.5 text-left font-normal">Customer</th><th scope="col" className="px-2 py-1.5 text-left font-normal">Stages</th><th scope="col" className="px-2 py-1.5 text-right font-normal">Amount</th></tr></thead>
                <tbody>{p.to_send.map((r) => (
                  <tr key={r.case_id} className="border-t border-line"><th scope="row" className="px-2 py-1.5 text-left font-normal">{r.customer} <span className="block text-xs text-muted">Unit {r.unit} · {r.case_code}</span></th>
                    <td className="px-2 py-1.5">{r.stages.join(", ")}</td><td className="px-2 py-1.5 text-right tabular-nums">{inr(r.total)}</td></tr>))}</tbody>
              </table>
            </div>)}
          {(p.missing_certificates?.length ?? 0) > 0 && <p role="note" aria-label="Certificates needed" className="rounded-lg bg-paper p-3 ring-1 ring-gold-500">
            <b>Waiting for the architect’s certificate:</b> {p.missing_certificates!.join(", ")}. Upload it on the milestone to send those demands.</p>}
          {p.held.length > 0 && <div className="rounded-lg bg-paper p-3 ring-1 ring-gold-500" role="note" aria-label="On hold">
            <p className="font-semibold">On hold, not sent ({p.held.length})</p>
            <ul className="mt-1 space-y-1 text-xs">{p.held.map((r) => <li key={r.case_id}><b>{r.customer}</b> (Unit {r.unit}){r.stages.length ? `: ${r.stages.join(", ")}` : ""} — {r.reason}</li>)}</ul>
          </div>}
          {send.isError && <Alert>{errorMessage(send.error)}</Alert>}
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={onClose}>Cancel</Button>
            <Button loading={send.isPending} disabled={p.demands === 0} onClick={() => send.mutate()}><Send className="size-4" aria-hidden />
              Approve and send {p.demands} demand{p.demands === 1 ? "" : "s"} to {p.customers} customer{p.customers === 1 ? "" : "s"}</Button>
          </div>
        </div>)}
    </Modal>
  );
}
