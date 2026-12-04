import { Download, FileText, Mail, RotateCcw } from "lucide-react";
import { Alert, Badge, Button, Modal, Spinner } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { useReceiptDoc, useReceiptDocAction } from "../../hooks/useReceiptDoc";
import { errorMessage, formatDateTime } from "../../lib/api";

const link = "inline-flex min-h-10 items-center gap-1.5 rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50";

/** A confirmed payment's receipt in the company's format: fill it, review and edit it in the Word editor, send the PDF. */
export function ReceiptDocDialog({ caseId, rid, receiptNo, onClose }: { caseId: number; rid: number; receiptNo: string; onClose: () => void }) {
  const q = useReceiptDoc(caseId, rid); const act = useReceiptDocAction(caseId, rid); const toast = useToast();
  const s = q.data; const latest = s?.versions[0];
  return (
    <Modal title={`Receipt document: ${receiptNo}`} onClose={onClose}>
      {!s ? (q.isError ? <Alert>{errorMessage(q.error)}</Alert> : <Spinner label="Loading" />) : (
        <section aria-label="Receipt document" className="space-y-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            {latest && <Badge tone="neutral">Version {latest.version}</Badge>}{latest?.sent_at && <Badge tone="gold">Sent</Badge>}
          </div>
          {!s.confirmed && <p className="text-muted">The receipt document is made once the payment is confirmed.</p>}
          {s.confirmed && !latest && <p className="text-muted">The company’s receipt format is filled with this payment: customer, flat, milestone split (consideration and GST), payment mode and instrument, amount in words and the developer’s details. Review it in the Word editor before sending.</p>}
          <div className="flex flex-wrap gap-2">
            {!latest && s.can_edit && <Button loading={act.isPending} onClick={() => act.mutate({ path: "/create", body: {} }, { onSuccess: () => toast("Receipt filled from the format") })}><FileText className="size-4" aria-hidden />Create receipt</Button>}
            {latest && <a href={`/receipt-editor/${caseId}/${rid}`} target="_blank" rel="noopener" className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-forest-900 px-3 text-sm font-medium text-white hover:bg-forest-800"><FileText className="size-4" aria-hidden />{s.can_edit ? "Review in Word editor" : "View in Word editor"}</a>}
            {latest?.pdf_url && <a href={latest.pdf_url} target="_blank" rel="noopener" className={link}><FileText className="size-4" aria-hidden />View PDF</a>}
            {latest && <a href={latest.url} className={link}><Download className="size-4" aria-hidden />Download Word</a>}
            {latest && s.can_send && <Button variant="secondary" loading={act.isPending} onClick={() => { if (window.confirm(`Email ${receiptNo} (version ${latest.version}) to the customer as a PDF?`)) act.mutate({ path: "/send" }, { onSuccess: (d) => toast(d.message ?? "Sent") }); }}><Mail className="size-4" aria-hidden />Send to customer</Button>}
          </div>
          {s.editor_problem && latest && <p className="text-xs text-muted">{s.editor_problem}. Until then, use Download to edit in Word.</p>}
          {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
          {latest && !latest.pdf_url && <div className="flex flex-wrap items-center gap-2 rounded-lg bg-paper p-2 text-xs">
            <span>{latest.pdf_error ?? "The PDF of this version isn’t ready yet."} The customer receives the PDF, so it’s needed before sending.</span>
            {s.can_edit && <Button variant="secondary" loading={act.isPending} onClick={() => act.mutate({ path: `/${latest.id}/pdf` }, { onSuccess: (d) => toast(d.message ?? "Done") })}>Make PDF</Button>}</div>}
          {s.versions.length > 0 && <ul aria-label="Versions" className="divide-y divide-line text-xs">{s.versions.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <span>Version {v.version} · {v.source === "template" ? "filled from the format" : "saved in the editor"}{v.by ? ` by ${v.by}` : ""} · {formatDateTime(v.created_at)}
                {v.sent_at && <span className="text-forest-800"> · sent to {v.sent_to} {formatDateTime(v.sent_at)}{v.sent_by ? ` by ${v.sent_by}` : ""}</span>}</span>
              <span className="flex gap-3">{v.pdf_url && <a href={v.pdf_url} target="_blank" rel="noopener" className="text-forest-800 underline">PDF</a>}<a href={v.url} className="text-forest-800 underline">Word</a></span>
            </li>))}</ul>}
          {latest && s.can_edit && <button type="button" className="inline-flex items-center gap-1 text-xs text-muted underline" onClick={() => { if (window.confirm("Fill the format again? Your edits stay in the earlier versions.")) act.mutate({ path: "/create", body: { replace: true } }, { onSuccess: () => toast("New version filled from the format") }); }}>
            <RotateCcw className="size-3" aria-hidden />Fill the format again</button>}
        </section>)}
    </Modal>
  );
}
