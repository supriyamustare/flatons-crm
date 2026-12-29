import { useToast } from "../Toast";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { Alert, Button, Modal, SelectInput, TextArea, TextInput } from "../ui";
import { useUsers } from "../../hooks/useUsers";
import { api, errorMessage } from "../../lib/api";

interface Template {
  developer_name: string | null; site_address: string | null; rera_number: string | null; signatory: string | null;
  gst_pct: number; stamp_duty_pct: number; registration_pct: number; registration_cap: number; legal_charges: number; cancellation_charge?: number;
  stages: { name: string; pct: number }[]; notes: string[]; demand_due_days: number;
  interest_base_pct?: number; interest_margin_pct?: number; gst_interest_pct?: number; interest_gst_pct?: number;
  agreement_min_paid_pct: number; agreement_requires_kyc: boolean; agreement_clauses: string[];
  possession_trigger?: string | null; possession_documents?: string[]; readiness_items?: string[];
  possession_timeline?: string | null; specifications?: string | null; maintenance_terms?: string | null; other_terms?: string | null; welcome_signer_id?: number | null;
}

/** Admin: the project's cost sheet: details, charges, payment stages and notes. */
export function ProjectCostSheetDialog({ projectId, onClose }: { projectId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const tpl = useQuery({ queryKey: ["cost-template", projectId], queryFn: async () => (await api.get<Template>(`/projects/${projectId}/cost-sheet`)).data });
  const [t, setT] = useState<Template | null>(null);
  const [notes, setNotes] = useState("");
  const [clauses, setClauses] = useState<string | null>(null);
  useEffect(() => { if (tpl.data && !t) { setT(tpl.data); setNotes(tpl.data.notes.join("\n")); setClauses((tpl.data.agreement_clauses ?? []).join("\n\n")); } }, [tpl.data, t]);
  const save = useMutation({
    mutationFn: async (body: Template) => (await api.put<Template>(`/projects/${projectId}/cost-sheet`, body)).data,
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["cost-template", projectId] }); void qc.invalidateQueries({ queryKey: ["cost-sheet"] }); toast("Cost sheet settings saved"); onClose(); },
  });
  if (!t) return <Modal title="Cost sheet settings" onClose={onClose}><p className="text-sm text-muted">Loading…</p></Modal>;
  const total = Math.round(t.stages.reduce((a, s) => a + (Number(s.pct) || 0), 0) * 100) / 100;
  const n = (k: keyof Template) => (e: React.ChangeEvent<HTMLInputElement>) => setT({ ...t, [k]: Number(e.target.value) });
  const txt = (k: keyof Template) => (e: React.ChangeEvent<HTMLInputElement>) => setT({ ...t, [k]: e.target.value });
  return (
    <Modal title="Cost sheet settings" onClose={onClose}>
      <form className="space-y-4" onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate({ ...t, notes: notes.split("\n").map((x) => x.trim()).filter(Boolean), agreement_clauses: (clauses ?? "").split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean) }); }}>
        {save.isError && <Alert>{errorMessage(save.error)}</Alert>}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <TextInput label="Developer name" value={t.developer_name ?? ""} onChange={txt("developer_name")} />
          <TextInput label="Site address" value={t.site_address ?? ""} onChange={txt("site_address")} />
          <TextInput label="RERA registration no." value={t.rera_number ?? ""} onChange={txt("rera_number")} />
          <TextInput label="Signatory (developer side)" value={t.signatory ?? ""} onChange={txt("signatory")} />
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <TextInput label="GST (%)" type="number" step="0.01" value={t.gst_pct} onChange={n("gst_pct")} />
          <TextInput label="Stamp duty (%)" type="number" step="0.01" value={t.stamp_duty_pct} onChange={n("stamp_duty_pct")} />
          <TextInput label="Registration (%)" type="number" step="0.01" value={t.registration_pct} onChange={n("registration_pct")} />
          <TextInput label="Registration max (₹)" type="number" value={t.registration_cap} onChange={n("registration_cap")} />
          <TextInput label="Legal charges (₹)" type="number" value={t.legal_charges} onChange={n("legal_charges")} />
          <TextInput label="Days to pay a demand" type="number" min={0} max={90} value={t.demand_due_days ?? 15} onChange={n("demand_due_days")} />
          <TextInput label="Cancellation charge, registered agreement (₹)" type="number" min={0} value={t.cancellation_charge ?? 300000} onChange={n("cancellation_charge")} hint="Deducted from what was received" />
        </div>
        <fieldset className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <legend className="col-span-full mb-1 text-sm font-semibold">Interest on late payment (per year, charged per day late)</legend>
          <TextInput label="Base rate (%)" type="number" step="0.01" value={t.interest_base_pct ?? 8.85} onChange={n("interest_base_pct")} hint="e.g. SBI MCLR" />
          <TextInput label="Plus margin (%)" type="number" step="0.01" value={t.interest_margin_pct ?? 2} onChange={n("interest_margin_pct")} />
          <TextInput label="On late GST (%)" type="number" step="0.01" value={t.gst_interest_pct ?? 18} onChange={n("gst_interest_pct")} />
          <TextInput label="GST on interest (% of the interest)" type="number" step="0.01" value={t.interest_gst_pct ?? 18} onChange={n("interest_gst_pct")} />
        </fieldset>
        <fieldset>
          <legend className="mb-1 text-sm font-semibold">Payment stages <span className={total === 100 ? "text-forest-800" : "text-danger"}>(total {total}%)</span></legend>
          <ul className="space-y-1.5">
            {t.stages.map((st, i) => (
              <li key={i} className="flex items-center gap-2">
                <input aria-label={`Stage ${i + 1} name`} value={st.name} onChange={(e) => setT({ ...t, stages: t.stages.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)) })}
                  className="min-h-10 flex-1 rounded-lg border border-line px-2 text-sm" />
                <input aria-label={`Stage ${i + 1} percent`} type="number" step="0.5" value={st.pct} onChange={(e) => setT({ ...t, stages: t.stages.map((x, j) => (j === i ? { ...x, pct: Number(e.target.value) } : x)) })}
                  className="min-h-10 w-20 rounded-lg border border-line px-2 text-right text-sm" />%
                <button type="button" aria-label={`Remove ${st.name}`} onClick={() => setT({ ...t, stages: t.stages.filter((_, j) => j !== i) })}
                  className="grid size-10 place-items-center rounded-lg text-muted hover:bg-danger-soft hover:text-danger"><Trash2 className="size-4" /></button>
              </li>
            ))}
          </ul>
          <Button type="button" variant="ghost" onClick={() => setT({ ...t, stages: [...t.stages, { name: "New stage", pct: 5 }] })}><Plus className="size-4" aria-hidden />Add stage</Button>
        </fieldset>
        <TextArea label="Notes (one per line)" value={notes} onChange={(e) => setNotes(e.target.value)} rows={6} />
        <fieldset className="space-y-3 rounded-lg bg-paper p-3">
          <legend className="text-sm font-semibold">Possession</legend>
          <TextInput label="Pre-possession starts when this milestone is verified" value={t.possession_trigger ?? ""} onChange={(e) => setT({ ...t, possession_trigger: e.target.value || null })} hint="Leave empty for the last payment stage" />
          <TextArea label="Possession documents (one per line)" value={(t.possession_documents ?? []).join("\n")} onChange={(e) => setT({ ...t, possession_documents: e.target.value.split("\n").map((x) => x.trim()).filter(Boolean) })} rows={4} hint="Leave empty for the standard list" />
          <TextArea label="Unit readiness checks (one per line)" value={(t.readiness_items ?? []).join("\n")} onChange={(e) => setT({ ...t, readiness_items: e.target.value.split("\n").map((x) => x.trim()).filter(Boolean) })} rows={4} hint="Leave empty for the standard list" />
        </fieldset>
        <fieldset className="space-y-3 rounded-lg bg-paper p-3">
          <legend className="text-sm font-semibold">Agreement</legend>
          <div className="grid grid-cols-2 gap-3">
            <TextInput label="Received before the agreement starts (%)" type="number" min={0} max={100} value={t.agreement_min_paid_pct ?? 10} onChange={n("agreement_min_paid_pct")} />
            <label className="flex min-h-11 items-center gap-2 self-end text-sm"><input type="checkbox" className="size-4 accent-forest-900" checked={t.agreement_requires_kyc ?? true}
              onChange={(e) => setT({ ...t, agreement_requires_kyc: e.target.checked })} />KYC must be approved first</label>
          </div>
          <TextArea label="Agreement clauses (blank line between clauses)" value={clauses ?? ""} onChange={(e) => setClauses(e.target.value)} rows={8}
            hint="Approved wording from Legal. You can use {project}, {unit_no}, {agreement_value} and {agreement_no}. Leave empty to use the placeholder clauses." />
        </fieldset>
        <WelcomeEmail t={t} setT={setT} />
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={save.isPending} disabled={total !== 100}>Save</Button>
        </div>
      </form>
    </Modal>
  );
}

