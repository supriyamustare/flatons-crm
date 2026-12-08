import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import axios from "axios";
import { useParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Badge, Button, SelectInput, TextArea, TextInput, cx } from "../components/ui";
import { msg } from "./shared";
import type { Any } from "./shared";

/** The onboarding link's own client (its session cookie is scoped to /api/onboarding). */
export const oapi = axios.create({ baseURL: "/api/onboarding", withCredentials: true });

const Box = ({ title, children, note }: { title: string; children: ReactNode; note?: string }) => (
  <section aria-label={title} className="rounded-2xl bg-white p-5 ring-1 ring-line">
    <h2 className="text-base font-semibold">{title}</h2>{note && <p className="mt-1 text-xs text-muted">{note}</p>}<div className="mt-3">{children}</div>
  </section>
);
const STATUS: Record<string, [string, "gold" | "neutral" | "muted"]> = {
  otp_verification: ["Waiting for verification", "muted"], documents_pending: ["In progress", "gold"], clarification_required: ["Clarification needed", "gold"],
  under_review: ["With our team for review", "neutral"], approved: ["Approved", "neutral"], not_started: ["Not started", "muted"],
};

/** /portal/onboarding/:token — verify with a code, then check details, add joint purchasers, upload KYC, consent, submit. */
export function Onboarding() {
  const { token } = useParams();
  const info = useQuery({ queryKey: ["onboarding", token], retry: false, queryFn: async () => (await oapi.get<Any>(`/${token}`)).data });
  const [verifiedNow, setVerifiedNow] = useState(false);
  return (
    <div className="min-h-screen bg-paper">
      <header className="border-b border-line bg-white"><div className="mx-auto max-w-3xl px-4 py-3 font-display text-xl text-forest-900">Flatons</div></header>
      <main className="mx-auto max-w-3xl space-y-4 px-4 py-6">
        {info.isError ? <Alert>{msg(info.error, "This link isn't valid any more. Please ask your relationship executive for a new one.")}</Alert>
          : !info.data ? <div className="h-40 animate-pulse rounded-2xl bg-white" />
          : <>
            <h1 className="font-display text-2xl text-forest-900">Welcome, {info.data.first_name}</h1>
            <p className="text-sm text-muted">Complete your onboarding for {info.data.project} · Unit {info.data.unit}</p>
            {info.data.signed_in || verifiedNow ? <Steps token={token!} /> : <Verify token={token!} info={info.data} onDone={() => setVerifiedNow(true)} />}
          </>}
      </main>
    </div>
  );
}

function Verify({ token, info, onDone }: { token: string; info: Any; onDone: () => void }) {
  const [channel, setChannel] = useState<"email" | "sms">(info.email_verified && info.mobile_required ? "sms" : "email");
  const [code, setCode] = useState(""); const [sent, setSent] = useState<string | null>(null);
  const ask = useMutation({ mutationFn: async () => (await oapi.post(`/${token}/code`, { channel })).data, onSuccess: (d: Any) => setSent(d.message) });
  const check = useMutation({
    mutationFn: async () => (await oapi.post(`/${token}/verify`, { channel, code })).data,
    onSuccess: (d: Any) => { if (d.verified) onDone(); else { setChannel("sms"); setCode(""); setSent(null); } },
  });
  return (
    <Box title={channel === "email" ? "Verify your email" : "Verify your mobile"} note="For your security we send a one-time code. Never share it with anyone.">
      <p className="text-sm">We'll send a 6-digit code to <b>{channel === "email" ? info.email : info.mobile}</b>.</p>
      {(ask.isError || check.isError) && <div className="mt-2"><Alert>{msg(ask.error ?? check.error)}</Alert></div>}
      {sent && <p className="mt-2 rounded-lg bg-forest-50 p-2 text-sm" role="status">{sent}</p>}
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <Button variant={sent ? "secondary" : "primary"} loading={ask.isPending} onClick={() => ask.mutate()}>{sent ? "Send again" : "Send me a code"}</Button>
        {sent && <form className="flex flex-wrap items-end gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); check.mutate(); }}>
          <div className="w-40"><TextInput label="6-digit code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></div>
          <Button type="submit" loading={check.isPending} disabled={code.length !== 6}>Verify</Button></form>}
      </div>
    </Box>
  );
}

