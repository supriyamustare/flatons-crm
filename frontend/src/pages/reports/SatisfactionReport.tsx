import { useState } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ErrorState, PageHeader, SelectInput, cx } from "../../components/ui";
import { api, errorMessage } from "../../lib/api";

interface Block {
  requests: number; responses: number; response_rate: number | null; avg_rating: number | null; distribution: Record<string, number>; negative: number; unresolved: number;
  repeat_complainants: number; reviews_open: number; reviews_overdue: number; actions_closed: number;
}
interface Group extends Block { key: string; label: string }
interface Review { number: string; case_id: number; customer: string; project: string; event_label: string; department_label: string; rating: number | null; unresolved: boolean | null; status: string; owner: string | null; due: string | null; overdue: boolean }
interface Data { as_of: string; overall: Block; by_department: Group[]; by_project: Group[]; by_event: Group[]; open_reviews: Review[]; projects: { id: number; name: string }[] }

const na = (v: number | null, suffix = "") => (v === null ? "N/A" : `${v}${suffix}`);
const fdate = (d: string | null) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short" }) : "—");

function Table({ title, rows }: { title: string; rows: Group[] }) {
  const num = "px-3 py-2 text-right tabular-nums";
  return (
    <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-line">
      <table className="w-full min-w-[760px] text-sm">
        <caption className="px-4 pt-3 text-left font-semibold">{title}</caption>
        <thead className="text-xs text-muted"><tr>
          <th scope="col" className="px-3 py-2 text-left font-medium">{title.replace("By ", "").replace(/^\w/, (c) => c.toUpperCase())}</th>
          {["Asked", "Answered", "Response rate", "Average rating", "Negative", "Unresolved", "Reviews open", "Overdue", "Actions closed"].map((h) => <th key={h} scope="col" className="px-3 py-2 text-right font-medium">{h}</th>)}
        </tr></thead>
        <tbody>
          {rows.length === 0 && <tr><td colSpan={10} className="px-3 py-6 text-center text-muted">No feedback yet.</td></tr>}
          {rows.map((r) => (
            <tr key={r.key} className="border-t border-line">
              <th scope="row" className="px-3 py-2 text-left font-normal">{r.label}</th>
              <td className={num}>{r.requests}</td><td className={num}>{r.responses}</td><td className={num}>{na(r.response_rate, "%")}</td>
              <td className={cx(num, r.avg_rating !== null && r.avg_rating < 3 && "text-danger")}>{na(r.avg_rating)}</td>
              <td className={num}>{r.negative}</td><td className={num}>{r.unresolved}</td><td className={num}>{r.reviews_open}</td>
              <td className={cx(num, r.reviews_overdue > 0 && "text-danger")}>{r.reviews_overdue}</td><td className={num}>{r.actions_closed}</td>
            </tr>))}
        </tbody>
      </table>
    </div>
  );
}

/** Reports › Satisfaction: feedback after agreement, complaints, inspection and possession, by department and project. */
export function SatisfactionReport({ switcher }: { switcher?: ReactNode }) {
  const [project, setProject] = useState("");
  const q = useQuery({ queryKey: ["feedback-report", project], queryFn: async () => (await api.get<Data>("/feedback-report", { params: project ? { project_id: project } : {} })).data });
  return (
    <div className="space-y-4">
      <PageHeader title="Reports" description="Customer satisfaction after agreement, complaints, inspection and possession, and the reviews negative feedback opened" />
      {switcher}
      <div className="w-56"><SelectInput label="Project" value={project} onChange={(e) => setProject(e.target.value)}>
        <option value="">All projects</option>{q.data?.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </SelectInput></div>
      {q.isError && <ErrorState message={errorMessage(q.error, "Couldn’t load the report.")} onRetry={() => void q.refetch()} />}
      {q.isPending && <div className="h-64 animate-pulse rounded-xl bg-white" />}
      {q.data && <>
        <dl aria-label="Overall" className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-3 lg:grid-cols-6">
          {([["Average rating", na(q.data.overall.avg_rating, " / 5")], ["Answered", `${q.data.overall.responses} of ${q.data.overall.requests}`], ["Response rate", na(q.data.overall.response_rate, "%")],
            ["Negative", String(q.data.overall.negative)], ["Reviews open", String(q.data.overall.reviews_open)], ["Reviews overdue", String(q.data.overall.reviews_overdue)]] as const)
            .map(([l, v]) => <div key={l} className={cx("rounded-lg p-3 ring-1 ring-line", l === "Reviews overdue" && q.data.overall.reviews_overdue > 0 ? "bg-danger-soft" : "bg-white")}>
              <dt className="text-xs text-muted">{l}</dt><dd className="font-semibold tabular-nums">{v}</dd></div>)}
        </dl>
        <div className="overflow-x-auto rounded-xl bg-white ring-1 ring-line">
          <table className="w-full min-w-[760px] text-sm">
            <caption className="px-4 pt-3 text-left font-semibold">Reviews still open</caption>
            <thead className="text-xs text-muted"><tr>{["Feedback", "Customer", "Project", "After", "Department", "Rating", "Status", "Owner", "Due"].map((h) => <th key={h} scope="col" className="px-3 py-2 text-left font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {q.data.open_reviews.length === 0 && <tr><td colSpan={9} className="px-3 py-6 text-center text-muted">No open reviews.</td></tr>}
              {q.data.open_reviews.map((r) => (
                <tr key={r.number} className="border-t border-line">
                  <th scope="row" className="px-3 py-2 text-left font-normal"><Link to={`/post-sales/${r.case_id}?tab=feedback`} className="text-forest-700 hover:underline">{r.number}</Link></th>
                  <td className="px-3 py-2">{r.customer}</td><td className="px-3 py-2">{r.project}</td><td className="px-3 py-2">{r.event_label}</td><td className="px-3 py-2">{r.department_label}</td>
                  <td className="px-3 py-2">{r.rating ?? "—"}/5{r.unresolved ? " · unresolved" : ""}</td><td className="px-3 py-2">{r.status}</td><td className="px-3 py-2">{r.owner ?? "—"}</td>
                  <td className={cx("px-3 py-2", r.overdue && "font-medium text-danger")}>{fdate(r.due)}{r.overdue ? " (overdue)" : ""}</td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <Table title="By department" rows={q.data.by_department} />
        <Table title="By project" rows={q.data.by_project} />
        <Table title="By event" rows={q.data.by_event} />
        <p className="text-xs text-muted">Negative = rated 1–2, or something still unresolved. Response rate and average are N/A until there are answers. Complaint ratings come from the satisfaction score the customer gives when confirming a resolution.</p>
      </>}
    </div>
  );
}
