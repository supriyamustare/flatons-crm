import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { ErrorState, PageHeader, SelectInput, TextInput, cx } from "../../components/ui";
import { inr } from "../../hooks/useLedger";
import { api, errorMessage } from "../../lib/api";

export interface FlatRow {
  project_id: number; project: string; tower: string; floor: number | string; unit: string; type: string; carpet_sqft: number | null;
  status: string; unit_status: string; customer: string | null; mobile: string | null; booking_code: string | null; booking_date: string | null;
  channel_partner: string | null; sales_exec: string | null; agreed_price: number | null; total_payable: number | null; demanded: number | null;
  received: number | null; dues: number | null; overdue: number | null; balance: number | null; agreement_no: string | null;
  agreement_date: string | null; agreement_status: string | null; kyc: string | null; crm: string | null; loan: string | null;
  possession: string | null; case_id: number | null;
}
export interface ProjectSummary {
  project_id: number; project: string; flats: number; available: number; on_hold: number; booked: number; agreement_done: number;
  sales_value: number; total_payable: number; demanded: number; received: number; dues: number; overdue: number; balance: number;
}
interface Data { as_of: string; projects: ProjectSummary[]; rows: FlatRow[] }

const fdate = (d: string | null) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const money = (n: number | null) => (n === null ? "—" : inr(n));
const STATUSES = ["Available", "On hold", "Booked", "Agreement done", "Withdrawn"];
const TONE: Record<string, string> = {
  Available: "bg-forest-50 text-forest-900", "On hold": "bg-amber-50 text-amber-900", Booked: "bg-sky-50 text-sky-900",
  "Agreement done": "bg-forest-900 text-white", Withdrawn: "bg-paper text-muted",
};

