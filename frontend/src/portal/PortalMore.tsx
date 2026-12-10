import { useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Alert, Badge, Button, SelectInput, TextArea, TextInput } from "../components/ui";
import { Card, Loading, fdate, inr, msg, papi, useCaseData } from "./shared";
import type { Any } from "./shared";

const H1 = ({ children }: { children: string }) => <h1 className="font-display text-2xl text-forest-900">{children}</h1>;
const when = (d?: string | null) => (d ? new Date(d).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—");

function useRefresh(path: string) {
  const qc = useQueryClient(); const { caseId } = useParams();
  return (data?: Any) => { if (data) qc.setQueryData(["portal", caseId, path], data); else void qc.invalidateQueries({ queryKey: ["portal", caseId, path] }); };
}

/** My Documents: search, pick several and download them together, or ask for one that's missing. */
export function Documents() {
  const q = useCaseData("documents"); const { caseId } = useParams();
  const [text, setText] = useState(""); const [kind, setKind] = useState(""); const [from, setFrom] = useState(""); const [to, setTo] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const docs: Any[] = useMemo(() => q.data ?? [], [q.data]);
  const categories = [...new Set(docs.map((d) => d.category))];
  const shown = docs.filter((d) => {
    const day = (d.date ?? d.released_at ?? "").slice(0, 10);
    const t = text.trim().toLowerCase();
    return (!t || `${d.title} ${d.type ?? ""} ${d.category}`.toLowerCase().includes(t)) && (!kind || d.category === kind) && (!from || day >= from) && (!to || day <= to);
  });
  if (!q.data) return <Loading q={q} />;
  const toggle = (id: number) => setPicked(picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id]);
  return <><H1>My Documents</H1>
    <Card>
      {docs.length === 0 ? <p className="text-sm text-muted">Documents we share with you will appear here.</p> : <>
        <div className="grid gap-3 sm:grid-cols-4">
          <TextInput label="Search (title, demand or receipt number)" value={text} onChange={(e) => setText(e.target.value)} />
          <SelectInput label="Type" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All</option>{categories.map((c) => <option key={c}>{c}</option>)}</SelectInput>
          <TextInput label="From" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
          <TextInput label="To" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        </div>
        {shown.length === 0 ? <p className="mt-4 text-sm text-muted">No documents match.</p> :
          <ul className="mt-3 divide-y divide-line text-sm" aria-label="Documents">{shown.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <label className="flex items-start gap-2"><input type="checkbox" className="mt-1 size-4 accent-forest-900" checked={picked.includes(d.id)} onChange={() => toggle(d.id)} aria-label={`Select ${d.title}`} />
                <span><b>{d.title}</b><span className="block text-xs text-muted">{d.category}{d.date ? ` · ${fdate(d.date)}` : ""} · Available</span></span></label>
              <a href={`/api/portal/cases/${caseId}/documents/${d.id}/file`} className="inline-flex min-h-10 items-center rounded-lg px-3 ring-1 ring-line hover:bg-forest-50">Download</a>
            </li>))}</ul>}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button variant="secondary" disabled={shown.length === 0} onClick={() => setPicked(picked.length === shown.length ? [] : shown.slice(0, 30).map((d) => d.id))}>{picked.length === shown.length && shown.length > 0 ? "Clear selection" : "Select all shown"}</Button>
          {picked.length > 0 && <a href={`/api/portal/cases/${caseId}/documents-bundle?ids=${picked.slice(0, 30).join(",")}`} className="inline-flex min-h-10 items-center rounded-lg bg-forest-900 px-3 text-white">Download {picked.length} as a zip</a>}
        </div></>}
      <p className="mt-3 text-xs text-muted">Downloads are only available while you’re signed in. Up to 30 documents at a time.</p>
    </Card>
    <Card title="Can’t find a document?"><p className="text-sm">Ask for it and we’ll tell you when it’s ready.</p>
      <Link to={`/portal/${caseId}/requests?category=document&title=${encodeURIComponent("Document needed")}`} className="mt-2 inline-flex min-h-10 items-center rounded-lg px-3 ring-1 ring-line hover:bg-forest-50">Request a document</Link></Card></>;
}

