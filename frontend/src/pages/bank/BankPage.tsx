import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Landmark, RefreshCw, Upload } from "lucide-react";
import { Link } from "react-router";
import type { BadgeTone } from "../../components/ui";
import { Alert, Badge, Button, ErrorState, Modal, SelectInput, Spinner, TextArea, TextInput } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { useProjects } from "../../hooks/useLeads";
import { api, errorMessage } from "../../lib/api";

type Status = "unmatched" | "matched" | "ignored";
interface Txn {
  id: number; txn_date: string; narration: string; reference: string | null; amount: number; status: Status; match_method: string | null;
  receipt: { id: number; receipt_no: string; case_id: number; status: string } | null;
  suggested_receipt: { id: number; receipt_no: string; case_id: number } | null;
  case: { id: number; case_code: string; customer: string; unit: string } | null;
  suggestion: string | null; ignored_reason: string | null;
}
interface List { items: Txn[]; totals: Record<Status, { count: number; amount: number }>; can_act: boolean; can_reopen: boolean }
interface Candidates {
  receipts: { id: number; receipt_no: string; case_id: number; customer: string; unit: string; received_on: string; reference: string | null; status: string; days_apart: number }[];
  cases: { id: number; case_code: string; customer: string; unit: string; booking_code: string }[];
}

const money = (n: number) => `₹ ${n.toLocaleString("en-IN", { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 })}`;
const day = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
const TONE: Record<Status, BadgeTone> = { unmatched: "gold", matched: "solid", ignored: "muted" };

