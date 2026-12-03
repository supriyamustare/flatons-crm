import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ConversionBadge } from "../components/leads/ConversionBadge";
import { FilterDialog } from "../pages/leads/LeadFilters";
import { EMPTY_FILTERS } from "../lib/leads";
import { makeUser, mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

beforeEach(() => vi.restoreAllMocks());

describe("30 days to convert a lead", () => {
  it("shows days left, the last week, and over 30 days; nothing once booked", () => {
    const { rerender } = render(<ConversionBadge days={30} />);
    expect(screen.getByText("30 days left").className).toContain("forest");
    rerender(<ConversionBadge days={5} />); expect(screen.getByText("5 days left").className).toContain("gold");
    rerender(<ConversionBadge days={0} />); expect(screen.getByText("Last day")).toBeInTheDocument();
    rerender(<ConversionBadge days={-4} />); expect(screen.getByText("Over 30 days").className).toContain("danger");
    rerender(<ConversionBadge days={null} />); expect(screen.queryByText(/days|Over/)).not.toBeInTheDocument();
  });

  it("the filter asks for leads over 30 days", async () => {
    mockApi(makeUser("manager"), { get: { "/projects": [], "/users/assignable": [] } });
    const onApply = vi.fn();
    renderWithProviders(<FilterDialog value={EMPTY_FILTERS} onApply={onApply} onClose={() => {}} canFilterByPerson />);
    await userEvent.selectOptions(await screen.findByLabelText("30-day window"), "overdue");
    await userEvent.click(screen.getByRole("button", { name: "Show leads" }));
    await waitFor(() => expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ conversion: "overdue" })));
    void within;
  });
});
