import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { Alert, Badge, Button } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { api, errorMessage, formatDateTime } from "../../lib/api";

interface Invite {
  sent_at: string; email: string; expires_at: string; expired: boolean; revoked: boolean; opened_at: string | null;
  email_verified_at: string | null; mobile_verified_at: string | null; details_confirmed_at: string | null; submitted_at: string | null;
}
interface LinkState { invite: Invite | null; onboarding_status: string; portal_ready: boolean; problem: string | null; can_send: boolean }

/** The customer's onboarding link on the KYC tab: send or resend it, and see how far the customer got. */
export function OnboardingLinkPanel({ caseId }: { caseId: number }) {
  const q = useQuery({ queryKey: ["onboarding-link", caseId], queryFn: async () => (await api.get<LinkState>(`/post-sales/cases/${caseId}/onboarding-link`)).data });
  const qc = useQueryClient(); const toast = useToast();
  const send = useMutation({
    mutationFn: async () => (await api.post<LinkState>(`/post-sales/cases/${caseId}/onboarding-link`)).data,
    onSuccess: (d) => { qc.setQueryData(["onboarding-link", caseId], d); void qc.invalidateQueries({ queryKey: ["post-sales", caseId] }); toast(`Onboarding link sent to ${d.invite?.email}`); },
  });
  if (!q.data) return null;
  const { invite: i, portal_ready, problem, can_send } = q.data;
  const steps: [string, string | null][] = i ? [["Link opened", i.opened_at], ["Email verified", i.email_verified_at], ["Details confirmed", i.details_confirmed_at], ["Submitted for review", i.submitted_at]] : [];
  return (
    <section aria-labelledby="ob-h" className="rounded-xl bg-white p-4 ring-1 ring-line">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 id="ob-h" className="font-semibold">Onboarding link</h3>
          <p className="text-xs text-muted">The customer verifies their email with a code, checks their details, uploads KYC and gives consents. Corrections to details on file come to you as requests.</p>
        </div>
        {can_send && <Button variant="secondary" loading={send.isPending} onClick={() => send.mutate()}><Send className="size-4" aria-hidden />{i ? "Send a new link" : "Send onboarding link"}</Button>}
      </div>
      {!portal_ready && <p className="mt-2 text-xs text-muted">{problem} Until then, collect the KYC documents and upload them here.</p>}
      {send.isError && <div className="mt-2"><Alert>{errorMessage(send.error)}</Alert></div>}
      {i && <div className="mt-3 text-sm">
        <p>Sent to <b>{i.email}</b> on {formatDateTime(i.sent_at)} · {i.revoked ? <Badge tone="muted">Replaced</Badge> : i.expired ? <Badge tone="gold">Expired</Badge> : <>valid until {formatDateTime(i.expires_at)}</>}</p>
        <ol className="mt-2 flex flex-wrap gap-2" aria-label="Customer's progress">{steps.map(([label, at]) => (
          <li key={label}><Badge tone={at ? "neutral" : "muted"}>{at ? "✓" : "○"} {label}</Badge></li>))}</ol>
      </div>}
    </section>
  );
}