/** My Requests: raise a request, follow it, reply, and confirm the resolution. */
export function Requests() {
  const q = useCaseData("requests"); const { caseId } = useParams(); const [sp] = useSearchParams();
  const refresh = useRefresh("requests");
  const [f, setF] = useState({ category: sp.get("category") ?? "", title: sp.get("title") ?? "", description: sp.get("description") ?? "" });
  const [done, setDone] = useState<string | null>(null);
  const raise = useMutation({ mutationFn: async () => (await papi.post(`/cases/${caseId}/requests`, f)).data,
    onSuccess: (d: Any) => { setDone(d.message); setF({ category: "", title: "", description: "" }); refresh(); } });
  if (!q.data) return <Loading q={q} />;
  return <><H1>My Requests</H1>
    <Card title="Raise a request">
      {done && <p className="mb-3 rounded-lg bg-forest-50 p-3 text-sm" role="status">{done}</p>}
      {raise.isError && <Alert>{msg(raise.error)}</Alert>}
      <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); raise.mutate(); }}>
        <SelectInput label="What is it about?" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
          <option value="">Choose…</option>{q.data.categories.map((c: Any) => <option key={c.value} value={c.value}>{c.label}</option>)}</SelectInput>
        <TextInput label="Subject" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} maxLength={200} />
        <TextArea label="Details" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} rows={3} maxLength={3000} />
        <Button type="submit" loading={raise.isPending} disabled={!f.category || f.title.trim().length < 3 || f.description.trim().length < 5}>Send request</Button>
        <p className="text-xs text-muted">To change your contact details, use <Link className="underline" to={`/portal/${caseId}/profile`}>My Profile</Link>.</p>
      </form>
    </Card>
    <Card title="Your requests">{q.data.items.length === 0 ? <p className="text-sm text-muted">No requests yet.</p> :
      <ul className="space-y-3" aria-label="Your requests">{q.data.items.map((t: Any) => <RequestItem key={t.id} t={t} />)}</ul>}</Card></>;
}

function RequestItem({ t }: { t: Any }) {
  const { caseId } = useParams(); const refresh = useRefresh("requests");
  const [text, setText] = useState(""); const [rating, setRating] = useState(""); const [comment, setComment] = useState("");
  const act = useMutation({ mutationFn: async ({ path, body }: { path: string; body: Any }) => (await papi.post(`/cases/${caseId}/requests/${t.id}/${path}`, body)).data,
    onSuccess: () => { setText(""); setComment(""); refresh(); } });
  return (
    <li className="rounded-xl p-3 ring-1 ring-line">
      <details>
        <summary className="cursor-pointer list-none">
          <span className="flex flex-wrap items-center justify-between gap-2"><span><b>{t.number}</b> · {t.title}<span className="block text-xs text-muted">{t.category} · raised {when(t.raised_at)}{t.promised_by ? ` · we aim to resolve by ${when(t.promised_by)}` : ""}</span></span>
            <span className="flex gap-1">{t.escalated && <Badge tone="gold">Escalated</Badge>}<Badge tone={t.open ? (t.can_confirm || t.status === "Waiting for your reply" ? "gold" : "muted") : "neutral"}>{t.status}</Badge></span></span>
        </summary>
        <ol className="mt-3 space-y-2 border-l-2 border-line pl-3 text-sm">{t.timeline.map((e: Any, i: number) => <li key={i}><p className="text-xs text-muted">{e.what} · {when(e.at)}</p>{e.text && <p className="whitespace-pre-wrap">{e.text}</p>}</li>)}</ol>
        {act.isError && <div className="mt-2"><Alert>{msg(act.error)}</Alert></div>}
        {t.can_confirm && <form className="mt-3 space-y-2 rounded-lg bg-forest-50 p-3" onSubmit={(e) => e.preventDefault()}>
          <p className="text-sm font-medium">Is this resolved?</p>
          <SelectInput label="How satisfied are you? (optional)" value={rating} onChange={(e) => setRating(e.target.value)}><option value="">—</option>{[5, 4, 3, 2, 1].map((n) => <option key={n} value={n}>{n} of 5</option>)}</SelectInput>
          <TextArea label="Comment" value={comment} onChange={(e) => setComment(e.target.value)} rows={2} maxLength={1000} hint="Needed if it isn’t resolved" />
          <div className="flex flex-wrap gap-2"><Button type="button" loading={act.isPending} onClick={() => act.mutate({ path: "confirmation", body: { confirmed: true, rating: rating ? Number(rating) : null, comment: comment || null } })}>Yes, it’s resolved</Button>
            <Button type="button" variant="secondary" disabled={!comment.trim()} onClick={() => act.mutate({ path: "confirmation", body: { confirmed: false, comment } })}>No, it isn’t</Button></div>
        </form>}
        {t.can_reply && !t.can_confirm && <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); act.mutate({ path: "messages", body: { text } }); }}>
          <div className="min-w-0 flex-1"><TextInput label="Reply" value={text} onChange={(e) => setText(e.target.value)} maxLength={2000} /></div>
          <Button type="submit" variant="secondary" loading={act.isPending} disabled={text.trim().length < 2}>Send</Button></form>}
      </details>
    </li>
  );
}

