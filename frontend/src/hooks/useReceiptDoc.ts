import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import type { AgreementDocVersion } from "./useAgreementDoc";

export interface ReceiptDocState {
  receipt_no: string; confirmed: boolean; template_available: boolean; editor_problem: string | null;
  can_edit: boolean; can_send: boolean; versions: AgreementDocVersion[]; message?: string;
}

const base = (caseId: number, rid: number) => `/post-sales/cases/${caseId}/receipts/${rid}/doc`;

export function useReceiptDoc(caseId: number, rid: number, refetchInterval?: number | false) {
  return useQuery({ queryKey: ["receipt-doc", caseId, rid], refetchInterval, queryFn: async () => (await api.get<ReceiptDocState>(base(caseId, rid))).data });
}

export function useReceiptDocAction(caseId: number, rid: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: unknown }) => (await api.post<ReceiptDocState>(`${base(caseId, rid)}${path}`, body)).data,
    onSuccess: (d) => { qc.setQueryData(["receipt-doc", caseId, rid], d); void qc.invalidateQueries({ queryKey: ["receipts", caseId] }); },
  });
}
