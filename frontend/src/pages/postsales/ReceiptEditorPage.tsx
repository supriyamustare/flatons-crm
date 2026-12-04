import { useParams } from "react-router";
import { WordEditorScreen } from "../../components/word/WordEditorScreen";
import { useReceiptDoc, useReceiptDocAction } from "../../hooks/useReceiptDoc";

/** A payment receipt in the ONLYOFFICE Word editor: review, Save, then Send to the customer. */
export function ReceiptEditorPage() {
  const p = useParams(); const caseId = Number(p.caseId); const rid = Number(p.rid);
  const act = useReceiptDocAction(caseId, rid);
  return <WordEditorScreen title={`Receipt RCT-${String(rid).padStart(5, "0")}`} sendWhat="receipt" apiBase={`/post-sales/cases/${caseId}/receipts/${rid}/doc`}
    editorKey={["receipt-editor", caseId, rid]} backTo={`/post-sales/${caseId}?tab=receipts`} useDoc={(i) => useReceiptDoc(caseId, rid, i)} act={act} />;
}