function useDetails(token: string) {
  return useQuery({ queryKey: ["onboarding", token, "details"], queryFn: async () => (await oapi.get<Any>(`/${token}/details`)).data });
}
function useSave(token: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ method = "post", path, body }: { method?: "post" | "put" | "delete"; path: string; body?: Any }) =>
      (method === "delete" ? await oapi.delete(`/${token}${path}`) : await oapi[method](`/${token}${path}`, body)).data,
    onSuccess: (d: Any) => qc.setQueryData(["onboarding", token, "details"], d),
  });
}

function Steps({ token }: { token: string }) {
  const q = useDetails(token);
  const submit = useSave(token);
  if (q.isError) return <Alert>{msg(q.error)}</Alert>;
  if (!q.data) return <div className="h-40 animate-pulse rounded-2xl bg-white" />;
  const d = q.data;
  const [label, tone] = STATUS[d.status] ?? [d.status, "muted"];
  return <>
    <p>Status: <Badge tone={tone}>{label}</Badge></p>
    {d.clarification_reason && <Alert>Our team needs a clarification: {d.clarification_reason}</Alert>}
    {(d.status === "under_review" || d.status === "approved") && <p className="rounded-2xl bg-forest-50 p-4 text-sm" role="status">Thank you. Your details and documents {d.status === "approved" ? "have been approved" : "are with our team for review"}. We'll contact you if anything else is needed.</p>}
    <Details d={d} token={token} />
    <Purchasers d={d} token={token} />
    <Documents d={d} token={token} />
    <Preferences d={d} token={token} />
    {d.can_edit && <Box title="Submit">
      {submit.isError && <div className="mb-2"><Alert>{msg(submit.error)}</Alert></div>}
      <p className="text-sm">When everything above is done, send it to our team for review.</p>
      <Button className="mt-3" loading={submit.isPending} onClick={() => submit.mutate({ path: "/submit" })}>Submit for review</Button>
    </Box>}
  </>;
}

function Details({ d, token }: { d: Any; token: string }) {
  const save = useSave(token);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [correcting, setCorrecting] = useState<string | null>(null);
  const [fix, setFix] = useState({ new_value: "", note: "" }); const [done, setDone] = useState<string | null>(null);
  const fields = ["legal_name", "date_of_birth", "pan", "mobile", "email", "correspondence_address", "permanent_address", "ownership_pct"].filter((k) => k !== "ownership_pct" || d.profile.ownership_type === "joint");
  const filled = (k: string) => d.locked.includes(k);
  const fillable = fields.filter((k) => !filled(k) && !["mobile", "email"].includes(k));
  return (
    <Box title="1. Your details" note="These came from your booking. If something already shown is wrong, request a correction: we verify it before changing it.">
      {(save.isError) && <div className="mb-2"><Alert>{msg(save.error)}</Alert></div>}
      {done && <p className="mb-2 rounded-lg bg-forest-50 p-2 text-sm" role="status">{done}</p>}
      <dl className="divide-y divide-line text-sm">{fields.map((k) => <div key={k} className="grid gap-1 py-2 sm:grid-cols-[13rem_1fr]">
        <dt className="text-muted">{d.field_labels[k]}</dt>
        <dd>{filled(k) ? <span className="flex flex-wrap items-center justify-between gap-2"><span>{String(d.profile[k])}</span>
            {d.can_edit && <button type="button" className="text-xs text-forest-800 underline" onClick={() => { setCorrecting(k); setFix({ new_value: "", note: "" }); }}>Request a correction</button>}</span>
          : d.can_edit && fillable.includes(k) ? (k.endsWith("address")
            ? <TextArea label={d.field_labels[k]} rows={2} value={draft[k] ?? ""} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
            : <TextInput label={d.field_labels[k]} type={k === "date_of_birth" ? "date" : "text"} value={draft[k] ?? ""} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />)
          : <span className="text-muted">—</span>}</dd></div>)}</dl>
      {d.can_edit && fillable.some((k) => draft[k]?.trim()) && <Button className="mt-2" variant="secondary" loading={save.isPending}
        onClick={() => save.mutate({ method: "put", path: "/details", body: Object.fromEntries(fillable.filter((k) => draft[k]?.trim()).map((k) => [k, draft[k].trim()])) }, { onSuccess: () => setDraft({}) })}>Save details</Button>}
      {correcting && <form className="mt-3 space-y-2 rounded-lg bg-paper p-3" onSubmit={(e: FormEvent) => { e.preventDefault();
        save.mutate({ path: "/corrections", body: { field: correcting, new_value: fix.new_value.trim(), note: fix.note.trim() || null } }, { onSuccess: (r: Any) => { setDone(r.message); setCorrecting(null); } }); }}>
        <p className="text-sm font-medium">Correction to {d.field_labels[correcting].toLowerCase()}</p>
        <TextInput label="What it should be" value={fix.new_value} onChange={(e) => setFix({ ...fix, new_value: e.target.value })} maxLength={500} />
        <TextInput label="Note (optional)" value={fix.note} onChange={(e) => setFix({ ...fix, note: e.target.value })} maxLength={500} hint="e.g. as on my PAN card" />
        <div className="flex gap-2"><Button type="submit" loading={save.isPending} disabled={!fix.new_value.trim()}>Send correction</Button><Button type="button" variant="ghost" onClick={() => setCorrecting(null)}>Cancel</Button></div>
      </form>}
      {d.corrections.length > 0 && <ul className="mt-3 text-xs text-muted">{d.corrections.map((c: Any) => <li key={c.number}>{c.number} · {c.title} · {c.open ? "being checked" : "done"}</li>)}</ul>}
      {d.can_edit && <label className="mt-3 flex items-start gap-2 text-sm"><input type="checkbox" className="mt-0.5 size-4 accent-forest-900" checked={d.details_confirmed}
        disabled={d.details_confirmed} onChange={() => save.mutate({ method: "put", path: "/details", body: { confirm_details: true } })} />
        The details shown are correct, apart from any corrections I've requested.</label>}
    </Box>
  );
}

function Purchasers({ d, token }: { d: Any; token: string }) {
  const save = useSave(token);
  const empty = { name: "", relation: "", date_of_birth: "", pan: "", mobile: "", email: "", ownership_pct: "" };
  const [f, setF] = useState(empty); const [open, setOpen] = useState(false);
  const v = (x: string) => x.trim() || null;
  return (
    <Box title="2. Joint purchasers" note="Anyone buying the flat with you, and each person's share.">
      {save.isError && <div className="mb-2"><Alert>{msg(save.error)}</Alert></div>}
      {d.co_applicants.length === 0 ? <p className="text-sm text-muted">None.</p> : <ul className="divide-y divide-line text-sm" aria-label="Joint purchasers">{d.co_applicants.map((c: Any) => (
        <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2"><span><b>{c.name}</b>{c.relation ? ` · ${c.relation}` : ""}{c.ownership_pct ? ` · ${c.ownership_pct}% share` : ""}{c.pan ? ` · PAN ${c.pan}` : ""}</span>
          {c.can_remove && <Button variant="ghost" onClick={() => save.mutate({ method: "delete", path: `/co-applicants/${c.id}` })}>Remove</Button>}</li>))}</ul>}
      {d.can_edit && (open ? <form className="mt-3 grid gap-3 rounded-lg bg-paper p-3 sm:grid-cols-2" onSubmit={(e: FormEvent) => { e.preventDefault();
          save.mutate({ path: "/co-applicants", body: { name: f.name.trim(), relation: v(f.relation), date_of_birth: v(f.date_of_birth), pan: v(f.pan), mobile: v(f.mobile), email: v(f.email), ownership_pct: v(f.ownership_pct) } },
            { onSuccess: () => { setF(empty); setOpen(false); } }); }}>
          <TextInput label="Full name (as on PAN)" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} maxLength={200} />
          <TextInput label="Relation to you" value={f.relation} onChange={(e) => setF({ ...f, relation: e.target.value })} maxLength={60} />
          <TextInput label="Date of birth" type="date" value={f.date_of_birth} onChange={(e) => setF({ ...f, date_of_birth: e.target.value })} />
          <TextInput label="PAN" value={f.pan} onChange={(e) => setF({ ...f, pan: e.target.value })} maxLength={10} />
          <TextInput label="Mobile" type="tel" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} maxLength={15} />
          <TextInput label="Email" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} maxLength={254} />
          <TextInput label="Share (%)" inputMode="decimal" value={f.ownership_pct} onChange={(e) => setF({ ...f, ownership_pct: e.target.value })} />
          <div className="flex items-end gap-2"><Button type="submit" loading={save.isPending} disabled={f.name.trim().length < 2}>Add</Button><Button type="button" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button></div>
        </form> : <Button className="mt-3" variant="secondary" onClick={() => setOpen(true)}>Add a joint purchaser</Button>)}
    </Box>
  );
}

