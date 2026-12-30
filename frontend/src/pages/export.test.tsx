import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { errorBody, FakeApi } from "../test/fakeApi";
import { renderApp, where } from "../test/renderApp";

const ASK = /\/exports$/;
const DOWNLOAD = /\/exports\/download$/;
const READY = "The file is ready. Look in your browser’s downloads.";
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const button = () => screen.getByRole("button", { name: "Export person" });

/** What the page handed to the browser to save. */
let saved: { name: string; href: string }[];
let files: Blob[];
const revoke = vi.fn();

beforeEach(() => {
  saved = [];
  files = [];
  revoke.mockClear();
  // jsdom has neither of these, and does not download.
  URL.createObjectURL = (file) => `blob:synthetic-${files.push(file as Blob)}`;
  URL.revokeObjectURL = revoke;
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push({ name: this.download, href: this.href });
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function open() {
  const api = new FakeApi();
  const person = api.addPerson({ display_name: "Ada Example" });
  api.addNote(person.id, "Synthetic note");
  renderApp({ api, entry: `/people/${person.id}` });
  await screen.findByRole("heading", { name: "Ada Example" });
  return { api, person };
}

describe("export person", () => {
  it("warns that the file is private before anything is requested", async () => {
    const { api } = await open();
    expect(button()).toHaveAccessibleDescription(/all of their notes.*private information.*not protected/);
    expect(screen.getByRole("heading", { name: "Export", level: 2 })).toBeInTheDocument();
    expect(api.callsTo("POST", ASK)).toHaveLength(0);
  });

  it("saves the file under a name without the person's name, and says so", async () => {
    const { person } = await open();
    fireEvent.click(button());
    expect(await screen.findByText(READY)).toHaveAttribute("role", "status");
    expect(saved).toEqual([
      { name: expect.stringMatching(/^relationship-archive-export-\d{4}-\d{2}-\d{2}\.json$/), href: "blob:synthetic-1" },
    ]);
    expect(await files[0].text()).toContain("Synthetic note");
    expect(where()).toBe(`/people/${person.id}`);
    expect(document.querySelector("a[download]")).toBeNull();
  });

  it("shows progress, keeps keyboard focus and ignores a second click", async () => {
    const { api } = await open();
    const gate = api.holdNext("POST", ASK);
    button().focus();
    fireEvent.click(button());
    expect(await screen.findByText("Preparing the file…")).toHaveAttribute("role", "status");
    expect(button()).toHaveAttribute("aria-disabled", "true");
    expect(button()).toHaveFocus();
    fireEvent.click(button());
    expect(api.callsTo("POST", ASK)).toHaveLength(1);
    await act(async () => gate.resolve(reply(503, errorBody("service_unavailable"))));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(button()).toHaveAttribute("aria-disabled", "false");
    expect(button()).toHaveFocus();
  });

  it("explains a failure, saves nothing, and tries again with a new ticket", async () => {
    const { api } = await open();
    api.failNext("POST", DOWNLOAD, () => reply(404, { error: { ...errorBody("not_found").error, message: "SECRET" } }));
    fireEvent.click(button());
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong on our side. Please try again.");
    expect(document.body).not.toHaveTextContent("SECRET");
    expect(saved).toEqual([]);

    fireEvent.click(button());
    expect(await screen.findByText(READY)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    const used = api.callsTo("POST", DOWNLOAD).map((c) => (c.body as { ticket: string }).ticket);
    expect(new Set(used).size).toBe(2);
    expect(saved).toHaveLength(1);
  });

  it("saves nothing if the user leaves while the file is being prepared", async () => {
    const { api } = await open();
    const gate = api.holdNext("POST", DOWNLOAD);
    fireEvent.click(button());
    await waitFor(() => expect(api.callsTo("POST", DOWNLOAD)).toHaveLength(1));
    fireEvent.click(screen.getByRole("link", { name: "Back to people" }));
    await screen.findByRole("heading", { name: "People" });
    await act(async () => gate.resolve(reply(200, { people: [] })));
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(saved).toEqual([]);
  });

  it("releases the file from memory afterwards", async () => {
    await open();
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    fireEvent.click(button());
    await act(async () => {
      for (let i = 0; i < 50 && saved.length === 0; i += 1) await new Promise((resolve) => setImmediate(resolve));
    });
    expect(saved).toHaveLength(1);
    expect(revoke).not.toHaveBeenCalled();
    vi.advanceTimersByTime(10_000);
    expect(revoke).toHaveBeenCalledExactlyOnceWith("blob:synthetic-1");
  });

  it("puts nothing in the console, storage or the address", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => {}));
    const { api, person } = await open();
    api.failNext("POST", DOWNLOAD, () => reply(500, errorBody("internal_error")));
    fireEvent.click(button());
    await screen.findByRole("alert");
    fireEvent.click(button());
    await screen.findByText(READY);
    for (const spy of spies) expect(spy).not.toHaveBeenCalled();
    expect(localStorage).toHaveLength(0);
    expect(sessionStorage).toHaveLength(0);
    expect(where()).toBe(`/people/${person.id}`);
  });
});

vi.setConfig({ testTimeout: 15_000 });
