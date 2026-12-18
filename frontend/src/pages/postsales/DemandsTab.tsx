import { useState } from "react";
import type { FormEvent } from "react";
import { FileText, Mail, Plus } from "lucide-react";
import { Alert, Badge, Button, Modal, SelectInput, TextArea, cx } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { DEMAND_STATUS, ISSUE_LABELS, useDemandAction, useDemands } from "../../hooks/useDemands";
import type { Demand, IssueMethod } from "../../hooks/useDemands";
import { inr } from "../../hooks/useLedger";
import { errorMessage, formatDateTime } from "../../lib/api";
import { DemandDocDialog } from "./DemandDocDialog";

function DueBadge({ days }: { days: number | null | undefined }) {
  if (days === null || days === undefined) return null;
  const text = days < 0 ? `Overdue ${-days} day${days === -1 ? "" : "s"}` : days === 0 ? "Due today" : `${days} day${days === 1 ? "" : "s"} left`;
  return <span title="Due the project’s payment period after it was issued" className={cx("inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium",
    days < 0 ? "bg-danger-soft text-danger" : days <= 3 ? "bg-gold-100 text-gold-800" : "bg-forest-50 text-forest-800")}>{text}</span>;
}

function DemandTimeline({ d }: { d: Demand }) {
  const passed = d.days_passed ?? 0; const period = Math.max(1, d.period_days ?? 15); const left = d.days_left;
  const pct = Math.min(100, Math.max(0, (passed / period) * 100));
  const over = left !== null && left !== undefined && left < 0;
  return (
    <div aria-label="Demand timeline" className="mt-1 rounded-lg bg-paper p-2 text-xs">
      <div className="flex justify-between gap-2"><span>Demand date <b>{d.issued_on}</b></span><span>Today</span><span>Due <b>{d.due_date}</b></span></div>
      <div className="my-1.5 h-2 rounded-full bg-white ring-1 ring-line" role="progressbar" aria-valuemin={0} aria-valuemax={period} aria-valuenow={Math.min(passed, period)} aria-label="Days passed">
        <div className={cx("h-2 rounded-full", over ? "bg-danger" : left !== null && left !== undefined && left <= 3 ? "bg-gold-500" : "bg-forest-700")} style={{ width: `${over ? 100 : pct}%` }} /></div>
      <p><b>{passed}</b> day{passed === 1 ? "" : "s"} passed · {left === null || left === undefined ? "paid" : over ? <b className="text-danger">overdue {-left} day{left === -1 ? "" : "s"}</b> : <><b>{left}</b> day{left === 1 ? "" : "s"} remaining</>}</p>
    </div>
  );
}