function Documents({ d, token }: { d: Any; token: string }) {
  const people = Array.from(new Set(d.requirements.map((r: Any) => r.applicant))) as string[];
  return (
    <Box title="3. KYC documents" note="Clear photos or scans (PDF, JPG or PNG, up to 10 MB). Make sure every corner is visible and the name matches.">
      {people.map((who) => <div key={who} className="mb-3"><h3 className="text-sm font-semibold">{who}</h3>
        <ul className="divide-y divide-line">{d.requirements.filter((r: Any) => r.applicant === who).map((r: Any) => <Requirement key={`${r.applicant_id}-${r.key}`} r={r} d={d} token={token} />)}</ul></div>)}
    </Box>
  );
}

function Requirement({ r, d, token }: { r: Any; d: Any; token: string }) {
  const qc = useQueryClient();
  const [type, setType] = useState(r.accepted[0].value); const [file, setFile] = useState<File | null>(null); const [expiry, setExpiry] = useState("");
  const up = useMutation({
    mutationFn: async () => { const fd = new FormData(); fd.append("doc_type", type); fd.append("file", file!); if (r.applicant_id) fd.append("applicant_id", String(r.applicant_id)); if (expiry) fd.append("expiry_date", expiry);
      return (await oapi.post(`/${token}/kyc`, fd)).data; },
    onSuccess: (x: Any) => { qc.setQueryData(["onboarding", token, "details"], x); setFile(null); },
  });
  const statusLabel: Record<string, string> = { missing: "Needed", pending: "Uploaded", verified: "Verified", rejected: "Please upload again", expired: "Expired" };
  const canUpload = d.can_edit && r.status !== "verified";
  return (
    <li className="py-2.5 text-sm">
      <span className="flex flex-wrap items-center justify-between gap-2"><span>{r.label}</span><Badge tone={r.status === "verified" || r.status === "pending" ? "neutral" : "gold"}>{statusLabel[r.status] ?? r.status}</Badge></span>
      {r.note && <p className="mt-1 text-xs text-danger">Not accepted: {r.note}</p>}
      {canUpload && <form className={cx("mt-2 flex flex-wrap items-end gap-2")} onSubmit={(e: FormEvent) => { e.preventDefault(); if (file) up.mutate(); }}>
        {r.accepted.length > 1 && <div className="w-56"><SelectInput label="Document" value={type} onChange={(e) => setType(e.target.value)}>{r.accepted.map((a: Any) => <option key={a.value} value={a.value}>{a.label}</option>)}</SelectInput></div>}
        {["passport", "driving_licence"].includes(type) && <div className="w-40"><TextInput label="Valid until" type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} /></div>}
        <label className="text-xs"><span className="sr-only">File for {r.label} ({r.applicant})</span>
          <input type="file" accept="application/pdf,image/jpeg,image/png" aria-label={`File for ${r.label} (${r.applicant})`} onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
        <Button type="submit" variant="secondary" loading={up.isPending} disabled={!file}>{r.status === "missing" ? "Upload" : "Replace"}</Button>
        {up.isError && <span className="w-full"><Alert>{msg(up.error)}</Alert></span>}
      </form>}
    </li>
  );
}

