import type { ReactNode } from "react";
import axios from "axios";
import { useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { Alert, cx } from "../components/ui";

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = any;

/** The portal's own client: only /api/portal, no staff sign-in logic. */
export const papi = axios.create({ baseURL: "/api/portal", withCredentials: true });

export const inr = (n: number | null | undefined) => (n == null ? "—" : `₹ ${Math.round(n).toLocaleString("en-IN")}`);

export const fdate = (d?: string | null) => (d ? new Date(d.length === 10 ? `${d}T00:00:00` : d).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—");

export const msg = (e: Any, fallback = "Something went wrong. Please try again.") => e?.response?.data?.detail && typeof e.response.data.detail === "string" ? e.response.data.detail : fallback;

export function useCaseData(path: string) {
  const { caseId } = useParams();
  return useQuery({ queryKey: ["portal", caseId, path], enabled: !!caseId, queryFn: async () => (await papi.get<Any>(`/cases/${caseId}/${path}`)).data });
}

export const Card = ({ title, children, className }: { title?: string; children: ReactNode; className?: string }) =>
  <section aria-label={title} className={cx("rounded-2xl bg-white p-5 ring-1 ring-line", className)}>{title && <h2 className="mb-3 text-base font-semibold">{title}</h2>}{children}</section>;

export function Loading({ q }: { q: Any }) {
  if (q.isError) return <Alert>{msg(q.error, "We couldn’t load this. Please try again.")}</Alert>;
  return <div className="h-40 animate-pulse rounded-2xl bg-white" />;
}