/** Reports › Flat-wise: every flat of every project, who bought it, and where the money stands. */
export function FlatReport({ switcher }: { switcher?: ReactNode }) {
  const q = useQuery({ queryKey: ["flat-report"], queryFn: async () => (await api.get<Data>("/flat-report")).data });
  const [project, setProject] = useState(""); const [status, setStatus] = useState(""); const [search, setSearch] = useState("");
  const rows = useMemo(() => {
    const n = search.trim().toLowerCase();
    return (q.data?.rows ?? []).filter((r) => (!project || String(r.project_id) === project) && (!status || r.status === status)
      && (!n || `${r.unit} ${r.tower} ${r.customer ?? ""} ${r.mobile ?? ""} ${r.booking_code ?? ""} ${r.agreement_no ?? ""}`.toLowerCase().includes(n)));
  }, [q.data, project, status, search]);
  const projects = (q.data?.projects ?? []).filter((p) => !project || String(p.project_id) === project);
  const tot = (k: keyof ProjectSummary) => projects.reduce((a, p) => a + (p[k] as number), 0);
  const dl = (format: string) => `/api/flat-report/export?${new URLSearchParams({ format, ...(project ? { project_id: project } : {}) }).toString()}`;
  const num = "px-3 py-2 text-right tabular-nums";
  const th = "px-3 py-2 font-medium";
  const link = "inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-white px-3 text-sm ring-1 ring-line hover:bg-forest-50";

  return (
    <div className="space-y-4">
      <PageHeader title="Reports" description="Every flat of every project: buyer, price, demands, payments, agreement and possession"
        action={q.data ? (
          <div className="flex gap-2">
            <a href={dl("xlsx")} className={link}><Download className="size-4" aria-hidden />Download Excel</a>
            <a href={dl("csv")} className={link}><Download className="size-4" aria-hidden />CSV</a>
          </div>) : undefined} />
      {switcher}
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-56"><SelectInput label="Project" value={project} onChange={(e) => setProject(e.target.value)}>
          <option value="">All projects</option>{q.data?.projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.project}</option>)}
        </SelectInput></div>
        <div className="w-48"><SelectInput label="Flat status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All flats</option>{STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
        </SelectInput></div>
        <div className="w-64"><TextInput label="Search" placeholder="Flat, tower, customer, mobile, booking" value={search} onChange={(e) => setSearch(e.target.value)} /></div>
        {q.data && <p className="ml-auto text-xs text-muted">Confirmed payments only · as of {fdate(q.data.as_of)}</p>}
      </div>
      {q.isError && <ErrorState message={errorMessage(q.error, "Couldn’t load the report.")} onRetry={() => void q.refetch()} />}
      {q.isPending && <div className="h-64 animate-pulse rounded-xl bg-white" />}
      {q.data && <>
        <dl aria-label="Totals" className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4 lg:grid-cols-8">
          {([["Flats", String(tot("flats"))], ["Available", String(tot("available"))], ["Booked", String(tot("booked"))], ["Agreement done", String(tot("agreement_done"))],
            ["Sales value", inr(tot("sales_value"))], ["Received", inr(tot("received"))], ["Dues", inr(tot("dues"))], ["Overdue", inr(tot("overdue"))]] as const)
            .map(([l, v]) => <div key={l} className={cx("rounded-lg p-3 ring-1 ring-line", l === "Overdue" && tot("overdue") > 0 ? "bg-danger-soft" : "bg-white")}>
              <dt className="text-xs text-muted">{l}</dt><dd className="font-semibold tabular-nums">{v}</dd></div>)}
        </dl>
        {!project && q.data.projects.length > 1 && (
          <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-line">
            <table className="w-full min-w-[900px] text-sm">
              <caption className="px-4 pt-3 text-left font-semibold">By project</caption>
              <thead className="text-xs text-muted"><tr>
                <th scope="col" className={cx(th, "text-left")}>Project</th>
                {["Flats", "Available", "Booked", "Agreement done", "Sales value", "Demanded", "Received", "Dues", "Balance to collect"].map((h) => <th key={h} scope="col" className={cx(th, "text-right")}>{h}</th>)}
              </tr></thead>
              <tbody>{q.data.projects.map((p) => (
                <tr key={p.project_id} className="border-t border-line">
                  <th scope="row" className="px-3 py-2 text-left font-normal"><button type="button" className="text-forest-700 underline-offset-2 hover:underline" onClick={() => setProject(String(p.project_id))}>{p.project}</button></th>
                  <td className={num}>{p.flats}</td><td className={num}>{p.available}</td><td className={num}>{p.booked}</td><td className={num}>{p.agreement_done}</td>
                  <td className={num}>{inr(p.sales_value)}</td><td className={num}>{inr(p.demanded)}</td><td className={num}>{inr(p.received)}</td>
                  <td className={cx(num, p.overdue > 0 && "text-danger")}>{inr(p.dues)}</td><td className={num}>{inr(p.balance)}</td>
                </tr>))}</tbody>
            </table>
          </div>
        )}
        <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-line">
          <table className="w-max min-w-full text-sm">
            <caption className="sr-only">Flat-wise report</caption>
            <thead className="bg-paper text-xs text-muted"><tr>
              <th scope="col" className={cx(th, "sticky left-0 z-10 bg-paper text-left")}>Flat</th>
              {!project && <th scope="col" className={cx(th, "text-left")}>Project</th>}
              {["Type", "Carpet", "Status", "Customer", "Booking", "Sales executive"].map((h) => <th key={h} scope="col" className={cx(th, "text-left")}>{h}</th>)}
              {["Agreement value", "Demanded", "Received", "Dues", "Balance"].map((h) => <th key={h} scope="col" className={cx(th, "text-right")}>{h}</th>)}
              {["Agreement", "KYC", "CRM", "Home loan", "Possession"].map((h) => <th key={h} scope="col" className={cx(th, "text-left")}>{h}</th>)}
            </tr></thead>
            <tbody>
              {rows.length === 0 && <tr><td colSpan={18} className="px-3 py-8 text-center text-muted">No flats match.</td></tr>}
              {rows.map((r) => (
                <tr key={`${r.project_id}-${r.tower}-${r.unit}`} className="border-t border-line align-top">
                  <th scope="row" className="sticky left-0 bg-white px-3 py-2 text-left font-medium">
                    {r.unit}<span className="block text-xs font-normal text-muted">{[r.tower, r.floor === "" ? null : r.floor === "Ground" ? "Ground floor" : `Floor ${r.floor}`].filter(Boolean).join(" · ")}</span>
                  </th>
                  {!project && <td className="px-3 py-2">{r.project}</td>}
                  <td className="px-3 py-2">{r.type}</td>
                  <td className="px-3 py-2 tabular-nums">{r.carpet_sqft ? `${r.carpet_sqft.toLocaleString("en-IN")} sq ft` : "—"}</td>
                  <td className="px-3 py-2"><span className={cx("whitespace-nowrap rounded-full px-2 py-0.5 text-xs", TONE[r.status] ?? "bg-paper")}>{r.status}</span></td>
                  <td className="px-3 py-2">{r.customer ? <>{r.case_id ? <Link to={`/post-sales/${r.case_id}`} className="text-forest-700 hover:underline">{r.customer}</Link> : r.customer}
                    <span className="block text-xs text-muted">{r.mobile}</span></> : "—"}</td>
                  <td className="px-3 py-2">{r.booking_code ? <>{r.booking_code}<span className="block text-xs text-muted">{fdate(r.booking_date)}{r.channel_partner ? ` · ${r.channel_partner}` : ""}</span></> : "—"}</td>
                  <td className="px-3 py-2">{r.sales_exec ?? "—"}</td>
                  <td className={num}>{money(r.agreed_price)}</td><td className={num}>{money(r.demanded)}</td><td className={num}>{money(r.received)}</td>
                  <td className={cx(num, (r.overdue ?? 0) > 0 && "text-danger")}>{money(r.dues)}{(r.overdue ?? 0) > 0 && <span className="block text-xs">{inr(r.overdue!)} overdue</span>}</td>
                  <td className={num}>{money(r.balance)}</td>
                  <td className="px-3 py-2">{r.agreement_status ?? "—"}{r.agreement_no && <span className="block text-xs text-muted">{r.agreement_no} · {fdate(r.agreement_date)}</span>}</td>
                  <td className="px-3 py-2">{r.kyc ?? "—"}</td><td className="px-3 py-2">{r.crm ?? "—"}</td>
                  <td className="px-3 py-2">{r.loan ?? "—"}</td><td className="px-3 py-2">{r.possession ?? "—"}</td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-muted">{rows.length} of {q.data.rows.length} flats shown. The Excel download has a summary sheet and one sheet per project.</p>
      </>}
    </div>
  );
}