/** My Loan: lender, sanction and what the bank has released to us. No account numbers. */
export function Loan() {
  const q = useCaseData("loan");
  if (!q.data) return <Loading q={q} />;
  const l = q.data;
  if (!l.has_loan) return <><H1>My Loan</H1><Card><p className="text-sm text-muted">We don’t have a home loan on record for this unit. If you’re taking one, tell your relationship executive so we can coordinate with your bank.</p></Card></>;
  return <><H1>My Loan</H1>
    <Card title={l.lender}><dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
      {([["Sanctioned", inr(l.sanctioned_amount)], ["Released to us", inr(l.disbursed)], ["Still to be released", inr(l.not_yet_disbursed)], ["Sanctioned on", fdate(l.sanction_date)],
        ["Technical check", l.technical_check], ["Legal check", l.legal_check], ["Sanction valid until", fdate(l.sanction_valid_until)], ["Bank contact", l.bank_contact ?? "—"]] as const)
        .map(([k, v]) => <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className="font-semibold tabular-nums">{v}</dd></div>)}</dl></Card>
    <Card title="Disbursements">{l.disbursements.length === 0 ? <p className="text-sm text-muted">None requested yet.</p> :
      <ul className="divide-y divide-line text-sm">{l.disbursements.map((d: Any, i: number) => <li key={i} className="flex flex-wrap items-center justify-between gap-2 py-2">
        <span>{d.for ?? "Disbursement"} · <b className="tabular-nums">{inr(d.amount)}</b><span className="block text-xs text-muted">requested {fdate(d.requested_on)}{d.received_on ? ` · received ${fdate(d.received_on)}` : d.expected_on ? ` · expected ${fdate(d.expected_on)}` : ""}</span></span>
        <Badge tone={d.status === "Received" ? "neutral" : "muted"}>{d.status}</Badge></li>)}</ul>}</Card>
    {l.documents_needed.length > 0 && <Card title="Documents your bank asked for"><ul className="text-sm">{l.documents_needed.map((d: Any, i: number) => <li key={i} className="flex justify-between py-1"><span>{d.name}</span><Badge tone={d.submitted ? "neutral" : "gold"}>{d.submitted ? "Submitted" : "Needed"}</Badge></li>)}</ul></Card>}
    <p className="text-xs text-muted">{l.note}</p></>;
}

