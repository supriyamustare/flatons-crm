import { useState } from "react";
import type { FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { Alert, Button, SelectInput, TextInput } from "../../components/ui";
import { useToast } from "../../components/Toast";
import { api, errorMessage } from "../../lib/api";

export interface CalendarSettings { working_days: number[]; open: string; close: string; move_due_dates: boolean }
export interface HolidayRow { id: number; on: string; name: string; project_id: number | null; project: string | null; weekday: string }
export interface CalendarState { settings: CalendarSettings; year: number; holidays: HolidayRow[]; projects: { id: number; name: string }[]; day_names: string[]; can_edit: boolean }

export function useBusinessCalendar(year: number) {
  return useQuery({ queryKey: ["business-calendar", year], queryFn: async () => (await api.get<CalendarState>("/business-calendar", { params: { year } })).data });
}

const fdate = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });

function Settings({ s }: { s: CalendarState }) {
  const qc = useQueryClient(); const toast = useToast();
  const [days, setDays] = useState<number[]>(s.settings.working_days);
  const [open, setOpen] = useState(s.settings.open); const [close, setClose] = useState(s.settings.close);
  const [move, setMove] = useState(s.settings.move_due_dates);
  const save = useMutation({
    mutationFn: async () => (await api.put<CalendarState>("/business-calendar/settings", { working_days: days, open, close, move_due_dates: move })).data,
    onSuccess: (d) => { qc.setQueryData(["business-calendar", s.year], d); void qc.invalidateQueries({ queryKey: ["business-calendar"] }); toast("Working days saved"); },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  return (
    <form onSubmit={submit} aria-label="Working days and hours" className="space-y-3">
      {save.isError && <Alert>{errorMessage(save.error)}</Alert>}
      <fieldset><legend className="mb-1 text-sm font-medium">Working days</legend>
        <div className="flex flex-wrap gap-2">{s.day_names.map((n, i) => (
          <label key={n} className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-white px-3 text-sm ring-1 ring-line">
            <input type="checkbox" className="size-4 accent-forest-900" disabled={!s.can_edit} checked={days.includes(i)} onChange={(e) => setDays((d) => (e.target.checked ? [...d, i] : d.filter((x) => x !== i)).sort())} />{n}</label>))}</div>
      </fieldset>
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-36"><TextInput label="Opens" type="time" value={open} disabled={!s.can_edit} onChange={(e) => setOpen(e.target.value)} /></div>
        <div className="w-36"><TextInput label="Closes" type="time" value={close} disabled={!s.can_edit} onChange={(e) => setClose(e.target.value)} /></div>
        <label className="flex min-h-11 items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-forest-900" disabled={!s.can_edit} checked={move} onChange={(e) => setMove(e.target.checked)} />Move demand due dates off holidays and non-working days</label>
      </div>
      <p className="text-xs text-muted">Scheduled payment reminders go out on working days only: a step that falls on a holiday goes out on the next working day.</p>
      {s.can_edit && <Button type="submit" loading={save.isPending} disabled={days.length === 0 || close <= open}>Save working days</Button>}
    </form>
  );
}

/** Calendar › Holidays & working days (spec: holiday/calendar master). Admins edit; everyone sees it. */
export function HolidaysPanel() {
  const [year, setYear] = useState(() => Number(new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }).slice(0, 4)));
  const q = useBusinessCalendar(year);
  const qc = useQueryClient(); const toast = useToast();
  const [f, setF] = useState({ on: "", name: "", project_id: "" });
  const act = useMutation({
    mutationFn: async (v: { add?: true; id?: number }) => (v.add
      ? await api.post<CalendarState>("/business-calendar/holidays", { on: f.on, name: f.name, project_id: f.project_id ? Number(f.project_id) : null })
      : await api.delete<CalendarState>(`/business-calendar/holidays/${v.id}`)).data,
    onSuccess: (d, v) => { qc.setQueryData(["business-calendar", d.year], d); if (d.year !== year) setYear(d.year); if (v.add) setF({ on: "", name: "", project_id: "" }); toast(v.add ? "Holiday added" : "Holiday removed"); },
  });
  if (q.isError) return <Alert>{errorMessage(q.error, "Couldn’t load the holiday calendar.")}</Alert>;
  if (!q.data) return <div className="h-40 animate-pulse rounded-xl bg-white" />;
  const s = q.data;
  return (
    <section aria-label="Holidays and working days" className="mt-8 space-y-4 rounded-xl bg-white p-5 ring-1 ring-line">
      <h2 className="font-display text-xl text-forest-900">Holidays &amp; working days</h2>
      <Settings key={JSON.stringify(s.settings)} s={s} />
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
        <h3 className="font-semibold">Holidays in</h3>
        <Button variant="secondary" aria-label="Previous year" onClick={() => setYear(year - 1)}>‹</Button><span className="text-sm font-medium">{year}</span><Button variant="secondary" aria-label="Next year" onClick={() => setYear(year + 1)}>›</Button>
      </div>
      {act.isError && <Alert>{errorMessage(act.error)}</Alert>}
      {s.can_edit && (
        <form aria-label="Add a holiday" onSubmit={(e) => { e.preventDefault(); act.mutate({ add: true }); }} className="flex flex-wrap items-end gap-3">
          <div className="w-44"><TextInput label="Date" type="date" value={f.on} onChange={(e) => setF({ ...f, on: e.target.value })} required /></div>
          <div className="w-56"><TextInput label="Holiday" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} maxLength={120} placeholder="e.g. Diwali" required /></div>
          <div className="w-56"><SelectInput label="Applies to" value={f.project_id} onChange={(e) => setF({ ...f, project_id: e.target.value })}><option value="">All projects</option>{s.projects.map((p) => <option key={p.id} value={p.id}>{p.name} only</option>)}</SelectInput></div>
          <Button type="submit" loading={act.isPending} disabled={!f.on || f.name.trim().length < 2}>Add holiday</Button>
        </form>
      )}
      {s.holidays.length === 0 ? <p className="text-sm text-muted">No holidays in {year}.</p> : (
        <ul aria-label={`Holidays in ${year}`} className="divide-y divide-line text-sm">{s.holidays.map((h) => (
          <li key={h.id} className="flex items-center gap-3 py-2">
            <span className="w-32 tabular-nums">{fdate(h.on)}</span><span className="w-24 text-muted">{h.weekday}</span>
            <span className="flex-1 font-medium">{h.name}</span><span className="text-xs text-muted">{h.project ?? "All projects"}</span>
            {s.can_edit && <button type="button" aria-label={`Remove ${h.name}`} onClick={() => act.mutate({ id: h.id })} className="rounded p-2 text-muted hover:text-danger"><Trash2 className="size-4" aria-hidden /></button>}
          </li>))}</ul>)}
    </section>
  );
}
