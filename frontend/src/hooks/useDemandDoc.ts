import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import type { AgreementDocVersion } from "./useAgreementDoc";

export interface DemandDocState {
  demand_no: string; status: string; template_available: boolean; editor_problem: string | null;
  can_edit: boolean; issued?: boolean; versions: DemandDocVersion[]; message?: string;
}

/** source "interest": an issued letter filled again with the interest on delayed payment till `as_of` */
export type DemandDocVersion = Omit<AgreementDocVersion, "source"> & { source: "template" | "edited" | "interest"; as_of?: string | null };

const base = (caseId: number, did: number) => `/post-sales/cases/${caseId}/demands/${did}/doc`;

export function useDemandDoc(caseId: number, did: number, refetchInterval?: number | false) {
  return useQuery({ queryKey: ["demand-doc", caseId, did], refetchInterval, queryFn: async () => (await api.get<DemandDocState>(base(caseId, did))).data });
}

export function useDemandDocAction(caseId: number, did: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: unknown }) => (await api.post<DemandDocState>(`${base(caseId, did)}${path}`, body)).data,
    onSuccess: (d) => { qc.setQueryData(["demand-doc", caseId, did], d); void qc.invalidateQueries({ queryKey: ["demands", caseId] }); },
  });
}
