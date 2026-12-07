import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileCheck2, Plus, Upload } from "lucide-react";
import { Alert, Badge, Button, Modal, TextInput, cx } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";

interface Entry {
  receipt_id: number; receipt_no: string; amount: number; deposited_on: string; status: "recorded" | "confirmed" | "bounced" | "reversed";
  ack_no: string; buyer_pan: string | null; financial_year: string; form16b_no: string | null; certificate: boolean; certificate_url: string | null; can_upload: boolean;
}
export interface Tds {
  ledger_exists: boolean; applicable?: boolean; rate?: number; threshold?: number; agreement_value?: number; principal_paid?: number;
  expected?: number; verified?: number; awaiting?: number; shortfall?: number; certificates_missing?: number;
  entries: Entry[]; buyer_pans: { name: string; pan: string }[]; can_record: boolean;
}

const today = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const num = (v: string) => Math.round(Number(v.replace(/[,₹\s]/g, "")) || 0);

function useTdsRefresh(caseId: number) {
  const qc = useQueryClient();
  return (d: Tds) => { qc.setQueryData(["tds", caseId], d); void qc.invalidateQueries({ queryKey: ["receipts", caseId] }); void qc.invalidateQueries({ queryKey: ["ledger", caseId] }); };
}

/** TDS under s.194-IA on the Receipts tab: what's expected, what's credited, and each Form 26QB / 16B. */
export function TdsPanel({ caseId }: { caseId: number }) {
  const q = useQuery({ queryKey: ["tds", caseId], queryFn: async () => (await api.get<Tds>(`/post-sales/cases/${caseId}/tds`)).data });
  const [open, setOpen] = useState<null | { kind: "record" } | { kind: "upload"; e: Entry }>(null);
  if (q.isPending || q.isError || !q.data.ledger_exists) return null;
  const d = q.data;
  const live = d.entries.filter((e) => e.status === "recorded" || e.status === "confirmed");
  return (
    <section aria-labelledby="tds-h" className="space-y-3 rounded-xl bg-white p-4 ring-1 ring-line">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 id="tds-h" className="font-semibold">TDS on the purchase (section 194-IA)</h3>
          <p className="text-xs text-muted">{d.applicable
            ? `The buyer deducts ${d.rate}% of each payment towards the agreement value, deposits it with Form 26QB and gives us Form 16B. Each deposit is credited to the stages like a payment once a finance approver checks the Form 16B.`
            : `Not required: the agreement value (${inr(d.agreement_value ?? 0)}) is below ${inr(d.threshold ?? 0)}. A buyer who deducted TDS anyway can still be credited.`}</p>
        </div>
        {d.can_record && <Button variant="secondary" onClick={() => setOpen({ kind: "record" })}><Plus className="size-4" aria-hidden />Record TDS</Button>}
      </div>
      {d.applicable && <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="TDS position">
        {([["Expected so far", d.expected!, `${d.rate}% of ${inr(d.principal_paid!)} paid`], ["Credited (confirmed)", d.verified!, null], ["Waiting for confirmation", d.awaiting!, null], ["Short", d.shortfall!, null]] as const).map(([l, n, hint]) => (
          <div key={l} className={cx("rounded-lg p-2.5 ring-1 ring-line", l === "Short" && n > 0 && "bg-danger-soft")}><dt className="text-xs text-muted">{l}</dt><dd className="font-semibold tabular-nums">{inr(n)}</dd>{hint && <dd className="text-xs text-muted">{hint}</dd>}</div>))}
      </dl>}
      {live.length > 0 && <ul className="divide-y divide-line text-sm" aria-label="TDS deposits">
        {d.entries.map((e) => (
          <li key={e.receipt_id} className={cx("flex flex-wrap items-center justify-between gap-2 py-2", (e.status === "bounced" || e.status === "reversed") && "text-muted line-through")}>
            <span><b className="tabular-nums">{inr(e.amount)}</b> · {e.receipt_no} · deposited {e.deposited_on} · FY {e.financial_year}
              <span className="block text-xs text-muted">Form 26QB {e.ack_no}{e.buyer_pan ? ` · PAN ${e.buyer_pan}` : ""}{e.form16b_no ? ` · Form 16B ${e.form16b_no}` : ""}</span></span>
            <span className="flex flex-wrap items-center gap-2">
              {e.status === "confirmed" ? <Badge tone="neutral">Credited</Badge> : e.status === "recorded" ? <Badge tone="gold">{e.certificate ? "Waiting for confirmation" : "Form 16B needed"}</Badge> : <Badge tone="muted">{e.status === "bounced" ? "Bounced" : "Reversed"}</Badge>}
              {e.certificate_url && <a href={e.certificate_url} target="_blank" rel="noopener" className="inline-flex items-center gap-1 text-forest-800 underline"><FileCheck2 className="size-4" aria-hidden />Form 16B</a>}
              {e.can_upload && <Button variant="ghost" onClick={() => setOpen({ kind: "upload", e })}><Upload className="size-4" aria-hidden />{e.certificate ? "Replace Form 16B" : "Upload Form 16B"}</Button>}
            </span>
          </li>))}
      </ul>}
      {open?.kind === "record" && <RecordTds d={d} caseId={caseId} onClose={() => setOpen(null)} />}
      {open?.kind === "upload" && <UploadCertificate e={open.e} caseId={caseId} onClose={() => setOpen(null)} />}
    </section>
  );
}

