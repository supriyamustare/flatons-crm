import { useParams } from "react-router";
import { WordEditorScreen } from "../../components/word/WordEditorScreen";
import { useDemandDoc, useDemandDocAction } from "../../hooks/useDemandDoc";

/** A demand letter (company format) in the ONLYOFFICE Word editor: review and Save. It goes out with the demand. */
export function DemandEditorPage() {
  const p = useParams(); const caseId = Number(p.caseId); const did = Number(p.did);
  const act = useDemandDocAction(caseId, did);
  return <WordEditorScreen title={`Demand letter DMD-${String(did).padStart(5, "0")}`} apiBase={`/post-sales/cases/${caseId}/demands/${did}/doc`}
    editorKey={["demand-editor", caseId, did]} backTo={`/post-sales/${caseId}?tab=demands`} useDoc={(i) => useDemandDoc(caseId, did, i)} act={act} />;
}
