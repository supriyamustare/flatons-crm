import { Link } from "react-router";
import { useBookings } from "../../hooks/useBookings";
import { errorMessage } from "../../lib/api";
import { floorLabel } from "../../lib/inventory";
import { formatMobile, formatRupees } from "../../lib/leads";
import type { Role } from "../../lib/types";
import { POSTSALES_ROLES } from "../../lib/types";
import { Badge, ErrorState, Spinner } from "../ui";

/** Roles the bookings list is open to (same as the server). */
export const BOOKING_VIEWERS: Role[] = ["admin", "manager", "executive", "docs", ...POSTSALES_ROLES];

const day = (d: string | null) => (d ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : null);

/** Booked flats of one project and who booked them, shown on the project page. */
export function ProjectBookings({ projectId, totalUnits, ownOnly }: { projectId: number; totalUnits: number; ownOnly: boolean }) {
  const q = useBookings({ project_id: projectId, status: "booked", page: 1, page_size: 100 });
  const d = q.data;
  return (
    <section aria-labelledby="project-bookings" className="mb-6 rounded-xl bg-white ring-1 ring-line">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-4 py-3">
        <h2 id="project-bookings" className="font-semibold text-forest-900">
          Booked flats{d && <span className="ml-2 font-display text-2xl">{d.total}</span>}
          {d && totalUnits > 0 && <span className="ml-1 text-sm font-normal text-muted">of {totalUnits} flats</span>}
        </h2>
        {d && d.total > 0 && (
          <p className="text-sm text-muted">
            Agreed value <span className="font-medium text-ink">{formatRupees(d.totals.agreed_value)}</span> · Booking amounts{" "}
            <span className="font-medium text-ink">{formatRupees(d.totals.booking_amount)}</span>
          </p>
        )}
      </div>
      {q.isPending ? <div className="p-4"><Spinner label="Loading bookings" /></div>
        : q.isError ? <div className="p-4"><ErrorState message={errorMessage(q.error, "Couldn’t load the bookings.")} onRetry={() => void q.refetch()} /></div>
        : d!.total === 0 ? <p className="px-4 py-6 text-sm text-muted">No flats booked yet{ownOnly ? " by you" : ""}.</p>
        : (
          <>
            <div className="max-h-[26rem] overflow-auto">
              <table className="w-full text-sm">
                <caption className="sr-only">Booked flats in this project</caption>
                <thead className="sticky top-0 bg-white text-xs text-muted"><tr>
                  {["Flat", "Booked by (customer)", "Booking date", "Agreed price", "Booking amount", "Agreement", "Handled by"].map((h, i) => (
                    <th key={h} scope="col" className={`px-3 py-2 font-normal whitespace-nowrap ${i === 3 || i === 4 ? "text-right" : "text-left"}`}>{h}</th>))}
                </tr></thead>
                <tbody>{d!.items.map((b) => {
                  const name = b.customer?.applicant_name || b.customer?.customer_name || b.lead.name;
                  return (
                    <tr key={b.id} className="border-t border-line">
                      <th scope="row" className="px-3 py-2.5 text-left font-normal whitespace-nowrap">
                        <span className="font-medium">Unit {b.unit.unit_no}</span>
                        <span className="block text-xs text-muted">{[b.unit.building, b.unit.floor_number !== null ? floorLabel(b.unit.floor_number) : null].filter(Boolean).join(" · ")}</span>
                      </th>
                      <td className="px-3 py-2.5">
                        <Link to={`/bookings/${b.id}`} className="font-medium text-forest-900 hover:underline">{name}</Link>
                        <span className="block text-xs text-muted">{formatMobile(b.customer?.customer_mobile || b.lead.mobile)} · {b.booking_code}</span>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">{day(b.booking_date)}</td>
                      <td className="px-3 py-2.5 text-right font-medium tabular-nums">{formatRupees(b.agreed_price)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums">{formatRupees(b.booking_amount)}</td>
                      <td className="px-3 py-2.5 whitespace-nowrap">{b.agreement_date ? day(b.agreement_date) : <Badge tone="muted">Pending</Badge>}</td>
                      <td className="px-3 py-2.5">{b.sales_exec?.full_name ?? "—"}</td>
                    </tr>);
                })}</tbody>
              </table>
            </div>
            {d!.total > d!.items.length && (
              <p className="border-t border-line px-4 py-2 text-sm text-muted">Showing the latest {d!.items.length}. <Link to="/bookings" className="text-forest-800 underline">See all in Bookings</Link></p>
            )}
          </>
        )}
    </section>
  );
}