function RecordTds({ d, caseId, onClose }: { d: Tds; caseId: number; onClose: () => void }) {
  const done = useTdsRefresh(caseId); const toast = useToast();
  const [f, setF] = useState({ amount: d.shortfall ? String(d.shortfall) : "", deposited_on: today(), ack_no: "", buyer_pan: d.buyer_pans[0]?.pan ?? "", form16b_no: "" });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const act = useMutation({
    mutationFn: async () => (await api.post<Tds>(`/post-sales/cases/${caseId}/tds`, { amount: num(f.amount), deposited_on: f.deposited_on, ack_no: f.ack_no, buyer_pan: f.buyer_pan, form16b_no: f.form16b_no || null })).data,
    onSuccess: (r) => { done(r); toast(`TDS of ${inr(num(f.amount))} recorded; upload the Form 16B so it can be confirmed`); onClose(); },
  });
  return (
    <Modal title="Record TDS (Form 26QB)" onClose={onClose}>
      <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); act.mutate(); }}>
        <p className="text-xs text-muted">From the buyer’s Form 26QB challan. It’s credited to the oldest unpaid stages, like a payment.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <TextInput label="TDS amount (₹)" inputMode="numeric" value={f.amount} onChange={set("amount")} required />
          <TextInput label="Date deposited" type="date" value={f.deposited_on} max={today()} onChange={set("deposited_on")} required />
          <TextInput label="Form 26QB acknowledgement no." value={f.ack_no} onChange={set("ack_no")} required maxLength={20} />
          <div>
            <TextInput label="Buyer’s PAN" value={f.buyer_pan} onChange={set("buyer_pan")} required maxLength={10} list="tds-pans" autoCapitalize="characters" />
            <datalist id="tds-pans">{d.buyer_pans.map((p) => <option key={p.pan} value={p.pan}>{p.name}</option>)}</datalist>
          </div>
          <TextInput label="Form 16B certificate no. (if you have it)" value={f.form16b_no} onChange={set("form16b_no")} maxLength={30} />
        </div>
        {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
        <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={act.isPending} disabled={num(f.amount) <= 0 || !f.ack_no.trim() || !f.buyer_pan.trim()}>Record TDS</Button></div>
      </form>
    </Modal>
  );
}

function UploadCertificate({ e, caseId, onClose }: { e: Entry; caseId: number; onClose: () => void }) {
  const done = useTdsRefresh(caseId); const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [no, setNo] = useState(e.form16b_no ?? "");
  const act = useMutation({
    mutationFn: async () => {
      const fd = new FormData(); fd.append("file", file!); if (no.trim()) fd.append("form16b_no", no.trim());
      return (await api.post<Tds>(`/post-sales/cases/${caseId}/tds/${e.receipt_id}/certificate`, fd)).data;
    },
    onSuccess: (r) => { done(r); toast("Form 16B uploaded; a finance approver can now confirm the TDS"); onClose(); },
  });
  return (
    <Modal title={`Form 16B for ${inr(e.amount)} (${e.receipt_no})`} onClose={onClose}>
      <form className="space-y-3 text-sm" onSubmit={(ev: FormEvent) => { ev.preventDefault(); if (file) act.mutate(); }}>
        <p className="text-xs text-muted">The TDS certificate the buyer downloads from TRACES, as a PDF. Check that the amount ({inr(e.amount)}), PAN and acknowledgement ({e.ack_no}) match.</p>
        <label className="block"><span className="mb-1 block font-medium">Form 16B (PDF)</span>
          <input type="file" accept="application/pdf,.pdf" aria-label="Form 16B file" onChange={(ev) => setFile(ev.target.files?.[0] ?? null)} /></label>
        <TextInput label="Certificate no." value={no} onChange={(ev) => setNo(ev.target.value)} maxLength={30} />
        {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
        <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={act.isPending} disabled={!file}>Upload</Button></div>
      </form>
    </Modal>
  );
}