/** What the welcome email (sent when a flat is booked) says about the project, and who signs it. */
function WelcomeEmail({ t, setT }: { t: Template; setT: (t: Template) => void }) {
  const users = useUsers();
  const managers = (users.data ?? []).filter((u) => u.role === "crm_manager" && u.is_active);
  const txt = (k: "possession_timeline" | "specifications" | "maintenance_terms" | "other_terms") => (e: { target: { value: string } }) => setT({ ...t, [k]: e.target.value || null });
  return (
    <fieldset className="space-y-3 rounded-lg bg-paper p-3">
      <legend className="text-sm font-semibold">Welcome email</legend>
      <p className="text-xs text-muted">Sent to the customer as soon as a flat is booked, with the flat and price details filled in. Anything left empty reads “As per the Agreement for Sale”. The wording itself is under Communications.</p>
      <SelectInput label="Signed by" value={t.welcome_signer_id ?? ""} onChange={(e) => setT({ ...t, welcome_signer_id: e.target.value ? Number(e.target.value) : null })}
        hint="The CRM manager’s name and mobile appear at the end of the email">
        <option value="">The first CRM manager</option>{managers.map((u) => <option key={u.id} value={u.id}>{u.full_name}{u.mobile ? ` (${u.mobile})` : " (no mobile yet)"}</option>)}
      </SelectInput>
      <TextInput label="Possession timeline" value={t.possession_timeline ?? ""} onChange={txt("possession_timeline")} maxLength={500} placeholder="e.g. December 2028, with a grace period of 6 months" />
      <TextArea label="Specifications & amenities" value={t.specifications ?? ""} onChange={txt("specifications")} rows={3} maxLength={1500} />
      <TextArea label="Maintenance & other charges" value={t.maintenance_terms ?? ""} onChange={txt("maintenance_terms")} rows={2} maxLength={1000} />
      <TextArea label="Other important terms & conditions" value={t.other_terms ?? ""} onChange={txt("other_terms")} rows={3} maxLength={1500} />
    </fieldset>
  );
}
