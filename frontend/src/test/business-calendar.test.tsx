import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ReminderScheduleDialog } from "../components/inventory/ReminderScheduleDialog";
import { makeUser, mockApi } from "./mockApi";
import { renderApp, renderWithProviders } from "./render";

beforeEach(() => vi.restoreAllMocks());

const thisYear = Number(new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }).slice(0, 4));
const ist = (d: Date) => d.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const state = (o: Record<string, unknown> = {}) => ({
  settings: { working_days: [0, 1, 2, 3, 4, 5], open: "09:30", close: "18:30", move_due_dates: true }, year: thisYear,
  holidays: [{ id: 1, on: ist(new Date()), name: "Diwali", project_id: null, project: null, weekday: "Monday" }],
  projects: [{ id: 1, name: "Habitat" }], day_names: DAYS, can_edit: true, ...o,
});

describe("Calendar › holidays and working days", () => {
  it("shows holidays on the week and lets an admin add one and change working days", async () => {
    const added = state({ holidays: [...state().holidays, { id: 2, on: `${thisYear}-12-25`, name: "Christmas", project_id: 1, project: "Habitat", weekday: "Friday" }] });
    const { post, put } = mockApi(makeUser("admin"), { get: { "/calendar": [], "/business-calendar": state() },
      post: { "/business-calendar/holidays": added }, put: { "/business-calendar/settings": state({ settings: { working_days: [0, 1, 2, 3, 4], open: "09:30", close: "18:30", move_due_dates: true } }) } });
    renderApp("/calendar");
    const week = await screen.findByRole("list", { name: "Week" });
    await waitFor(() => expect(week).toHaveTextContent("Diwali"));
    const panel = await screen.findByRole("region", { name: "Holidays and working days" });
    const form = within(panel).getByRole("form", { name: "Add a holiday" });
    await userEvent.type(within(form).getByLabelText("Date"), `${thisYear}-12-25`);
    await userEvent.type(within(form).getByLabelText("Holiday"), "Christmas");
    await userEvent.selectOptions(within(form).getByLabelText("Applies to"), "1");
    await userEvent.click(within(form).getByRole("button", { name: "Add holiday" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/business-calendar/holidays", { on: `${thisYear}-12-25`, name: "Christmas", project_id: 1 }));
    expect(await within(panel).findByText("Christmas")).toBeInTheDocument();
    expect(within(panel).getByRole("list", { name: `Holidays in ${thisYear}` })).toHaveTextContent("Habitat");
    const settings = within(panel).getByRole("form", { name: "Working days and hours" });
    await userEvent.click(within(settings).getByLabelText("Saturday"));
    await userEvent.click(within(settings).getByRole("button", { name: "Save working days" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/business-calendar/settings", { working_days: [0, 1, 2, 3, 4], open: "09:30", close: "18:30", move_due_dates: true }));
  });

  it("others can see it but not change it", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/calendar": [], "/business-calendar": state({ can_edit: false }) } });
    renderApp("/calendar");
    const panel = await screen.findByRole("region", { name: "Holidays and working days" });
    expect(within(panel).queryByRole("form", { name: "Add a holiday" })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Save working days" })).not.toBeInTheDocument();
    expect(within(panel).getByLabelText("Monday")).toBeDisabled();
  });
});

describe("Project › reminder schedule", () => {
  const steps = [
    { days: -3, label: "Upcoming payment reminder", customer: true, task: false, escalate: "none", when: "3 days before due" },
    { days: 7, label: "CRM executive follow-up", customer: true, task: true, escalate: "none", when: "7 days overdue" },
  ];
  const sched = { project_id: 1, custom: false, steps, default: steps, can_edit: true,
    escalations: { none: "No escalation", supervisor: "Collections supervisor (CRM managers)", manager: "Finance and CRM managers", management: "Management review (management and legal)" } };

  it("edits the steps and saves; duplicate days and no customer step are stopped", async () => {
    const { put } = mockApi(makeUser("crm_manager"), { get: { "/projects/1/reminder-schedule": sched }, put: { "/projects/1/reminder-schedule": { ...sched, custom: true } } });
    renderWithProviders(<ReminderScheduleDialog projectId={1} onClose={() => {}} />);
    const d = await screen.findByRole("dialog", { name: "Reminder schedule" });
    await within(d).findByText("This project uses the default schedule.");
    await userEvent.click(within(d).getByRole("button", { name: /Add step/ }));
    await userEvent.type(within(d).getByLabelText("Day of step 3"), "7");
    await userEvent.type(within(d).getByLabelText("What step 3 is"), "Escalate");
    expect(d).toHaveTextContent("Each step needs its own day");
    expect(within(d).getByRole("button", { name: "Save schedule" })).toBeDisabled();
    await userEvent.clear(within(d).getByLabelText("Day of step 3")); await userEvent.type(within(d).getByLabelText("Day of step 3"), "20");
    await userEvent.selectOptions(within(d).getByLabelText("Escalation on step 3"), "management");
    await userEvent.click(within(d).getByLabelText("Email the customer on step 1"));
    await userEvent.click(within(d).getByLabelText("Email the customer on step 2"));
    expect(d).toHaveTextContent("At least one step must email the customer");
    await userEvent.click(within(d).getByLabelText("Email the customer on step 2"));
    await userEvent.click(within(d).getByRole("button", { name: "Save schedule" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/projects/1/reminder-schedule", { steps: [
      { days: -3, label: "Upcoming payment reminder", customer: false, task: false, escalate: "none" },
      { days: 7, label: "CRM executive follow-up", customer: true, task: true, escalate: "none" },
      { days: 20, label: "Escalate", customer: false, task: false, escalate: "management" },
    ] }));
    expect(await within(d).findByText("This project has its own schedule.")).toBeInTheDocument();
  });

  it("read-only for others", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/projects/1/reminder-schedule": { ...sched, can_edit: false } } });
    renderWithProviders(<ReminderScheduleDialog projectId={1} onClose={() => {}} />);
    const d = await screen.findByRole("dialog", { name: "Reminder schedule" });
    expect(await within(d).findByLabelText("Day of step 1")).toBeDisabled();
    expect(within(d).queryByRole("button", { name: "Save schedule" })).not.toBeInTheDocument();
  });
});