/** Bank reconciliation: import the project's bank statements and match each credit to a receipt (Stage 6). */
export function BankPage() {
  const projects = useProjects();
  const [pid, setPid] = useState<string>("");
  const project = pid || String(projects.data?.[0]?.id ?? "");
  const [status, setStatus] = useState<Status | "">("unmatched");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<null | { kind: "match" | "create" | "ignore" | "reopen"; t: Txn }>(null);
  const qc = useQueryClient(); const toast = useToast();
  const params = { project_id: project, ...(status ? { status } : {}), ...(q.trim() ? { q: q.trim() } : {}) };
  const list = useQuery({ queryKey: ["bank", params], enabled: !!project, queryFn: async () => (await api.get<List>("/bank/transactions", { params })).data });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["bank"] });
  const [file, setFile] = useState<File | null>(null);
  const up = useMutation({
    mutationFn: async () => { const f = new FormData(); f.append("project_id", project); f.append("file", file!); return (await api.post<{ message: string }>("/bank/statements", f)).data; },
    onSuccess: (r) => { toast(r.message); setFile(null); refresh(); },
  });
  const again = useMutation({
    mutationFn: async () => { const f = new FormData(); f.append("project_id", project); return (await api.post<{ message: string }>("/bank/rematch", f)).data; },
    onSuccess: (r) => { toast(r.message); refresh(); },
  });
  const d = list.data;
  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div><h1 className="font-display text-2xl text-forest-900 sm:text-3xl">Bank reconciliation</h1>
          <p className="text-sm text-muted">Import the collection account’s statement and match each credit to a customer’s receipt.</p></div>
        <div className="w-56"><SelectInput label="Project" value={project} onChange={(e) => setPid(e.target.value)}>
          {(projects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</SelectInput></div>
      </header>

      {d?.can_act && <form aria-label="Import a bank statement" className="flex flex-wrap items-end gap-3 rounded-xl bg-white p-4 ring-1 ring-line"
        onSubmit={(e: FormEvent) => { e.preventDefault(); if (file) up.mutate(); }}>
        <label className="text-sm"><span className="mb-1 block font-medium">Bank statement (CSV or Excel)</span>
          <input type="file" accept=".csv,.xlsx,.txt" aria-label="Bank statement file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="text-sm" /></label>
        <Button type="submit" loading={up.isPending} disabled={!file}><Upload className="size-4" aria-hidden />Import</Button>
        <Button type="button" variant="secondary" loading={again.isPending} onClick={() => again.mutate()}><RefreshCw className="size-4" aria-hidden />Match again</Button>
        <p className="w-full text-xs text-muted">Only credits are kept. Lines already imported are skipped, so overlapping statements are safe. A credit is matched automatically when a receipt has the same amount and its UTR or cheque number is in the line; otherwise a likely receipt or customer is suggested.</p>
        {up.isError && <div className="w-full"><Alert>{errorMessage(up.error)}</Alert></div>}
      </form>}

      {d && <div className="grid gap-3 sm:grid-cols-3" aria-label="Totals">
        {(["unmatched", "matched", "ignored"] as Status[]).map((s) => (
          <button key={s} type="button" onClick={() => setStatus(s)} aria-pressed={status === s}
            className={`rounded-xl p-4 text-left ring-1 ${status === s ? "bg-forest-50 ring-forest-700" : "bg-white ring-line"}`}>
            <p className="text-sm capitalize text-muted">{s}</p><p className="font-display text-2xl">{d.totals[s].count}</p><p className="text-sm">{money(d.totals[s].amount)}</p>
          </button>))}
      </div>}

      <div className="flex flex-wrap items-end gap-3">
        <div className="w-40"><SelectInput label="Show" value={status} onChange={(e) => setStatus(e.target.value as Status | "")}>
          <option value="">All</option><option value="unmatched">Unmatched</option><option value="matched">Matched</option><option value="ignored">Ignored</option></SelectInput></div>
        <div className="w-64"><TextInput label="Search narration or reference" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        {project && <a href={`/api/bank/transactions/export?${new URLSearchParams(params as Record<string, string>).toString()}`} className="inline-flex min-h-10 items-center gap-1.5 rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50"><Download className="size-4" aria-hidden />Export CSV</a>}
      </div>

      {!project ? <p className="text-muted">Add a project first.</p> : list.isPending ? <Spinner label="Loading" /> : list.isError ? <ErrorState message={errorMessage(list.error)} onRetry={() => void list.refetch()} /> :
        d!.items.length === 0 ? <div className="rounded-xl bg-white p-8 text-center ring-1 ring-line"><Landmark className="mx-auto size-8 text-muted" aria-hidden /><p className="mt-2 text-muted">No {status || ""} bank transactions{q ? " for this search" : ""}.</p></div> : (
          <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-line">
            <table className="w-full text-sm"><caption className="sr-only">Bank transactions</caption>
              <thead className="text-xs text-muted"><tr>{["Date", "Narration", "Reference", "Amount", "Status", ""].map((h, i) => <th key={i} scope="col" className={`px-3 py-2 font-normal ${i === 3 ? "text-right" : "text-left"}`}>{h}</th>)}</tr></thead>
              <tbody>{d!.items.map((t) => (
                <tr key={t.id} className="border-t border-line align-top">
                  <td className="px-3 py-2.5 whitespace-nowrap">{day(t.txn_date)}</td>
                  <th scope="row" className="max-w-md px-3 py-2.5 text-left font-normal break-words">{t.narration}</th>
                  <td className="px-3 py-2.5 font-mono text-xs">{t.reference ?? "—"}</td>
                  <td className="px-3 py-2.5 text-right font-medium tabular-nums">{money(t.amount)}</td>
                  <td className="px-3 py-2.5">
                    <Badge tone={TONE[t.status]}>{t.status === "matched" ? (t.match_method === "auto" ? "Matched (auto)" : "Matched") : t.status === "ignored" ? "Ignored" : "Unmatched"}</Badge>
                    {t.receipt && <span className="mt-1 block text-xs"><Link to={`/post-sales/${t.receipt.case_id}?tab=receipts`} className="text-forest-800 underline">{t.receipt.receipt_no}</Link>{t.case ? ` · ${t.case.customer} · ${t.case.unit}` : ""}{t.receipt.status === "recorded" ? " · awaiting confirmation" : ""}</span>}
                    {t.status === "unmatched" && t.suggestion && <span className="mt-1 block text-xs text-muted">Suggested: {t.suggestion}{t.case ? ` (${t.case.customer}, ${t.case.unit})` : ""}</span>}
                    {t.ignored_reason && <span className="mt-1 block text-xs text-muted">{t.ignored_reason}</span>}
                  </td>
                  <td className="px-3 py-2.5"><span className="flex flex-wrap justify-end gap-1">
                    {t.status === "unmatched" && d!.can_act && <>
                      <Button variant="secondary" onClick={() => setOpen({ kind: "match", t })}>Match…</Button>
                      <Button variant="ghost" onClick={() => setOpen({ kind: "create", t })}>Create receipt…</Button>
                      <Button variant="ghost" onClick={() => setOpen({ kind: "ignore", t })}>Ignore…</Button></>}
                    {t.status !== "unmatched" && d!.can_reopen && <Button variant="ghost" onClick={() => setOpen({ kind: "reopen", t })}>Reopen…</Button>}
                  </span></td>
                </tr>))}</tbody>
            </table>
          </div>)}
      {open && <Action open={open} onClose={() => setOpen(null)} onDone={(m) => { toast(m); setOpen(null); refresh(); }} />}
    </div>
  );
}

