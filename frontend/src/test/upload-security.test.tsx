import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeUser, mockApi } from "./mockApi";
import { renderApp } from "./render";

beforeEach(() => vi.restoreAllMocks());

describe("Connections › Upload security", () => {
  it("shows that built-in checks are on and ClamAV isn't set up", async () => {
    mockApi(makeUser("admin"), { get: { "/integrations": [], "/health/scanner": { builtin: true, clamav: "not configured", required: false } } });
    renderApp("/connections");
    const sec = await screen.findByRole("region", { name: "Upload security" });
    expect(sec).toHaveTextContent("Built-in checksOn");
    expect(sec).toHaveTextContent("ClamAV virus scannerNot set up");
    expect(sec).toHaveTextContent("Uploads continue on the built-in checks");
  });

  it("flags a scanner that's down", async () => {
    mockApi(makeUser("admin"), { get: { "/integrations": [], "/health/scanner": { builtin: true, clamav: "unreachable (ConnectionRefusedError)", required: true } } });
    renderApp("/connections");
    const sec = await screen.findByRole("region", { name: "Upload security" });
    expect(sec).toHaveTextContent("Problem: unreachable");
    expect(sec).toHaveTextContent("Uploads are refused");
  });
});