/** Possession: readiness, what's left for the customer, appointments, snags. */
export function Possession() {
  const q = useCaseData("possession"); const { caseId } = useParams(); const refresh = useRefresh("possession");
  const [disputing, setDisputing] = useState<number | null>(null); const [note, setNote] = useState("");
  const act = useMutation({ mutationFn: async ({ id, body }: { id: number; body: Any }) => (await papi.post(`/cases/${caseId}/possession/snags/${id}/response`, body)).data,
    onSuccess: (d: Any) => { refresh(d); setDisputing(null); setNote(""); } });
  if (!q.data) return <Loading q={q} />;
  const p = q.data;
  const slot = `/portal/${caseId}/requests?category=snagging&title=${encodeURIComponent("Inspection slot request")}&description=${encodeURIComponent("Preferred date: \nPreferred time (morning / afternoon): ")}`;
  return <><H1>Possession</H1>
    <Card title="Status"><p><Badge tone={p.status === "Handover completed" ? "neutral" : "gold"}>{p.status}</Badge></p>
      {p.pending.length > 0 && <p className="mt-2 text-sm text-muted">Still in progress: {p.pending.join(", ").toLowerCase()}</p>}
      {!p.started && <p className="mt-2 text-sm text-muted">We’ll start preparing your possession when construction reaches completion. You’ll see each step here.</p>}
      <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">{([["Construction completed", p.dates.construction_completed], ["Possession offered", p.dates.possession_offered], ["Ready for handover", p.dates.legally_eligible], ["Possession taken", p.dates.actual_possession]] as const)
        .map(([k, v]) => <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className="font-medium">{fdate(v as string | null)}</dd></div>)}</dl></Card>
    {p.for_you.length > 0 && <Card title="What we need from you"><ul className="list-disc space-y-1 pl-5 text-sm">{p.for_you.map((x: string) => <li key={x}>{x}</li>)}</ul></Card>}
    <Card title="Inspection and handover appointments">
      {p.appointments.length === 0 ? <p className="text-sm text-muted">No appointments yet.</p> : <ul className="divide-y divide-line text-sm">{p.appointments.map((a: Any, i: number) =>
        <li key={i} className="py-2"><span className="flex flex-wrap justify-between gap-2"><span><b>{a.what}</b> · {when(a.when)}{a.where ? ` · ${a.where}` : ""}</span><Badge tone={a.upcoming ? "gold" : "muted"}>{a.status}</Badge></span>
          {a.bring && a.upcoming && <span className="block text-xs text-muted">Please bring: {a.bring}</span>}</li>)}</ul>}
      {p.started && !p.handover_completed && <Link to={slot} className="mt-3 inline-flex min-h-10 items-center rounded-lg px-3 ring-1 ring-line hover:bg-forest-50">Request an inspection slot</Link>}
    </Card>
    {p.snags.length > 0 && <Card title="Snags found at inspection">
      {act.isError && <Alert>{msg(act.error)}</Alert>}
      <ul className="divide-y divide-line text-sm">{p.snags.map((s: Any) => <li key={s.id} className="py-2">
        <span className="flex flex-wrap justify-between gap-2"><span>{s.description}{s.location ? ` · ${s.location}` : ""}{s.due_on && <span className="block text-xs text-muted">Target {fdate(s.due_on)}</span>}</span>
          <Badge tone={s.status === "Closed" ? "neutral" : "muted"}>{s.your_response === "accepted" ? "Closed · accepted by you" : s.your_response === "disputed" ? "Closed · you disputed" : s.status}</Badge></span>
        {s.can_respond && (disputing === s.id
          ? <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); act.mutate({ id: s.id, body: { response: "disputed", note } }); }}>
              <div className="min-w-0 flex-1"><TextInput label="What still isn’t right?" value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} /></div>
              <Button type="submit" variant="secondary" loading={act.isPending} disabled={!note.trim()}>Send</Button></form>
          : <span className="mt-2 flex gap-2"><Button loading={act.isPending} onClick={() => act.mutate({ id: s.id, body: { response: "accepted" } })}>Accept the fix</Button>
              <Button variant="ghost" onClick={() => setDisputing(s.id)}>It isn’t fixed</Button></span>)}
      </li>)}</ul></Card>}
  </>;
}

