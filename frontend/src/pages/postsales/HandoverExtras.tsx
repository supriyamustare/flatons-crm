import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail, Upload } from "lucide-react";
import { Alert, Button, SelectInput, TextInput } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { useFolder } from "../../hooks/useCaseDocs";
import type { Folder } from "../../hooks/useCaseDocs";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";
import { useCurrentUser } from "../../hooks/useAuth";

/** Folders shown on the Handover tab: the customer's own papers and the bank's. */
const CATEGORIES = ["booking", "kyc", "agreements", "payments", "loan"];
const SENDERS = ["admin", "crm_manager", "postsales_exec", "finance", "legal"];

/** Customer & bank documents: open, upload, and send to the customer or the bank. */
export function CustomerBankDocuments({ caseId }: { caseId: number }) {
  const q = useFolder(caseId); const qc = useQueryClient(); const toast = useToast(); const me = useCurrentUser();
  const [cat, setCat] = useState(""); const [title, setTitle] = useState(""); const [file, setFile] = useState<File | null>(null);
  const up = useMutation({
    mutationFn: async () => { const fd = new FormData(); fd.append("category", cat); fd.append("doc_type", title.trim()); fd.append("title", title.trim()); fd.append("file", file!);
      return (await api.post<Folder>(`/post-sales/cases/${caseId}/documents`, fd)).data; },
    onSuccess: (d) => { qc.setQueryData(["case-docs", caseId], d); setTitle(""); setFile(null); toast("Document uploaded"); },
  });
  const send = useMutation({
    mutationFn: async ({ id, to }: { id: number; to: "customer" | "bank" }) => (await api.post<{ message: string }>(`/post-sales/documents/${id}/send`, { to })).data,
    onSuccess: (d) => toast(d.message),
  });
  if (!q.data) return null;
  const cats = CATEGORIES.map((k) => q.data!.categories.find((c) => c.key === k)).filter((c): c is NonNullable<typeof c> => !!c);  // always in this order
  const uploadable = cats.filter((c) => c.can_upload);
  const docs = q.data.documents.filter((d) => CATEGORIES.includes(d.category) && !["withdrawn", "rejected"].includes(d.approval));
  const canSend = SENDERS.includes(me.role);
  return (
    <section aria-label="Customer and bank documents" className="mt-4 rounded-xl bg-white p-5 text-sm ring-1 ring-line">
      <h3 className="mb-2 font-semibold">Customer &amp; bank documents</h3>
      {send.isError && <div className="mb-2"><Alert>{errorMessage(send.error)}</Alert></div>}
      {cats.map((c, n) => {
        const rows = docs.filter((d) => d.category === c.key);
        return (
          <div key={c.key} className="border-t border-line py-2 first:border-t-0">
            <p className="text-xs font-semibold text-muted">{n + 1}. {c.label.replace(/^\d+\s+/, "")}</p>
            {rows.length === 0 ? <p className="text-xs text-muted">No documents yet.</p> : <ul className="mt-1 space-y-1">{rows.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-2">
                <a href={`/api/post-sales/documents/${d.id}/file`} target="_blank" rel="noopener" className="text-forest-800 underline">{d.title}</a>
                {canSend && <span className="flex gap-1.5">
                  <Button variant="ghost" loading={send.isPending && send.variables?.id === d.id && send.variables.to === "customer"} onClick={() => { if (window.confirm(`Email “${d.title}” to the customer?`)) send.mutate({ id: d.id, to: "customer" }); }}><Mail className="size-4" aria-hidden />Send to customer</Button>
                  <Button variant="ghost" loading={send.isPending && send.variables?.id === d.id && send.variables.to === "bank"} onClick={() => { if (window.confirm(`Email “${d.title}” to the customer’s bank?`)) send.mutate({ id: d.id, to: "bank" }); }}><Mail className="size-4" aria-hidden />Send to bank</Button>
                </span>}
              </li>))}</ul>}
          </div>
        );
      })}
      {uploadable.length > 0 && <form aria-label="Upload a document" className="mt-3 grid gap-2 border-t border-line pt-3 sm:grid-cols-[1fr_1fr_auto]" onSubmit={(e: FormEvent) => { e.preventDefault(); up.mutate(); }}>
        {up.isError && <div className="sm:col-span-3"><Alert>{errorMessage(up.error)}</Alert></div>}
        <SelectInput label="Folder" value={cat} onChange={(e) => setCat(e.target.value)}><option value="">Choose…</option>{uploadable.map((c) => <option key={c.key} value={c.key}>{cats.indexOf(c) + 1}. {c.label.replace(/^\d+\s+/, "")}</option>)}</SelectInput>
        <TextInput label="Document name" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} placeholder="e.g. PAN card" />
        <div className="space-y-1.5"><label htmlFor="handover-file" className="block text-sm font-medium">File</label>
          <input id="handover-file" type="file" accept=".pdf,.jpg,.jpeg,.png,.docx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="block w-full text-xs file:mr-2 file:min-h-9 file:rounded-lg file:border-0 file:bg-forest-50 file:px-3" /></div>
        <div className="sm:col-span-3"><Button type="submit" loading={up.isPending} disabled={!cat || title.trim().length < 2 || !file}><Upload className="size-4" aria-hidden />Upload</Button></div>
      </form>}
    </section>
  );
}

/** Parking no. and cost for the customer's flat. */
export function ParkingInfo({ caseId }: { caseId: number }) {
  const q = useQuery({ queryKey: ["case-parking", caseId], queryFn: async () => (await api.get<{ parking_no: string | null; parking_cost: number; source: string }>(`/post-sales/cases/${caseId}/parking`)).data });
  if (!q.data) return null;
  return (
    <section aria-label="Parking" className="mt-4 rounded-xl bg-white p-5 text-sm ring-1 ring-line">
      <h3 className="mb-2 font-semibold">Parking</h3>
      <dl className="grid grid-cols-2 gap-3">
        <div><dt className="text-xs text-muted">Parking no.</dt><dd className="font-medium">{q.data.parking_no ?? "Not allotted"}</dd></div>
        <div><dt className="text-xs text-muted">Parking cost</dt><dd className="font-medium tabular-nums">{q.data.parking_cost ? inr(q.data.parking_cost) : "—"}</dd></div>
      </dl>
      <p className="mt-2 text-xs text-muted">From the flat’s {q.data.source}. Change it in Projects → the flat → Edit parking.</p>
    </section>
  );
}
