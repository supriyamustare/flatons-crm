import { useParams } from "react-router";
import { WordEditorScreen } from "../../components/word/WordEditorScreen";
import { useAgreementDoc, useAgreementDocAction } from "../../hooks/useAgreementDoc";

/** The agreement in the ONLYOFFICE Word editor: Save, then Send to the customer. */
export function AgreementEditorPage() {
  const caseId = Number(useParams().caseId);
  const act = useAgreementDocAction(caseId);
  return <WordEditorScreen title="Agreement" sendWhat="agreement" apiBase={`/post-sales/cases/${caseId}/agreement-doc`} editorKey={["agreement-editor", caseId]}
    backTo={`/post-sales/${caseId}?tab=agreement`} useDoc={(i) => useAgreementDoc(caseId, i)} act={act} />;
}