/** Warranties & Defects: what's covered until when, past complaints, and reporting a new one. */
export function Warranties() {
  const q = useCaseData("warranties"); const { caseId } = useParams(); const refresh = useRefresh("warranties");
  const [f, setF] = useState({ category: "", description: "", location: "", warranty_item_id: "" }); const [done, setDone] = useState<string | null>(null);
  const send = useMutation({ mutationFn: async () => (await papi.post(`/cases/${caseId}/defects`, { category: f.category, description: f.description, location: f.location || null, warranty_item_id: f.warranty_item_id ? Number(f.warranty_item_id) : null })).data,
    onSuccess: (d: Any) => { refresh(d); setDone(d.message); setF({ category: "", description: "", location: "", warranty_item_id: "" }); } });
  if (!q.data) return <Loading q={q} />;
  const w = q.data;
  return <><H1>Warranties &amp; Defects</H1>
    <Card title="Your warranties">{w.warranties.length === 0 ? <p className="text-sm text-muted">Warranty details will appear here once they’re set up for your project.</p> :
      <ul className="divide-y divide-line text-sm">{w.warranties.map((x: Any) => <li key={x.id} className="flex flex-wrap justify-between gap-2 py-2">
        <span><b>{x.name}</b>{x.provider ? ` · ${x.provider}` : ""}<span className="block text-xs text-muted">{x.period_months} months{x.start ? ` · ${fdate(x.start)} to ${fdate(x.end)}` : " · starts from possession"}</span></span>
        <Badge tone={x.in_warranty === false ? "muted" : "neutral"}>{x.in_warranty == null ? "Starts at possession" : x.in_warranty ? "Covered" : "Expired"}</Badge></li>)}</ul>}</Card>
    <Card title="Report a defect">
      {done && <p className="mb-3 rounded-lg bg-forest-50 p-3 text-sm" role="status">{done}</p>}
      {send.isError && <Alert>{msg(send.error)}</Alert>}
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e: FormEvent) => { e.preventDefault(); send.mutate(); }}>
        <SelectInput label="Type of problem" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}><option value="">Choose…</option>{w.categories.map((c: Any) => <option key={c.value} value={c.value}>{c.label}</option>)}</SelectInput>
        <TextInput label="Where in the flat?" value={f.location} onChange={(e) => setF({ ...f, location: e.target.value })} maxLength={120} />
        {w.warranties.length > 0 && <SelectInput label="Warranty it falls under (if you know)" value={f.warranty_item_id} onChange={(e) => setF({ ...f, warranty_item_id: e.target.value })}><option value="">Not sure</option>{w.warranties.map((x: Any) => <option key={x.id} value={x.id}>{x.name}</option>)}</SelectInput>}
        <div className="sm:col-span-2"><TextArea label="What’s wrong?" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} rows={3} maxLength={2000} /></div>
        <div><Button type="submit" loading={send.isPending} disabled={!f.category || f.description.trim().length < 5}>Report defect</Button></div>
      </form></Card>
    <Card title="Your defect complaints">{w.defects.length === 0 ? <p className="text-sm text-muted">None reported.</p> :
      <ul className="divide-y divide-line text-sm">{w.defects.map((d: Any) => <li key={d.number} className="flex flex-wrap justify-between gap-2 py-2">
        <span><b>{d.number}</b> · {d.category}{d.location ? ` · ${d.location}` : ""}<span className="block">{d.description}</span><span className="block text-xs text-muted">reported {fdate(d.reported_on)}{d.target_date ? ` · target ${fdate(d.target_date)}` : ""}{d.in_warranty === false ? " · outside warranty" : ""}</span></span>
        <Badge tone={d.status === "Closed" ? "neutral" : "gold"}>{d.status}</Badge></li>)}</ul>}</Card></>;
}

