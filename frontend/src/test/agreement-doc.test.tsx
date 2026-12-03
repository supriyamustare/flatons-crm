import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AgreementWordDoc } from "../pages/postsales/AgreementWordDoc";
import { makeUser, mockApi } from "./mockApi";
import { renderApp, renderWithProviders } from "./render";

beforeEach(() => { vi.restoreAllMocks(); delete (window as { DocsAPI?: unknown }).DocsAPI; });

const v = (version: number, extra = {}) => ({ id: version, version, source: version === 1 ? "template" : "edited", created_at: "2026-12-01T05:00:00Z", by: "Pooja Test",
  sent_at: null, sent_to: null, sent_by: null, url: `/api/post-sales/cases/4/agreement-doc/${version}/download`,
  pdf_url: `/api/post-sales/cases/4/agreement-doc/${version}/pdf`, pdf_error: null, ...extra });
const st = (versions: unknown[], extra = {}) => ({ template_available: true, editor_problem: null, can_edit: true, can_send: versions.length > 0, versions, ...extra });

describe("agreement Word document", () => {
  it("creates the draft from the template", async () => {
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/agreement-doc": st([]) }, post: { "/post-sales/cases/4/agreement-doc/create": st([v(1)]) } });
    renderWithProviders(<AgreementWordDoc caseId={4} />);
    await userEvent.click(await screen.findByRole("button", { name: "Create draft from template" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/agreement-doc/create", {}));
    expect(await screen.findByRole("link", { name: "Open in Word editor" })).toHaveAttribute("href", "/agreement-editor/4");
  });

  it("lists versions and sends the latest after confirming", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/agreement-doc": st([v(2), v(1)]) },
      post: { "/post-sales/cases/4/agreement-doc/send": st([v(2, { sent_at: "2026-12-01T06:00:00Z", sent_to: "anita@example.com" }), v(1)], { message: "Version 2 queued for anita@example.com" }) } });
    renderWithProviders(<AgreementWordDoc caseId={4} />);
    const sec = await screen.findByRole("region", { name: "Agreement Word document" });
    expect(within(sec).getByRole("list", { name: "Versions" })).toHaveTextContent("Version 2 · saved in the editor by Pooja Test");
    await userEvent.click(within(sec).getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/agreement-doc/send", undefined));
    expect(await within(sec).findByText(/sent to anita@example.com/)).toBeInTheDocument();
  });

  it("shows nothing for a project without a template", async () => {
    mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/agreement-doc": st([], { template_available: false }) } });
    const { container } = renderWithProviders(<AgreementWordDoc caseId={4} />);
    await new Promise((r) => setTimeout(r, 50));
    expect(container.querySelector("section")).toBeNull();
  });

  it("the editor page opens the Word editor; Save, then Send", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const DocEditor = vi.fn(function (this: { destroyEditor: () => void }) { this.destroyEditor = () => {}; });
    (window as { DocsAPI?: unknown }).DocsAPI = { DocEditor };
    let versions = [v(1)];
    const { get, post } = mockApi(makeUser("postsales_exec"), { get: {} });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const origGet = get.getMockImplementation() as any; const origPost = post.getMockImplementation() as any; // eslint-disable-line @typescript-eslint/no-explicit-any
    get.mockImplementation(async (url: string, ...rest: unknown[]) => {
      if (url === "/post-sales/cases/4/agreement-doc") return { data: st(versions) } as never;
      if (url === "/post-sales/cases/4/agreement-doc/editor") return { data: { config: { document: { key: "k1" }, editorConfig: {}, token: "t" }, api_js: "x", version: 1 } } as never;
      return origGet(url, ...rest);
    });
    post.mockImplementation(async (url: string, ...rest: unknown[]) => {
      if (!url.includes("agreement-doc")) return origPost(url, ...rest);
      if (url.endsWith("/save")) { versions = [v(2), v(1)]; return { data: { ...st([v(1)]), message: "Saving…" } } as never; }
      return { data: { ...st(versions), message: "Version 2 queued for anita@example.com" } } as never;
    });
    renderApp("/agreement-editor/4");
    await waitFor(() => expect(DocEditor).toHaveBeenCalledWith("onlyoffice-editor", expect.objectContaining({ token: "t", height: "100%" })));
    const send = await screen.findByRole("button", { name: "Send to customer" });
    expect(send).toBeDisabled();  // save first
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/agreement-doc/save", undefined));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send to customer" })).toBeEnabled(), { timeout: 5000 });
    await userEvent.click(screen.getByRole("button", { name: "Send to customer" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/agreement-doc/send", undefined));
  });
});

