import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { describeActivity } from "../components/leads/ActivityText";

describe("lead edits that reach other records", () => {
  it("says where the change was also made, and what post-sales kept", () => {
    render(<div>{describeActivity({ type: "updated", details: { changes: { name: "changed", email: "changed" },
      also_updated: ["BKG-00004 name", "PSC-00004 name", "BKG-00004 email"], not_updated: ["PSC-00004 email"] } } as never)}</div>);
    expect(screen.getByText("Also updated on BKG-00004, PSC-00004")).toBeInTheDocument();
    expect(screen.getByText("Left as changed by post-sales: PSC-00004 email")).toBeInTheDocument();
  });
});