const STARS = [["5", "5 – Excellent"], ["4", "4 – Good"], ["3", "3 – Okay"], ["2", "2 – Poor"], ["1", "1 – Very poor"]] as const;

function FeedbackForm({ f }: { f: Any }) {
  const { caseId } = useParams(); const refresh = useRefresh("feedback");
  const [rating, setRating] = useState(""); const [comments, setComments] = useState("");
  const [unresolved, setUnresolved] = useState(false); const [detail, setDetail] = useState(""); const [done, setDone] = useState<string | null>(null);
  const send = useMutation({
    mutationFn: async () => (await papi.post(`/cases/${caseId}/feedback/${f.id}`, { rating: Number(rating), comments: comments || null, unresolved, unresolved_detail: unresolved ? detail : null })).data,
    onSuccess: (d) => { setDone(d.message); refresh(); },
  });
  if (done) return <p role="status" className="text-sm text-forest-800">{done}</p>;
  const submit = (e: FormEvent) => { e.preventDefault(); send.mutate(); };
  return (
    <form onSubmit={submit} className="mt-3 space-y-3" aria-label={`Feedback on your ${f.about}`}>
      {send.isError && <Alert>{msg(send.error)}</Alert>}
      <fieldset><legend className="mb-1 text-sm font-medium">How was it?</legend>
        <div className="flex flex-wrap gap-2">{STARS.map(([v, l]) => (
          <label key={v} className={`inline-flex min-h-11 cursor-pointer items-center rounded-lg px-3 text-sm ring-1 ${rating === v ? "bg-forest-900 text-white ring-forest-900" : "bg-white ring-line"}`}>
            <input type="radio" name={`rating-${f.id}`} value={v} checked={rating === v} onChange={() => setRating(v)} className="sr-only" />{l}</label>))}</div>
      </fieldset>
      <TextArea label="Anything you'd like to tell us? (optional)" value={comments} onChange={(e) => setComments(e.target.value)} rows={2} maxLength={2000} />
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={unresolved} onChange={(e) => setUnresolved(e.target.checked)} className="size-4" />Something is still not resolved</label>
      {unresolved && <TextArea label="What is still not resolved?" value={detail} onChange={(e) => setDetail(e.target.value)} rows={2} maxLength={2000} required />}
      <Button type="submit" loading={send.isPending} disabled={!rating || (unresolved && detail.trim().length < 3)}>Send feedback</Button>
    </form>
  );
}

export function Feedback() {
  const q = useCaseData("feedback");
  if (!q.data) return <Loading q={q} />;
  const items: Any[] = q.data; const waiting = items.filter((f) => !f.answered); const given = items.filter((f) => f.answered);
  return <>
    <H1>My Feedback</H1>
    <p className="text-sm text-muted">After important steps we ask how it went. Every answer is read by your CRM team, and anything still not right is followed up.</p>
    {items.length === 0 && <Card><p className="text-sm text-muted">Nothing to rate yet.</p></Card>}
    {waiting.map((f) => <Card key={f.id} title={`Your ${f.about}`}><p className="text-xs text-muted">{f.event} · asked {fdate(f.asked_on)}</p><FeedbackForm f={f} /></Card>)}
    {given.length > 0 && <Card title="Feedback you've given"><ul className="divide-y divide-line text-sm">{given.map((f) => (
      <li key={f.id} className="py-2"><p className="font-medium">Your {f.about} · {f.rating}/5</p>
        {f.comments && <p className="text-xs">{f.comments}</p>}
        {f.unresolved && <p className="text-xs">Still not resolved: {f.unresolved_detail}</p>}
        {f.being_reviewed && <Badge tone="gold">Being looked into</Badge>}</li>))}</ul></Card>}
  </>;
}