describe("agreement PDF", () => {
  it("shows the PDF of each version; a failed PDF offers Make PDF and blocks sending", async () => {
    const failed = v(1, { pdf_url: null, pdf_error: "The PDF couldn't be made (RuntimeError: conversion error -4)" });
    const { post } = mockApi(makeUser("postsales_exec"), { get: { "/post-sales/cases/4/agreement-doc": st([failed], { can_send: false }) },
      post: { "/post-sales/cases/4/agreement-doc/1/pdf": { ...st([v(1)]), message: "PDF ready for version 1" } } });
    renderWithProviders(<AgreementWordDoc caseId={4} />);
    const sec = await screen.findByRole("region", { name: "Agreement Word document" });
    expect(sec).toHaveTextContent("conversion error -4");
    expect(within(sec).queryByRole("button", { name: "Send to customer" })).not.toBeInTheDocument();
    await userEvent.click(within(sec).getByRole("button", { name: "Make PDF" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/post-sales/cases/4/agreement-doc/1/pdf", undefined));
    expect(await within(sec).findByRole("link", { name: "View PDF" })).toHaveAttribute("href", "/api/post-sales/cases/4/agreement-doc/1/pdf");
    expect(within(sec).getByRole("button", { name: "Send to customer" })).toBeInTheDocument();
  });

  it("in the editor, Send waits until the saved version's PDF is ready", async () => {
    const DocEditor = vi.fn(function (this: { destroyEditor: () => void }) { this.destroyEditor = () => {}; });
    (window as { DocsAPI?: unknown }).DocsAPI = { DocEditor };
    let versions = [v(1)];
    const { get, post } = mockApi(makeUser("postsales_exec"), { get: {} });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const origGet = get.getMockImplementation() as any; const origPost = post.getMockImplementation() as any; // eslint-disable-line @typescript-eslint/no-explicit-any
    get.mockImplementation(async (url: string, ...rest: unknown[]) => {
      if (url === "/post-sales/cases/4/agreement-doc") return { data: st(versions) } as never;
      if (url === "/post-sales/cases/4/agreement-doc/editor") return { data: { config: { document: { key: "k1" }, editorConfig: {}, token: "t" }, api_js: "x", version: 1 } } as never;
      return origGet(url, ...rest);
    });
    post.mockImplementation(async (url: string, ...rest: unknown[]) => {
      if (!url.includes("agreement-doc")) return origPost(url, ...rest);
      versions = [v(2, { pdf_url: null }), v(1)];  // saved, PDF still being made
      return { data: { ...st([v(1)]), message: "Saving…" } } as never;
    });
    renderApp("/agreement-editor/4");
    await waitFor(() => expect(DocEditor).toHaveBeenCalled());
    await userEvent.click(await screen.findByRole("button", { name: "Save" }));
    expect(await screen.findByText(/saving and making the PDF/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send to customer" })).toBeDisabled();
    versions = [v(2), v(1)];  // the PDF is ready
    await waitFor(() => expect(screen.getByRole("button", { name: "Send to customer" })).toBeEnabled(), { timeout: 6000 });
    expect(screen.getByRole("link", { name: "View PDF" })).toHaveAttribute("href", "/api/post-sales/cases/4/agreement-doc/2/pdf");
  }, 10000);
});