function Action({ open, onClose, onDone }: { open: { kind: "match" | "create" | "ignore" | "reopen"; t: Txn }; onClose: () => void; onDone: (msg: string) => void }) {
  const { kind, t } = open;
  const needs = kind === "match" || kind === "create";
  const c = useQuery({ queryKey: ["bank-cands", t.id], enabled: needs, queryFn: async () => (await api.get<Candidates>(`/bank/transactions/${t.id}/candidates`)).data });
  const [receipt, setReceipt] = useState<number | null>(t.suggested_receipt?.id ?? null);
  const [caseId, setCaseId] = useState<string>(String(t.case?.id ?? ""));
  const [source, setSource] = useState("own");
  const [reason, setReason] = useState("");
  const act = useMutation({
    mutationFn: async () => {
      const url = `/bank/transactions/${t.id}/${kind === "create" ? "create-receipt" : kind}`;
      const body = kind === "match" ? { receipt_id: receipt } : kind === "create" ? { case_id: Number(caseId), source } : { reason };
      return (await api.post<Txn>(url, body)).data;
    },
    onSuccess: (r) => onDone(kind === "match" ? `Matched to ${r.receipt?.receipt_no}` : kind === "create" ? `Receipt ${r.receipt?.receipt_no} recorded; a finance approver confirms it` : kind === "ignore" ? "Ignored" : "Reopened"),
  });
  const title = { match: "Match to a receipt", create: "Create a receipt from this credit", ignore: "Ignore this credit", reopen: "Reopen this transaction" }[kind];
  const ready = kind === "match" ? receipt != null : kind === "create" ? !!caseId : reason.trim().length >= 3;
  return (
    <Modal title={title} onClose={onClose}>
      <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); if (ready) act.mutate(); }}>
        <p className="rounded-lg bg-paper p-2">{day(t.txn_date)} · <b>{money(t.amount)}</b> · {t.reference ?? "no reference"}<span className="block text-xs text-muted">{t.narration}</span></p>
        {needs && c.isPending && <Spinner label="Loading" />}
        {kind === "match" && c.data && (c.data.receipts.length === 0 ? <p className="text-muted">No open receipt of {money(t.amount)} in this project. Record the receipt on the customer’s Receipts tab, or use Create receipt.</p> : (
          <fieldset><legend className="mb-1 font-medium">Receipts of the same amount (nearest date first)</legend>
            <ul className="max-h-64 space-y-1 overflow-auto">{c.data.receipts.map((r) => (
              <li key={r.id}><label className="flex cursor-pointer items-start gap-2 rounded-lg p-2 ring-1 ring-line hover:bg-forest-50">
                <input type="radio" name="receipt" checked={receipt === r.id} onChange={() => setReceipt(r.id)} className="mt-1" />
                <span><b>{r.receipt_no}</b> · {r.customer} · {r.unit}<span className="block text-xs text-muted">{day(r.received_on)} ({r.days_apart} day{r.days_apart === 1 ? "" : "s"} apart) · {r.reference ?? "no reference"} · {r.status === "recorded" ? "awaiting confirmation" : "confirmed"}</span></span>
              </label></li>))}</ul></fieldset>))}
        {kind === "create" && c.data && <>
          <SelectInput label="Customer" value={caseId} onChange={(e) => setCaseId(e.target.value)} required>
            <option value="">Choose…</option>{c.data.cases.map((x) => <option key={x.id} value={x.id}>{x.customer} · {x.unit} · {x.case_code}</option>)}</SelectInput>
          <SelectInput label="Paid from" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="own">Customer’s own funds</option><option value="loan">Loan disbursement</option><option value="gst">GST</option></SelectInput>
          <p className="text-xs text-muted">The receipt takes the credit’s amount, date and reference, is matched oldest stage first, and waits for a finance approver’s confirmation like any receipt.</p></>}
        {(kind === "ignore" || kind === "reopen") && <TextArea label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} maxLength={300}
          hint={kind === "ignore" ? "e.g. bank interest, charge reversal, transfer between own accounts" : undefined} />}
        {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
        <div className="flex justify-end gap-2"><Button variant="secondary" type="button" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={act.isPending} disabled={!ready}>{{ match: "Match", create: "Create receipt", ignore: "Ignore", reopen: "Reopen" }[kind]}</Button></div>
      </form>
    </Modal>
  );
}
