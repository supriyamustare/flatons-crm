import { useSearchParams } from "react-router";
import { cx } from "../../components/ui";
import { useCurrentUser } from "../../hooks/useAuth";
import type { Role } from "../../lib/types";
import { ReportsPage } from "../ReportsPage";
import { FlatReport } from "./FlatReport";
import { SatisfactionReport } from "./SatisfactionReport";

export const FLAT_REPORT_ROLES: Role[] = ["admin", "management", "manager", "crm_manager", "postsales_exec", "finance", "finance_approver", "auditor"];
export const SALES_REPORT_ROLES: Role[] = ["admin", "manager", "executive"];
export const SATISFACTION_ROLES: Role[] = ["admin", "management", "crm_manager", "postsales_exec", "auditor"];

/** Reports: flat-wise project reports and the sales team's reports, for whoever can see each. */
export function ReportsHub() {
  const me = useCurrentUser();
  const [params, setParams] = useSearchParams();
  const views = [
    ...(FLAT_REPORT_ROLES.includes(me.role) ? [{ key: "flats", label: "Flat-wise" }] : []),
    ...(SATISFACTION_ROLES.includes(me.role) ? [{ key: "satisfaction", label: "Satisfaction" }] : []),
    ...(SALES_REPORT_ROLES.includes(me.role) ? [{ key: "sales", label: "Sales" }] : []),
  ];
  // the dashboard links to the sales reports with ?report=staff
  const asked = params.get("view") ?? (params.get("report") ? "sales" : null);
  const view = views.find((v) => v.key === asked)?.key ?? views[0]?.key;
  const switcher = views.length > 1 ? (
    <div role="tablist" aria-label="Report type" className="mb-4 inline-flex gap-1 rounded-xl bg-white p-1 ring-1 ring-line">
      {views.map((v) => (
        <button key={v.key} type="button" role="tab" aria-selected={view === v.key} onClick={() => setParams({ view: v.key })}
          className={cx("min-h-11 rounded-lg px-4 text-sm", view === v.key ? "bg-forest-900 text-white" : "hover:bg-forest-50")}>{v.label}</button>
      ))}
    </div>
  ) : null;
  if (view === "flats") return <FlatReport switcher={switcher} />;
  if (view === "satisfaction") return <SatisfactionReport switcher={switcher} />;
  if (view === "sales") return <ReportsPage switcher={switcher} />;
  return <p className="text-sm text-muted">No reports for your role.</p>;
}
