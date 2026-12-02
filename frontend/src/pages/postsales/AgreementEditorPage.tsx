import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Mail, Save } from "lucide-react";
import { Alert, Button } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { useAgreementDoc, useAgreementDocAction } from "../../hooks/useAgreementDoc";
import { api, errorMessage } from "../../lib/api";

/* eslint-disable @typescript-eslint/no-explicit-any */
declare global { interface Window { DocsAPI?: any } }

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (window.DocsAPI) return resolve();
    const s = document.createElement("script");
    s.src = src; s.async = true; s.onload = () => resolve(); s.onerror = () => reject(new Error("The Word editor couldn’t be loaded"));
    document.body.appendChild(s);
  });
}

/** The agreement in the ONLYOFFICE Word editor: Save, then Send to the customer. */
export function AgreementEditorPage() {
  const caseId = Number(useParams().caseId);
  const toast = useToast(); const act = useAgreementDocAction(caseId);
  const [waiting, setWaiting] = useState<number | null>(null); // the version we're waiting to see after Save
  const [savedThisSession, setSaved] = useState(false);
  const doc = useAgreementDoc(caseId, waiting ? 2000 : false);
  const cfg = useQuery({ queryKey: ["agreement-editor", caseId], retry: false, queryFn: async () => (await api.get<any>(`/post-sales/cases/${caseId}/agreement-doc/editor`)).data });
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const editor = useRef<any>(null);
  useEffect(() => {
    if (!cfg.data) return;
    let gone = false;
    loadScript(cfg.data.api_js).then(() => {
      if (gone || !window.DocsAPI) return;
      editor.current = new window.DocsAPI.DocEditor("onlyoffice-editor", { ...cfg.data.config, width: "100%", height: "100%" });
    }).catch((e) => setLoadErr(e.message));
    return () => { gone = true; editor.current?.destroyEditor?.(); };
  }, [cfg.data]);
  const top = doc.data?.versions[0];
  const latest = top?.version ?? 0;
  const pdfReady = !!top?.pdf_url;
  // a save is finished once the new version exists and its PDF has been made (or failed)
  useEffect(() => {
    if (waiting && latest > waiting && (top?.pdf_url || top?.pdf_error)) {
      setWaiting(null); setSaved(true);
      toast(top?.pdf_url ? `Saved as version ${latest}, PDF ready` : `Saved as version ${latest}, but the PDF failed`);
    }
  }, [latest, waiting, top, toast]);
  useEffect(() => { if (!waiting) return; const t = setTimeout(() => setWaiting(null), 60_000); return () => clearTimeout(t); }, [waiting]);
  const canEdit = doc.data?.can_edit;
  return (
    <div className="flex h-screen flex-col">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-white px-4 py-2">
        <Link to={`/post-sales/${caseId}?tab=agreement`} className="inline-flex items-center gap-1 text-sm text-forest-800"><ArrowLeft className="size-4" aria-hidden />Back to the case</Link>
        <p className="text-sm font-medium">Agreement{latest ? ` · version ${latest}` : ""}{waiting ? " · saving and making the PDF…" : ""}</p>
        {canEdit && <span className="flex gap-2">
          <Button loading={act.isPending && !waiting} disabled={!!waiting || !cfg.data} onClick={() => act.mutate({ path: "/save" }, {
            onSuccess: (d) => { if (d.message?.startsWith("No changes")) { toast(d.message); setSaved(true); } else setWaiting(latest); } })}><Save className="size-4" aria-hidden />Save</Button>
          {top?.pdf_url && <a href={top.pdf_url} target="_blank" rel="noopener" className="inline-flex min-h-10 items-center rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50">View PDF</a>}
          <Button variant="secondary" disabled={!savedThisSession || !!waiting || !pdfReady} title={!savedThisSession ? "Save first" : !pdfReady ? "The PDF isn’t ready" : undefined} onClick={() => {
            if (window.confirm(`Email version ${latest} of the agreement to the customer as a PDF?`)) act.mutate({ path: "/send" }, { onSuccess: (d) => toast(d.message ?? "Sent") });
          }}><Mail className="size-4" aria-hidden />Send to customer</Button>
        </span>}
      </header>
      {(cfg.isError || loadErr || act.isError) && <div className="p-3"><Alert>{loadErr ?? errorMessage(cfg.error ?? act.error)}</Alert></div>}
      {cfg.isPending && <p className="p-6 text-muted">Opening the Word editor…</p>}
      <div className="min-h-0 flex-1"><div id="onlyoffice-editor" aria-label="Word editor" /></div>
    </div>
  );
}
