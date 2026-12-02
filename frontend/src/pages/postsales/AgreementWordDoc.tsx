import { Download, FileText, Mail, RotateCcw } from "lucide-react";
import { Alert, Badge, Button } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { useAgreementDoc, useAgreementDocAction } from "../../hooks/useAgreementDoc";
import { errorMessage, formatDateTime } from "../../lib/api";

/** The agreement as a Word document: filled from the project's template, edited in the Word editor, sent to the customer. */
export function AgreementWordDoc({ caseId }: { caseId: number }) {
  const q = useAgreementDoc(caseId); const act = useAgreementDocAction(caseId); const toast = useToast();
  if (!q.data || !q.data.template_available) return null;
  const s = q.data; const latest = s.versions[0];
  return (
    <section aria-label="Agreement Word document" className="rounded-xl bg-white p-4 text-sm ring-1 ring-line">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Agreement (Word document) {latest && <Badge tone="neutral">Version {latest.version}</Badge>} {latest?.sent_at && <Badge tone="gold">Sent</Badge>}</h3>
        <span className="flex flex-wrap gap-2">
          {!latest && s.can_edit && <Button loading={act.isPending} onClick={() => act.mutate({ path: "/create", body: {} }, { onSuccess: () => toast("Draft created from the template") })}><FileText className="size-4" aria-hidden />Create draft from template</Button>}
          {latest && <a href={`/agreement-editor/${caseId}`} target="_blank" rel="noopener" className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-forest-900 px-3 text-sm font-medium text-white hover:bg-forest-800"><FileText className="size-4" aria-hidden />{s.can_edit ? "Open in Word editor" : "View in Word editor"}</a>}
          {latest?.pdf_url && <a href={latest.pdf_url} target="_blank" rel="noopener" className="inline-flex min-h-10 items-center gap-1.5 rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50"><FileText className="size-4" aria-hidden />View PDF</a>}
          {latest && <a href={latest.url} className="inline-flex min-h-10 items-center gap-1.5 rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50"><Download className="size-4" aria-hidden />Download Word</a>}
          {latest && s.can_send && <Button variant="secondary" loading={act.isPending} onClick={() => { if (window.confirm(`Email version ${latest.version} of the agreement to the customer as a PDF?`)) act.mutate({ path: "/send" }, { onSuccess: (d) => toast(d.message ?? "Sent") }); }}><Mail className="size-4" aria-hidden />Send to customer</Button>}
        </span>
      </div>
      {s.editor_problem && latest && <p className="mt-2 text-xs text-muted">{s.editor_problem}. Until then, use Download to edit in Word.</p>}
      {act.isError && <div className="mt-2"><Alert>{errorMessage(act.error)}</Alert></div>}
      {latest && !latest.pdf_url && <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg bg-paper p-2 text-xs">
        <span>{latest.pdf_error ?? "The PDF of this version isn’t ready yet."} The customer receives the PDF, so it’s needed before sending.</span>
        {s.can_edit && <Button variant="secondary" loading={act.isPending} onClick={() => act.mutate({ path: `/${latest.id}/pdf` }, { onSuccess: (d) => toast(d.message ?? "Done") })}>Make PDF</Button>}</div>}
      {!latest && <p className="mt-1 text-muted">The project’s agreement template is filled with this customer’s details (allottees, flat, areas, price and payment schedule). Fields the CRM doesn’t hold are left as ______ to complete in the editor.</p>}
      {s.versions.length > 0 && <ul aria-label="Versions" className="mt-3 divide-y divide-line text-xs">{s.versions.map((v) => (
        <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
          <span>Version {v.version} · {v.source === "template" ? "filled from the template" : "saved in the editor"}{v.by ? ` by ${v.by}` : ""} · {formatDateTime(v.created_at)}
            {v.sent_at && <span className="text-forest-800"> · sent to {v.sent_to} {formatDateTime(v.sent_at)}{v.sent_by ? ` by ${v.sent_by}` : ""}</span>}</span>
          <span className="flex gap-3">{v.pdf_url && <a href={v.pdf_url} target="_blank" rel="noopener" className="text-forest-800 underline">PDF</a>}<a href={v.url} className="text-forest-800 underline">Word</a></span>
        </li>))}</ul>}
      {latest && s.can_edit && <button type="button" className="mt-2 inline-flex items-center gap-1 text-xs text-muted underline" onClick={() => { if (window.confirm("Start again from the template? Your edits stay in the earlier versions.")) act.mutate({ path: "/create", body: { replace: true } }, { onSuccess: () => toast("New draft created from the template") }); }}>
        <RotateCcw className="size-3" aria-hidden />Start again from the template</button>}
    </section>
  );
}
