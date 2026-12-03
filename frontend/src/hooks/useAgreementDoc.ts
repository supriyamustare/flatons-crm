import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";

export interface AgreementDocVersion { id: number; version: number; source: "template" | "edited"; created_at: string; by: string | null; sent_at: string | null; sent_to: string | null; sent_by: string | null; url: string; pdf_url: string | null; pdf_error: string | null }
export interface AgreementDocState { template_available: boolean; editor_problem: string | null; can_edit: boolean; can_send: boolean; versions: AgreementDocVersion[]; message?: string }

export function useAgreementDoc(caseId: number, refetchInterval?: number | false) {
  return useQuery({ queryKey: ["agreement-doc", caseId], refetchInterval, queryFn: async () => (await api.get<AgreementDocState>(`/post-sales/cases/${caseId}/agreement-doc`)).data });
}

export function useAgreementDocAction(caseId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: unknown }) => (await api.post<AgreementDocState>(`/post-sales/cases/${caseId}/agreement-doc${path}`, body)).data,
    onSuccess: (d) => qc.setQueryData(["agreement-doc", caseId], d),
  });
}
