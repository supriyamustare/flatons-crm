import { useMemo, useState } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { Download, Percent } from "lucide-react";
import { Button, ErrorState, SelectInput, TextInput, cx } from "../../components/ui";
import { InterestLettersDialog } from "../../components/postsales/InterestLettersDialog";
import { useAuth } from "../../hooks/useAuth";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";

interface Slab { amount: number; demanded: number; paid: number; due: number; due_date: string | null }
interface Row {
  case_id: number; case_code: string; customer: string; project: string; unit: string; booking_date: string | null; agreement_no: string | null; agreement_date: string | null;
  agreement_status: string; total_payable: number | null; has_ledger: boolean; stages: Record<string, Slab>; demanded: number; paid: number; dues: number; overdue: number; interest: number;
}
interface Data { as_of: string; slabs: string[]; rows: Row[]; totals: Record<string, number> }

const fdate = (d: string | null) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");

/** Every customer across the projects: booking and agreement dates, and slab-wise demands and payments. */
export function CollectionsPage() {
  const q = useQuery({ queryKey: ["collections"], queryFn: async () => (await api.get<Data>("/collections")).data });
  const { user } = useAuth();
  const canSendLetters = !!user && ["admin", "crm_manager", "postsales_exec", "finance", "finance_approver"].includes(user.role);
  const [letters, setLetters] = useState(false);
  const [project, setProject] = useState(""); const [search, setSearch] = useState(""); const [year, setYear] = useState("");
  const years = useMemo(() => [...new Set((q.data?.rows ?? []).filter((r) => r.agreement_date).map((r) => r.agreement_date!.slice(0, 4)))].sort().reverse(), [q.data]);
  const yearOk = (r: { agreement_date: string | null }) => !year || (year === "none" ? !r.agreement_date : r.agreement_date?.slice(0, 4) === year);
  const projects = useMemo(() => [...new Set((q.data?.rows ?? []).map((r) => r.project))].sort(), [q.data]);
  const rows = useMemo(() => {
    const n = search.trim().toLowerCase();
    return (q.data?.rows ?? []).filter((r) => (!project || r.project === project) && yearOk(r) && (!n || `${r.customer} ${r.case_code} ${r.unit} ${r.agreement_no ?? ""}`.toLowerCase().includes(n)));
  }, [q.data, project, search, year]);
  // the slabs used by the customers shown, in schedule order
  const slabs = useMemo(() => (q.data?.slabs ?? []).filter((s) => rows.some((r) => r.stages[s])), [q.data, rows]);
  const sum = (k: "demanded" | "paid" | "dues" | "overdue" | "interest") => rows.reduce((a, r) => a + r[k], 0);
  const exportUrl = `/api/collections/export?${new URLSearchParams({ ...(search.trim() ? { q: search.trim() } : {}), ...(year ? { year } : {}) }).toString()}`;
  const num = "px-3 py-2 text-right tabular-nums";
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div><h1 className="font-display text-2xl text-forest-900 sm:text-3xl">Centralize</h1>
          <p className="text-sm text-muted">Every customer across all projects: bookings, agreements, demands and payments</p></div>
        {q.data && <p className="text-xs text-muted">Confirmed payments only · as of {fdate(q.data.as_of)}</p>}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-56"><SelectInput label="Project" value={project} onChange={(e) => setProject(e.target.value)}><option value="">All projects</option>{projects.map((p) => <option key={p} value={p}>{p}</option>)}</SelectInput></div>
        <div className="w-48"><SelectInput label="Agreement year" value={year} onChange={(e) => setYear(e.target.value)}><option value="">All years</option>
          {years.map((y) => <option key={y} value={y}>{y}</option>)}<option value="none">No agreement yet</option></SelectInput></div>
        <div className="w-64"><TextInput label="Search" placeholder="Customer, case, unit or agreement no." value={search} onChange={(e) => setSearch(e.target.value)} /></div>
        {canSendLetters && (q.data?.totals.interest ?? 0) > 0 && <Button variant="secondary" onClick={() => setLetters(true)}><Percent className="size-4" aria-hidden />Interest letters</Button>}
        {rows.length > 0 && !project && <a href={exportUrl} className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-3 text-sm ring-1 ring-line hover:bg-forest-50"><Download className="size-4" aria-hidden />Export CSV</a>}
      </div>
      {letters && <InterestLettersDialog onClose={() => setLetters(false)} />}
      {q.isError && <ErrorState message={errorMessage(q.error, "Couldn’t load the collections.")} onRetry={() => void q.refetch()} />}
      {q.isPending && <div className="h-64 animate-pulse rounded-xl bg-white" />}
      {q.data && <>
        <dl aria-label="Totals" className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-6">
          {([["Customers", String(rows.length)], ["Demanded", inr(sum("demanded"))], ["Paid", inr(sum("paid"))], ["Dues", inr(sum("dues"))], ["Overdue", inr(sum("overdue"))], ["Interest", inr(sum("interest"))]] as const)
            .map(([l, v]) => <div key={l} className={cx("rounded-lg p-3 ring-1 ring-line", l === "Overdue" && sum("overdue") > 0 ? "bg-danger-soft" : "bg-white")}><dt className="text-xs text-muted">{l}</dt><dd className="font-semibold tabular-nums">{v}</dd></div>)}
        </dl>
        <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-line">
          <table className="w-max min-w-full text-sm">
            <caption className="sr-only">Collections by customer and slab</caption>
            <thead className="bg-paper text-xs text-muted">
              <tr>
                <th scope="col" rowSpan={2} className="sticky left-0 z-10 bg-paper px-3 py-2 text-left font-medium">Customer</th>
                <th scope="col" rowSpan={2} className="px-3 py-2 text-left font-medium">Project · Unit</th>
                <th scope="col" rowSpan={2} className="px-3 py-2 text-left font-medium">Booking date</th>
                <th scope="col" rowSpan={2} className="px-3 py-2 text-left font-medium">Agreement no.</th>
                <th scope="col" rowSpan={2} className="px-3 py-2 text-left font-medium">Agreement date</th>
                {slabs.map((s) => <th key={s} scope="colgroup" colSpan={2} className="border-l border-line px-3 py-2 text-center font-medium text-ink">{s}</th>)}
                <th scope="colgroup" colSpan={4} className="border-l border-line px-3 py-2 text-center font-medium text-ink">Total</th>
                <th scope="col" rowSpan={2} className="border-l border-line px-3 py-2 text-right font-medium text-ink" title="Interest on delayed payment till today, incl. GST on it, less interest paid">Interest</th>
              </tr>
              <tr>
                {slabs.map((s) => [<th key={`${s}-d`} scope="col" className="border-l border-line px-3 py-1 text-right font-normal">Demanded</th>, <th key={`${s}-p`} scope="col" className="px-3 py-1 text-right font-normal">Paid</th>])}
                {["Demanded", "Paid", "Dues", "Overdue"].map((h, i) => <th key={h} scope="col" className={cx("px-3 py-1 text-right font-normal", i === 0 && "border-l border-line")}>{h}</th>)}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.case_id} className="border-t border-line hover:bg-forest-50/40">
                  <th scope="row" className="sticky left-0 z-10 bg-white px-3 py-2 text-left font-normal">
                    <Link to={`/post-sales/${r.case_id}?tab=ledger`} className="font-medium text-forest-800 underline">{r.customer}</Link>
                    <span className="block text-xs text-muted">{r.case_code}</span>
                  </th>
                  <td className="px-3 py-2 whitespace-nowrap">{r.project} · {r.unit}</td>
                  <td className="px-3 py-2 whitespace-nowrap">{fdate(r.booking_date)}</td>
                  <td className="px-3 py-2 whitespace-nowrap">{r.agreement_no ?? <span className="text-xs text-muted">—</span>}</td>
                  <td className="px-3 py-2 whitespace-nowrap">{r.agreement_date ? fdate(r.agreement_date) : <span className="text-xs text-muted">{r.agreement_status}</span>}</td>
                  {slabs.map((s) => {
                    const v = r.stages[s];
                    return [
                      <td key={`${s}-d`} className={cx(num, "border-l border-line", v && v.due > 0 && v.due_date && v.due_date < (q.data?.as_of ?? "") && "text-danger")}
                        title={v?.due_date ? `Due ${fdate(v.due_date)}` : undefined}>{v && v.demanded ? inr(v.demanded) : <span className="text-muted">—</span>}</td>,
                      <td key={`${s}-p`} className={num}>{v && v.paid ? inr(v.paid) : <span className="text-muted">—</span>}</td>,
                    ];
                  })}
                  <td className={cx(num, "border-l border-line")}>{inr(r.demanded)}</td>
                  <td className={num}>{inr(r.paid)}</td>
                  <td className={cx(num, "font-semibold")}>{inr(r.dues)}</td>
                  <td className={cx(num, r.overdue > 0 && "font-semibold text-danger")}>{r.overdue ? inr(r.overdue) : "—"}</td>
                  <td className={cx(num, "border-l border-line", r.interest > 0 && "font-semibold text-danger")}>{r.interest ? inr(r.interest) : "—"}</td>
                </tr>
              ))}
              {rows.length === 0 && <tr><td colSpan={10 + slabs.length * 2} className="px-3 py-8 text-center text-muted">No customers match.</td></tr>}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-muted">A slab’s “Demanded” is filled once its demand is raised; red means past its due date and not fully paid. Dues = demanded and not yet paid. Interest = interest on delayed payment till today (incl. GST on it), less interest already paid. Click a customer to open their ledger.</p>
      </>}
    </div>
  );
}
