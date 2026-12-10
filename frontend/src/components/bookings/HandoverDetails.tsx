import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { Alert, Button, Modal, SelectInput, TextInput } from "../ui";
import { useToast } from "../Toast";
import { api, errorMessage } from "../../lib/api";
import { OWNERSHIP_LABELS, PARKING_STATUS_LABELS, PARKING_TYPE_LABELS, PLAN_LABELS } from "../../lib/bookings";
import type { Booking, CoApplicantInfo, HandoverInfo } from "../../lib/bookings";
import { formatRupees } from "../../lib/leads";
import type { UserBrief } from "../../lib/types";

const ENTITIES = ["company", "partnership", "huf", "trust", "other"];
const day = (d: string | null | undefined) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : null);

type Co = { name: string; relation: string; mobile: string; email: string; date_of_birth: string; ownership_pct: string };
const emptyCo = (): Co => ({ name: "", relation: "", mobile: "", email: "", date_of_birth: "", ownership_pct: "" });

function EditDialog({ b, h, onClose }: { b: Booking; h: HandoverInfo; onClose: () => void }) {
  const qc = useQueryClient(); const toast = useToast();
  const managers = useQuery({ queryKey: ["bookings", "sales-managers"], queryFn: async () => (await api.get<UserBrief[]>("/bookings/sales-managers")).data, staleTime: 5 * 60_000 });
  const s = (v: unknown) => (v === null || v === undefined ? "" : String(v));
  const [f, setF] = useState({
    ownership_type: s(h.ownership_type), entity_name: s(h.entity_name), customer_dob: s(h.customer_dob), primary_share_pct: h.primary_share_pct ? String(Number(h.primary_share_pct)) : "",
    sales_manager_id: s(h.sales_manager_id), payment_plan_type: s(h.payment_plan_type), payment_plan_note: s(h.payment_plan_note), parking_type: s(h.parking_type),
    parking_status: s(h.parking_status), discount_amount: s(h.discount_amount), discount_note: s(h.discount_note), source_crm_id: s(h.source_crm_id), erp_id: s(h.erp_id), accounting_code: s(h.accounting_code),
  });
  const [co, setCo] = useState<Co[]>(h.co_applicants.map((c) => ({ name: c.name, relation: s(c.relation), mobile: s(c.mobile), email: s(c.email), date_of_birth: s(c.date_of_birth), ownership_pct: c.ownership_pct ? String(Number(c.ownership_pct)) : "" })));
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  const setC = (i: number, k: keyof Co, v: string) => setCo((xs) => xs.map((c, j) => (j === i ? { ...c, [k]: v } : c)));
  const joint = f.ownership_type === "joint"; const entity = ENTITIES.includes(f.ownership_type);
  const total = joint ? [f.primary_share_pct, ...co.map((c) => c.ownership_pct)].reduce((a, x) => a + (Number(x) || 0), 0) : null;
  const save = useMutation({
    mutationFn: async () => {
      const v = (x: string) => x.trim() || null;
      const body = {
        ownership_type: v(f.ownership_type), entity_name: entity ? v(f.entity_name) : null, customer_dob: v(f.customer_dob), primary_share_pct: joint ? v(f.primary_share_pct) : null,
        co_applicants: entity ? [] : co.filter((c) => c.name.trim()).map((c) => ({ name: c.name.trim(), relation: v(c.relation), mobile: v(c.mobile), email: v(c.email), date_of_birth: v(c.date_of_birth), ownership_pct: joint ? v(c.ownership_pct) : null })),
        sales_manager_id: f.sales_manager_id ? Number(f.sales_manager_id) : null, payment_plan_type: v(f.payment_plan_type), payment_plan_note: v(f.payment_plan_note),
        parking_type: v(f.parking_type), parking_status: v(f.parking_status), discount_amount: f.discount_amount.trim() ? Math.round(Number(f.discount_amount.replace(/,/g, ""))) : null,
        discount_note: v(f.discount_note), source_crm_id: v(f.source_crm_id), erp_id: v(f.erp_id), accounting_code: v(f.accounting_code),
      };
      return (await api.patch<Booking>(`/bookings/${b.id}/handover-details`, body)).data;
    },
    onSuccess: (d) => { qc.setQueryData(["bookings", b.id], d); void qc.invalidateQueries({ queryKey: ["bookings", "list"] }); toast("Handover details saved"); onClose(); },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  return (
    <Modal title="Handover details" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        {save.isError && <Alert>{errorMessage(save.error)}</Alert>}
        <fieldset className="space-y-3"><legend className="mb-1 text-sm font-semibold">Ownership</legend>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <SelectInput label="Ownership type" value={f.ownership_type} onChange={set("ownership_type")}><option value="">Not recorded</option>{Object.entries(OWNERSHIP_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</SelectInput>
            <TextInput label="Date of birth (primary applicant)" type="date" value={f.customer_dob} onChange={set("customer_dob")} />
            {entity && <TextInput label="Name of the entity" value={f.entity_name} onChange={set("entity_name")} maxLength={200} required={f.ownership_type !== "other"} />}
            {joint && <TextInput label="Primary applicant's share (%)" inputMode="decimal" value={f.primary_share_pct} onChange={set("primary_share_pct")} />}
          </div>
          {!entity && <div className="space-y-2">
            {co.map((c, i) => (
              <div key={i} className="grid grid-cols-1 gap-2 rounded-lg bg-paper p-3 sm:grid-cols-3" role="group" aria-label={`Co-applicant ${i + 1}`}>
                <TextInput label="Co-applicant name" value={c.name} onChange={(e) => setC(i, "name", e.target.value)} maxLength={200} />
                <TextInput label="Relation" value={c.relation} onChange={(e) => setC(i, "relation", e.target.value)} maxLength={60} />
                {joint ? <TextInput label="Share (%)" inputMode="decimal" value={c.ownership_pct} onChange={(e) => setC(i, "ownership_pct", e.target.value)} /> : <div />}
                <TextInput label="Mobile" type="tel" value={c.mobile} onChange={(e) => setC(i, "mobile", e.target.value)} maxLength={20} />
                <TextInput label="Email" type="email" value={c.email} onChange={(e) => setC(i, "email", e.target.value)} maxLength={254} />
                <div className="flex items-end gap-2"><TextInput label="Date of birth" type="date" value={c.date_of_birth} onChange={(e) => setC(i, "date_of_birth", e.target.value)} />
                  <button type="button" aria-label={`Remove co-applicant ${i + 1}`} onClick={() => setCo((xs) => xs.filter((_, j) => j !== i))} className="mb-1 rounded p-2 text-muted hover:text-danger"><Trash2 className="size-4" aria-hidden /></button></div>
              </div>))}
            {co.length < 5 && <Button type="button" variant="secondary" onClick={() => setCo((xs) => [...xs, emptyCo()])}><Plus className="size-4" aria-hidden />Add co-applicant</Button>}
            {joint && <p className={`text-xs ${total === 100 ? "text-muted" : "text-danger"}`}>Shares total {total}% (must be 100%)</p>}
          </div>}
        </fieldset>
        <fieldset className="grid grid-cols-1 gap-3 sm:grid-cols-2"><legend className="mb-1 text-sm font-semibold">Sales, plan and parking</legend>
          <SelectInput label="Sales manager" value={f.sales_manager_id} onChange={set("sales_manager_id")}><option value="">Not recorded</option>{managers.data?.map((m) => <option key={m.id} value={m.id}>{m.full_name}</option>)}</SelectInput>
          <SelectInput label="Payment plan type" value={f.payment_plan_type} onChange={set("payment_plan_type")}><option value="">Not recorded</option>{Object.entries(PLAN_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</SelectInput>
          <TextInput label="Plan note (optional)" value={f.payment_plan_note} onChange={set("payment_plan_note")} maxLength={500} placeholder="e.g. 20:80 subvention with HDFC" />
          <SelectInput label="Parking type" value={f.parking_type} onChange={set("parking_type")}><option value="">Not recorded</option>{Object.entries(PARKING_TYPE_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</SelectInput>
          <SelectInput label="Parking allocation" value={f.parking_status} onChange={set("parking_status")}><option value="">Not recorded</option>{Object.entries(PARKING_STATUS_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</SelectInput>
          <p className="text-xs text-muted sm:col-span-2">The parking slot number is on the flat (Projects → the flat → Edit parking).</p>
        </fieldset>
        <fieldset className="grid grid-cols-1 gap-3 sm:grid-cols-2"><legend className="mb-1 text-sm font-semibold">Approved discount</legend>
          <TextInput label="Discount (₹)" inputMode="numeric" value={f.discount_amount} onChange={set("discount_amount")} />
          <TextInput label="What it is and who approved it" value={f.discount_note} onChange={set("discount_note")} maxLength={500} required={!!f.discount_amount.trim() && f.discount_amount.trim() !== "0"} />
        </fieldset>
        <fieldset className="grid grid-cols-1 gap-3 sm:grid-cols-3"><legend className="mb-1 text-sm font-semibold">Source systems</legend>
          <TextInput label="Original sales CRM ID" value={f.source_crm_id} onChange={set("source_crm_id")} maxLength={60} placeholder={h.lead_code} />
          <TextInput label="ERP ID" value={f.erp_id} onChange={set("erp_id")} maxLength={60} />
          <TextInput label="Accounting customer code" value={f.accounting_code} onChange={set("accounting_code")} maxLength={60} />
        </fieldset>
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button><Button type="submit" loading={save.isPending}>Save</Button></div>
      </form>
    </Modal>
  );
}

function coLine(c: CoApplicantInfo, joint: boolean) {
  return [c.name, c.relation, joint && c.ownership_pct ? `${Number(c.ownership_pct)}%` : null, c.mobile, c.email].filter(Boolean).join(" · ");
}

/** Read-only summary of the Stage 1 details (also shown to post-sales on the case's Handover tab). */
export function HandoverSummary({ b }: { b: Booking }) {
  const h = b.handover; if (!h) return null;
  const joint = h.ownership_type === "joint";
  const rows: [string, string | null][] = [
    ["Ownership", h.ownership_type ? `${OWNERSHIP_LABELS[h.ownership_type]}${h.entity_name ? `: ${h.entity_name}` : ""}${joint && h.primary_share_pct ? ` (primary ${Number(h.primary_share_pct)}%)` : ""}` : null],
    ["Date of birth", day(h.customer_dob)],
    ["Sales manager", b.sales_manager?.full_name ?? null],
    ["Payment plan", h.payment_plan_label ? `${h.payment_plan_label}${h.payment_plan_note ? `: ${h.payment_plan_note}` : ""}` : null],
    ["Parking", h.parking_type_label ? `${h.parking_type_label}${h.parking_status_label ? `, ${h.parking_status_label.toLowerCase()}` : ""}` : null],
    ["Approved discount", h.discount_amount ? `${formatRupees(h.discount_amount)}${h.discount_note ? `: ${h.discount_note}` : ""}` : null],
    ["Project code", h.project_code],
    ["Sales CRM ID", h.source_crm_id ?? h.lead_code],
    ["ERP ID", h.erp_id],
    ["Accounting code", h.accounting_code],
  ];
  return (
    <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
      {rows.map(([l, v]) => <div key={l}><dt className="text-xs text-muted">{l}</dt><dd>{v ?? <span className="text-muted">Not recorded</span>}</dd></div>)}
      <div className="sm:col-span-2"><dt className="text-xs text-muted">Co-applicants</dt><dd>{h.co_applicants.length ? <ul className="space-y-0.5">{h.co_applicants.map((c, i) => <li key={i}>{coLine(c, joint)}</li>)}</ul> : <span className="text-muted">None</span>}</dd></div>
    </dl>
  );
}

/** Booking page: Stage 1 handover details, editable by managers and the person who handled the booking. */
export function HandoverDetailsSection({ b, canEdit }: { b: Booking; canEdit: boolean }) {
  const [editing, setEditing] = useState(false);
  if (!b.handover) return null;
  return (
    <section aria-label="Handover details" className="mt-4 rounded-xl bg-white p-5 ring-1 ring-line">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div><h2 className="font-semibold">Handover details</h2><p className="text-xs text-muted">Passed to post-sales with the booking, so they don’t enter it again. Changes reach post-sales until they accept the handover.</p></div>
        {canEdit && <Button variant="secondary" onClick={() => setEditing(true)}>Edit handover details</Button>}
      </div>
      <HandoverSummary b={b} />
      {editing && <EditDialog b={b} h={b.handover} onClose={() => setEditing(false)} />}
    </section>
  );
}
