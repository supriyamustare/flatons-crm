import { Download, FileText, RotateCcw } from "lucide-react";
import { Alert, Badge, Button, Modal, Spinner } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { useDemandDoc, useDemandDocAction } from "../../hooks/useDemandDoc";
import { errorMessage, formatDateTime } from "../../lib/api";

const link = "inline-flex min-h-10 items-center gap-1.5 rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50";

/** The demand letter in the company's format (Demand & Tax Invoice): made when the demand is approved, made again as
 * of the day it's sent (unless edited here), and emailed as a PDF with the architect's certificate. */
export function DemandDocDialog({ caseId, did, demandNo, onClose }: { caseId: number; did: number; demandNo: string; onClose: () => void }) {
  const q = useDemandDoc(caseId, did); const act = useDemandDocAction(caseId, did); const toast = useToast();
  const s = q.data; const latest = s?.versions[0];
  return (
    <Modal title={`Demand letter: ${demandNo}`} onClose={onClose}>
      {!s ? (q.isError ? <Alert>{errorMessage(q.error)}</Alert> : <Spinner label="Loading" />) : (
        <section aria-label="Demand letter" className="space-y-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            {latest && <Badge tone="neutral">Version {latest.version}</Badge>}{latest?.source === "edited" && <Badge tone="gold">Edited</Badge>}
          </div>
          <p className="text-muted">The company’s Demand &amp; Tax Invoice, filled with this customer’s principal (A), CGST and SGST (B) and interest on late payment (C). It’s made again as of the day the demand is sent, unless you edit it here; the customer gets it as a PDF with the architect’s certificate.</p>
          <div className="flex flex-wrap gap-2">
            {!latest && s.can_edit && <Button loading={act.isPending} onClick={() => act.mutate({ path: "/create", body: {} }, { onSuccess: () => toast("Letter filled from the format") })}><FileText className="size-4" aria-hidden />Create letter</Button>}
            {latest && <a href={`/demand-editor/${caseId}/${did}`} target="_blank" rel="noopener" className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-forest-900 px-3 text-sm font-medium text-white hover:bg-forest-800"><FileText className="size-4" aria-hidden />{s.can_edit ? "Review in Word editor" : "View in Word editor"}</a>}
            {latest?.pdf_url && <a href={latest.pdf_url} target="_blank" rel="noopener" className={link}><FileText className="size-4" aria-hidden />View PDF</a>}
            {latest && <a href={latest.url} className={link}><Download className="size-4" aria-hidden />Download Word</a>}
          </div>
          {s.editor_problem && latest && <p className="text-xs text-muted">{s.editor_problem}. Until then, use Download to edit in Word.</p>}
          {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
          {latest && !latest.pdf_url && <div className="flex flex-wrap items-center gap-2 rounded-lg bg-paper p-2 text-xs">
            <span>{latest.pdf_error ?? "The PDF of this version isn’t ready yet."} The demand can’t be sent without it.</span>
            {s.can_edit && <Button variant="secondary" loading={act.isPending} onClick={() => act.mutate({ path: `/${latest.id}/pdf` }, { onSuccess: (d) => toast(d.message ?? "Done") })}>Make PDF</Button>}</div>}
          {s.versions.length > 0 && <ul aria-label="Versions" className="divide-y divide-line text-xs">{s.versions.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <span>Version {v.version} · {v.source === "template" ? "filled from the format" : "saved in the editor"}{v.by ? ` by ${v.by}` : ""} · {formatDateTime(v.created_at)}</span>
              <span className="flex gap-3">{v.pdf_url && <a href={v.pdf_url} target="_blank" rel="noopener" className="text-forest-800 underline">PDF</a>}<a href={v.url} className="text-forest-800 underline">Word</a></span>
            </li>))}</ul>}
          {latest && s.can_edit && <button type="button" className="inline-flex items-center gap-1 text-xs text-muted underline" onClick={() => { if (window.confirm("Fill the format again with today’s figures? Your edits stay in the earlier versions.")) act.mutate({ path: "/create", body: { replace: true } }, { onSuccess: () => toast("New version filled from the format") }); }}>
            <RotateCcw className="size-3" aria-hidden />Fill the format again</button>}
        </section>)}
    </Modal>
  );
}
