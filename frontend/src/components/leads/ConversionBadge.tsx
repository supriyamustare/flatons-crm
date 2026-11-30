import { cx } from "../ui";

/** Each open lead has 30 days from creation to convert. Nothing for booked, lost or junk leads. */
export function ConversionBadge({ days }: { days: number | null | undefined }) {
  if (days === null || days === undefined) return null;
  const over = days < 0;
  return (
    <span title="Each lead has 30 days from creation to convert" className={cx("inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium",
      over ? "bg-danger-soft text-danger" : days <= 7 ? "bg-gold-100 text-gold-800" : "bg-forest-50 text-forest-800")}>
      {over ? "Over 30 days" : days === 0 ? "Last day" : `${days} day${days === 1 ? "" : "s"} left`}
    </span>
  );
}