export function DemandsTab({ caseId }: { caseId: number }) {
  const q = useDemands(caseId); const act = useDemandAction(caseId); const toast = useToast();
  const [open, setOpen] = useState<null | { kind: "issue" | "return" | "cancel"; d: Demand }>(null);
  const [method, setMethod] = useState<IssueMethod>("email"); const [reason, setReason] = useState(""); const [reissue, setReissue] = useState(true);
  const [show, setShow] = useState<"all" | "overdue" | "soon" | "open">("all");
  const [letter, setLetter] = useState<Demand | null>(null);
  if (q.isPending) return <div className="h-40 animate-pulse rounded-xl bg-white" />;
  if (q.isError) return <Alert>{errorMessage(q.error)}</Alert>;
  const data = q.data;
  const shown = data.demands.filter((d) => show === "all" ? true : d.days_left === null || d.days_left === undefined ? false
    : show === "overdue" ? d.days_left < 0 : show === "soon" ? d.days_left >= 0 && d.days_left <= 3 : true);
  const done = (msg: string) => ({ onSuccess: () => { toast(msg); setOpen(null); setReason(""); } });
  const tone = (s: Demand["status"]) => (s === "issued" || s === "approved" ? "neutral" : s === "cancelled" ? "muted" : "gold") as "neutral" | "gold" | "muted";
  return (
    <section role="tabpanel" aria-label="Demands" className="space-y-4">
      {data.readiness && !data.readiness.ready && <Alert>Demand letters need the project’s details first: {data.readiness.missing.join(", ")}. An admin adds them under Projects → Legal &amp; bank details.</Alert>}
      {!data.ledger_approved && <p className="rounded-xl bg-white p-4 text-sm text-muted ring-1 ring-line">Demands are raised once the ledger is approved.</p>}
      {data.ledger_approved && !data.send_ready && data.send_blocked && (
        <p role="note" aria-label="Demand letters on hold" className="rounded-xl bg-paper p-4 text-sm ring-1 ring-gold-500">
          <b>Demand letters are on hold.</b> {data.send_blocked} Demands are still raised and approved at every stage; “Send to customer” turns on from the agreement date.
        </p>
      )}
      {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
      {data.can_create.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl bg-white p-3 text-sm ring-1 ring-line">
          <span className="text-muted">Demanded stages without a demand:</span>
          {data.can_create.map((s) => <Button key={s.seq} variant="ghost" loading={act.isPending} onClick={() => act.mutate({ body: { stage_seq: s.seq } }, { onSuccess: () => toast(`Draft demand created for ${s.name}`) })}>
            <Plus className="size-4" aria-hidden />{s.name} ({inr(s.outstanding)})</Button>)}
        </div>
      )}
      {data.demands.length === 0 ? <p className="rounded-xl border border-dashed border-line bg-white px-6 py-8 text-center text-sm text-muted">No demands yet. They’re drafted when a construction milestone is verified.</p> : (
        <>
        {data.demands.some((d) => d.status === "issued") && (
          <div className="w-64"><SelectInput label="Show" value={show} onChange={(e) => setShow(e.target.value as typeof show)}>
            <option value="all">All demands</option><option value="overdue">Overdue</option><option value="soon">Due in 3 days or less</option><option value="open">Not fully paid</option>
          </SelectInput></div>
        )}
        {shown.length === 0 && <p className="rounded-xl border border-dashed border-line bg-white px-6 py-6 text-center text-sm text-muted">No demands match.</p>}
        <ul className="space-y-3">
          {shown.map((d) => (
            <li key={d.id} className={cx("rounded-xl bg-white p-4 ring-1 ring-line", d.status === "cancelled" && "opacity-70")}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="font-semibold">{d.demand_no} · {d.stage_name} <Badge tone={tone(d.status)}>{DEMAND_STATUS[d.status]}</Badge>
                    {d.status === "issued" && <> <Badge tone={d.payment === "overdue" ? "gold" : "neutral"}>{d.payment === "paid" ? "Paid" : d.payment === "overdue" ? "Overdue" : d.payment === "part paid" ? "Part paid" : "Unpaid"}</Badge> <DueBadge days={d.days_left} /></>}</p>
                  <p className="text-sm">Total due <b>{inr(d.total_due)}</b> {d.status !== "issued" && d.status !== "cancelled" && data.send_ready === false ? <>· <b>due date set when it’s sent</b></> : <>by <b>{d.due_date}</b></>} <span className="text-muted">(this stage {inr(d.stage_amount)}{d.previous_dues ? ` + earlier dues ${inr(d.previous_dues)}` : ""})</span></p>
                  {(() => { const i = d.status === "issued" ? d.interest_today ?? 0 : d.interest_due ?? 0; return i > 0 && <p className="text-sm">Interest on delayed payment{d.status === "issued" ? " till today" : ""} <b>{inr(i)}</b> <span className="text-muted">(incl. GST on it) · total with interest {inr(d.total_due + i)}</span>{d.status === "issued" && <span className="block text-xs text-muted">To send it to the customer: Letter › Update with today’s interest › Email to customer.</span>}</p>
                    || (d.status === "issued" && d.interest_note && <p className="text-xs text-muted">No interest on this demand today: {d.interest_note}</p>); })()}
                  {d.revised_for === "part_payment" && d.status !== "cancelled" && <p className="text-xs font-medium text-forest-800">Revised after a part payment{d.note ? ` (${d.note.replace("Revised after part payment ", "")})` : ""}: when it’s sent, {d.supersedes} is cancelled and the customer is told.</p>}
                  <p className="text-xs text-muted">Demanded {d.demanded_on}{d.supersedes ? ` · replaces ${d.supersedes}` : ""}{d.submitted_by ? ` · submitted by ${d.submitted_by.full_name}` : ""}{d.approved_by ? ` · approved by ${d.approved_by.full_name}` : ""}{d.issued_by ? ` · issued by ${d.issued_by.full_name} (${ISSUE_LABELS[d.issue_method!]})` : ""}</p>
                  {d.note && d.status === "draft" && d.revised_for !== "part_payment" && <p className="text-xs text-danger">Returned: {d.note}</p>}
                  {d.cancel_reason && <p className="text-xs text-danger">Cancelled: {d.cancel_reason}</p>}
                  {d.status === "issued" && d.issued_on && <DemandTimeline d={d} />}
                  {(d.follow_ups ?? []).length > 0 && <details className="text-xs"><summary className="cursor-pointer text-forest-800">Follow-up mails ({d.follow_ups!.length})</summary>
                    <ul className="mt-1 space-y-0.5">{d.follow_ups!.map((f, i) => <li key={i}>{formatDateTime(f.sent_at)} {f.by ? `by ${f.by}` : "sent automatically"} · {f.days_passed} days passed, {f.days_left >= 0 ? `${f.days_left} days remaining` : `overdue ${-f.days_left} days`}
                      {" · "}<span className={f.status === "failed" ? "text-danger" : ""}>{f.status === "sent" ? "Sent" : f.status === "failed" ? `Failed: ${f.reason ?? ""}` : f.status === "held" ? "Held (email not set up)" : "Queued"}</span></li>)}</ul></details>}
                </div>
                <div className="flex flex-wrap gap-2">
                  {d.can_follow_up && <Button variant="secondary" loading={act.isPending} onClick={() => {
                    if (window.confirm(`Email ${d.demand_no} follow-up to the customer? It states the demand date, today, ${d.days_passed} days passed and ${d.days_left! >= 0 ? `${d.days_left} days remaining` : `overdue ${-d.days_left!} days`}.`))
                      act.mutate({ path: `/${d.id}/follow-up` }, { onSuccess: () => toast("Follow-up mail queued; the admins have been told") });
                  }}><Mail className="size-4" aria-hidden />Send follow-up mail</Button>}
                  <Button variant="secondary" onClick={() => setLetter(d)}><FileText className="size-4" aria-hidden />Letter</Button>
                  {d.can_submit && <Button loading={act.isPending} disabled={!data.readiness?.ready} onClick={() => act.mutate({ path: `/${d.id}/submit` }, { onSuccess: () => toast(`${d.demand_no} sent for approval`) })}>Submit for approval</Button>}
                  {d.can_approve && <><Button loading={act.isPending} onClick={() => act.mutate({ path: `/${d.id}/approve` }, { onSuccess: () => toast(`${d.demand_no} approved`) })}>Approve</Button>
                    <Button variant="secondary" onClick={() => setOpen({ kind: "return", d })}>Return</Button></>}
                  {d.status === "pending_approval" && !d.can_approve && <span className="self-center text-xs text-muted">Waiting for a finance approver</span>}
                  {d.can_issue && <Button onClick={() => setOpen({ kind: "issue", d })}>Send to customer</Button>}
                  {d.status === "approved" && d.needs_certificate && !d.waiting_for_agreement && <><Button disabled aria-describedby={`cert-${d.id}`}>Send to customer</Button>
                    <span id={`cert-${d.id}`} className="self-center text-xs text-muted">Waits for the architect’s certificate for {d.needs_certificate}</span></>}
                  {d.waiting_for_agreement && <Button disabled title={data.send_blocked ?? undefined} aria-describedby={`hold-${d.id}`}>Send to customer</Button>}
                  {d.waiting_for_agreement && <span id={`hold-${d.id}`} className="self-center text-xs text-muted">Waits for the registered agreement{data.agreement_date ? ` (${data.agreement_date})` : ""}</span>}
                  {d.can_cancel && <Button variant="ghost" onClick={() => setOpen({ kind: "cancel", d })}>Cancel…</Button>}
                </div>
              </div>
            </li>
          ))}
        </ul>
        </>
      )}
      {letter && <DemandDocDialog caseId={caseId} did={letter.id} demandNo={letter.demand_no} onClose={() => setLetter(null)} />}
      {open?.kind === "issue" && (
        <Modal title={`Send ${open.d.demand_no} to the customer`} onClose={() => setOpen(null)}>
          <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); act.mutate({ path: `/${open.d.id}/issue`, body: { method } }, done(`${open.d.demand_no} issued`)); }}>
            <p className="text-sm">Print or save the letter, send it to the customer, then record how it was sent.</p>
            <p className="text-sm">The due date becomes <b>today plus the project’s payment period</b> (15 days by default), counted from the day it’s issued. The letter and the customer’s ledger use that date.</p>
            <SelectInput label="Sent by" value={method} onChange={(e) => setMethod(e.target.value as IssueMethod)}>
              {(Object.keys(ISSUE_LABELS) as IssueMethod[]).map((k) => <option key={k} value={k}>{ISSUE_LABELS[k]}</option>)}</SelectInput>
            <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={() => setOpen(null)}>Cancel</Button><Button type="submit" loading={act.isPending}>Send to customer</Button></div>
          </form>
        </Modal>
      )}
      {(open?.kind === "return" || open?.kind === "cancel") && (
        <Modal title={open.kind === "return" ? `Return ${open.d.demand_no}` : `Cancel ${open.d.demand_no}`} onClose={() => setOpen(null)}>
          <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault();
            act.mutate(open.kind === "return" ? { path: `/${open.d.id}/return`, body: { reason: reason.trim() } } : { path: `/${open.d.id}/cancel`, body: { reason: reason.trim(), reissue } },
              done(open.kind === "return" ? `${open.d.demand_no} returned to finance` : reissue ? `${open.d.demand_no} cancelled; a new version is drafted` : `${open.d.demand_no} cancelled`)); }}>
            <TextArea label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={500} autoFocus />
            {open.kind === "cancel" && <label className="flex min-h-9 items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-forest-900" checked={reissue} onChange={(e) => setReissue(e.target.checked)} />Draft a corrected new version</label>}
            {open.kind === "cancel" && open.d.status === "issued" && <p className="text-xs text-muted">The customer has this letter, so they’ll be emailed automatically that {open.d.demand_no} is cancelled, with your reason{reissue ? " and that a revised demand will follow" : ""}.</p>}
            {open.kind === "cancel" && <p className="text-xs text-muted">The cancelled demand stays on record; nothing is overwritten.</p>}
            <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={() => setOpen(null)}>Back</Button>
              <Button type="submit" variant={open.kind === "cancel" ? "danger" : "primary"} loading={act.isPending} disabled={reason.trim().length < 3}>{open.kind === "return" ? "Return" : "Cancel demand"}</Button></div>
          </form>
        </Modal>
      )}
    </section>
  );
}
