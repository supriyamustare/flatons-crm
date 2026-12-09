import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail } from "lucide-react";
import { Alert, Badge, Button, SelectInput } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { api, errorMessage, formatDateTime } from "../../lib/api";

interface Last { status: string; reason: string | null; recipient: string | null; queued_at: string; sent_at: string | null; signed_by: string | null }
interface One { template_ready: boolean; last: Last | null; times_sent: number }
interface State {
  welcome: One; introduction: One; crms: { id: number; name: string; role: string; mobile: string | null }[];
  default_crm_id: number | null; welcome_signer: string | null; can_send: boolean;
}

const STATUS: Record<string, [string, "neutral" | "gold" | "muted" | "danger"]> = {
  sent: ["Sent", "neutral"], queued: ["Sending", "muted"], held: ["Held", "gold"], failed: ["Failed", "danger"], skipped: ["Not sent", "danger"],
};

function Last({ m }: { m: Last | null }) {
  if (!m) return <span className="text-xs text-muted">Not sent yet</span>;
  const [label, tone] = STATUS[m.status] ?? [m.status, "muted"];
  return <span className="text-xs text-muted"><Badge tone={tone}>{label}</Badge> {m.sent_at ? formatDateTime(m.sent_at) : formatDateTime(m.queued_at)}{m.recipient ? ` · to ${m.recipient}` : ""}{m.signed_by ? ` · from ${m.signed_by}` : ""}{m.reason && m.status !== "sent" ? ` · ${m.reason}` : ""}</span>;
}

/** Send the welcome email and the CRM introduction when staff choose (they aren't sent automatically). */
export function CustomerEmailsPanel({ caseId }: { caseId: number }) {
  const q = useQuery({ queryKey: ["customer-emails", caseId], queryFn: async () => (await api.get<State>(`/post-sales/cases/${caseId}/customer-emails`)).data });
  const qc = useQueryClient(); const toast = useToast();
  const [crm, setCrm] = useState<string>("");
  const send = useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: object }) => (await api.post<State>(`/post-sales/cases/${caseId}/customer-emails/${path}`, body)).data,
    onSuccess: (d, v) => { qc.setQueryData(["customer-emails", caseId], d); void qc.invalidateQueries({ queryKey: ["case-comms", caseId] }); toast(v.path === "welcome" ? "Welcome email sent" : "Introduction email sent"); },
  });
  if (!q.data) return null;
  const d = q.data;
  const chosen = crm || String(d.default_crm_id ?? "");
  const again = (o: One) => o.last && o.last.status !== "skipped";
  return (
    <section aria-labelledby="ce-h" className="rounded-xl bg-white p-4 ring-1 ring-line">
      <h3 id="ce-h" className="font-semibold">Welcome &amp; introduction emails</h3>
      <p className="text-xs text-muted">Sent only when you click. The wording is under Communications.</p>
      {send.isError && <div className="mt-2"><Alert>{errorMessage(send.error)}</Alert></div>}
      <ul className="mt-3 divide-y divide-line text-sm">
        <li className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div><p className="font-medium">Welcome &amp; confirmation of booking details</p>
            <p className="text-xs text-muted">Flat, price and key terms; signed by {d.welcome_signer ?? "the CRM manager"}.</p>
            <div className="mt-1"><Last m={d.welcome.last} /></div>
            {!d.welcome.template_ready && <p className="mt-1 text-xs text-danger">Approve the welcome template under Communications first.</p>}</div>
          {d.can_send && <Button variant={again(d.welcome) ? "secondary" : "primary"} loading={send.isPending && send.variables?.path === "welcome"} disabled={!d.welcome.template_ready}
            onClick={() => send.mutate({ path: "welcome" })}><Mail className="size-4" aria-hidden />{again(d.welcome) ? "Send again" : "Send welcome email"}</Button>}
        </li>
        <li className="flex flex-wrap items-end justify-between gap-3 py-3">
          <div><p className="font-medium">Introduction from the customer’s CRM</p>
            <div className="mt-1"><Last m={d.introduction.last} /></div>
            {!d.introduction.template_ready && <p className="mt-1 text-xs text-danger">Approve the introduction template under Communications first.</p>}</div>
          {d.can_send && <div className="flex flex-wrap items-end gap-2">
            <div className="w-64"><SelectInput label="From" value={chosen} onChange={(e) => setCrm(e.target.value)}>
              <option value="">Choose…</option>
              {d.crms.map((u) => <option key={u.id} value={u.id}>{u.name} ({u.role === "crm_manager" ? "CRM manager" : "Post-sales executive"}){u.mobile ? "" : " · no mobile"}</option>)}
            </SelectInput></div>
            <Button variant={again(d.introduction) ? "secondary" : "primary"} loading={send.isPending && send.variables?.path === "introduction"} disabled={!d.introduction.template_ready || !chosen}
              onClick={() => send.mutate({ path: "introduction", body: { crm_id: Number(chosen) } })}><Mail className="size-4" aria-hidden />{again(d.introduction) ? "Send again" : "Send introduction email"}</Button>
          </div>}
        </li>
      </ul>
    </section>
  );
}