function Preferences({ d, token }: { d: Any; token: string }) {
  const save = useSave(token);
  const p = d.profile;
  const [f, setF] = useState({ preferred_language: p.preferred_language ?? "", communication_needs: p.communication_needs ?? "", contact_email: p.contact_email, contact_sms: p.contact_sms,
    contact_whatsapp: p.contact_whatsapp, nominee_name: p.nominee_name ?? "", nominee_relation: p.nominee_relation ?? "", nominee_mobile: p.nominee_mobile ?? "",
    consent_portal: d.consents.portal, consent_electronic: d.consents.electronic, consent_data: d.consents.data });
  const [saved, setSaved] = useState(false);
  const box = (k: keyof typeof f, label: string) => <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-0.5 size-4 accent-forest-900" checked={!!f[k]} disabled={!d.can_edit}
    onChange={(e) => setF({ ...f, [k]: e.target.checked })} />{label}</label>;
  const v = (x: string) => x.trim() || null;
  return (
    <Box title="4. Preferences and consents">
      {save.isError && <div className="mb-2"><Alert>{msg(save.error)}</Alert></div>}
      <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); setSaved(false);
        save.mutate({ method: "put", path: "/details", body: { ...f, preferred_language: v(f.preferred_language), communication_needs: v(f.communication_needs), nominee_name: v(f.nominee_name),
          nominee_relation: v(f.nominee_relation), nominee_mobile: v(f.nominee_mobile) } }, { onSuccess: () => setSaved(true) }); }}>
        <div className="grid gap-3 sm:grid-cols-2">
          <TextInput label="Preferred language" value={f.preferred_language} onChange={(e) => setF({ ...f, preferred_language: e.target.value })} disabled={!d.can_edit} maxLength={40} />
          <TextInput label="Any accessibility or communication needs" value={f.communication_needs} onChange={(e) => setF({ ...f, communication_needs: e.target.value })} disabled={!d.can_edit} maxLength={300} />
          <TextInput label="Nominee name (optional)" value={f.nominee_name} onChange={(e) => setF({ ...f, nominee_name: e.target.value })} disabled={!d.can_edit} maxLength={150} />
          <TextInput label="Nominee relation" value={f.nominee_relation} onChange={(e) => setF({ ...f, nominee_relation: e.target.value })} disabled={!d.can_edit} maxLength={60} />
          <TextInput label="Nominee mobile" type="tel" value={f.nominee_mobile} onChange={(e) => setF({ ...f, nominee_mobile: e.target.value })} disabled={!d.can_edit} maxLength={15} />
        </div>
        <fieldset className="space-y-1"><legend className="text-sm font-medium">Contact me by</legend>{box("contact_email", "Email")}{box("contact_sms", "SMS")}{box("contact_whatsapp", "WhatsApp")}</fieldset>
        <fieldset className="space-y-1"><legend className="text-sm font-medium">Consents</legend>
          {box("consent_data", "I consent to my personal data and documents being processed for this purchase (required)")}
          {box("consent_electronic", "I agree to receive communication and documents electronically")}
          {box("consent_portal", "I'd like access to the customer portal")}</fieldset>
        {d.can_edit && <div className="flex items-center gap-2"><Button type="submit" variant="secondary" loading={save.isPending}>Save</Button>{saved && <span className="text-sm text-muted" role="status">Saved</span>}</div>}
      </form>
    </Box>
  );
}
