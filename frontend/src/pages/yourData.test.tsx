import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { errorBody, FakeApi } from "../test/fakeApi";
import { deferred, FakePasswordCheck, NEW_TOKEN, PASSWORD } from "../test/fakeAuth";
import { renderApp, where } from "../test/renderApp";

const ALLOW = /\/reauthentication$/;
const ASK = /\/exports$/;
const DOWNLOAD = /\/exports\/download$/;
const READY = "The file is ready. Look in your browser’s downloads.";
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const button = () => screen.getByRole("button", { name: "Download my archive" });
const field = () => screen.getByLabelText<HTMLInputElement>("Password");

/** What the page handed to the browser to save. */
let saved: string[];
let files: Blob[];

beforeEach(() => {
  saved = [];
  files = [];
  URL.createObjectURL = (file) => `blob:synthetic-${files.push(file as Blob)}`;
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download);
  });
});
afterEach(() => vi.restoreAllMocks());

async function open() {
  const api = new FakeApi();
  api.addNote(api.addPerson({ display_name: "Ada Example" }).id, "Synthetic note");
  api.addPerson({ display_name: "Ben Example" });
  const check = new FakePasswordCheck();
  const { auth } = renderApp({ api, check, entry: "/your-data" });
  await screen.findByRole("heading", { name: "Your data", level: 1 });
  return { api, auth, check };
}

function submit(password = PASSWORD) {
  fireEvent.change(field(), { target: { value: password } });
  fireEvent.click(button());
}

describe("your data", () => {
  it("is linked from the header and says what the file holds before anything is requested", async () => {
    const { api, check } = await open();
    expect(screen.getByRole("link", { name: "Your data" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { name: "Your data" })).toHaveFocus();
    expect(screen.getByText(/everyone in your archive.*private information.*not protected/)).toBeInTheDocument();
    expect(field()).toHaveAttribute("type", "password");
    expect(field()).toHaveAttribute("autocomplete", "current-password");
    expect(field()).toHaveAccessibleDescription(/Enter your password again/);
    expect(api.calls).toHaveLength(0);
    expect(check.signInWithPassword).not.toHaveBeenCalled();
  });

  it("downloads everything after the password, and the user stays signed in", async () => {
    const { api, auth, check } = await open();
    const session = auth.session;
    submit();
    expect(await screen.findByText(READY)).toHaveAttribute("role", "status");
    expect(saved).toEqual([expect.stringMatching(/^relationship-archive-full-export-\d{4}-\d{2}-\d{2}\.json$/)]);
    const file = JSON.parse(await files[0].text()) as { people: { display_name: string }[] };
    expect(file.people.map((p) => p.display_name)).toEqual(["Ada Example", "Ben Example"]);
    expect(api.calls.map((c) => c.path.replace("/api/v1", ""))).toEqual(["/reauthentication", "/exports", "/exports/download"]);
    expect(check.signOut).toHaveBeenCalledTimes(1);
    expect(auth.session).toBe(session);
    expect(where()).toBe("/your-data");
  });

  it("empties the field at once, shows progress, keeps focus and ignores a second click", async () => {
    const { api, check } = await open();
    check.gate = deferred<void>();
    const asked = api.holdNext("POST", ASK);
    button().focus();
    submit();
    expect(await screen.findByText("Checking your password…")).toHaveAttribute("role", "status");
    expect(field()).toHaveValue("");
    expect(field()).toHaveAttribute("readonly");
    expect(button()).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(button());
    await act(async () => check.gate?.resolve());
    expect(await screen.findByText(/Preparing the file/)).toBeInTheDocument();
    fireEvent.click(button());
    expect(button()).toHaveFocus();
    expect(check.signInWithPassword).toHaveBeenCalledTimes(1);
    await act(async () => asked.resolve(reply(503, errorBody("service_unavailable"))));
    expect(await screen.findByRole("alert")).toHaveTextContent(/temporarily unavailable/);
    expect(button()).toHaveAttribute("aria-disabled", "false");
    expect(field()).not.toHaveAttribute("readonly");
  });

  it.each([
    ["", "Enter your password."],
    ["x".repeat(1025), "That password is too long."],
  ])("does not send an unusable password", async (password, message) => {
    const { check } = await open();
    submit(password);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(field()).toHaveFocus();
    expect(check.signInWithPassword).not.toHaveBeenCalled();
  });

  it.each([
    ["a wrong password", { status: 400 }, /could not confirm your password/],
    ["too many attempts", { status: 429 }, /Too many attempts/],
    ["no connection", { name: "AuthRetryableFetchError", status: 0 }, /Check your connection/],
  ])("explains %s, stays signed in and lets the user try again", async (_, error, message) => {
    const { api, check } = await open();
    check.error = error;
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(field()).toHaveFocus();
    expect(field()).toBeInvalid();
    expect(field()).toHaveAccessibleDescription(message);
    expect(field()).toHaveValue("");
    expect(api.calls).toHaveLength(0);
    expect(where()).toBe("/your-data");

    check.error = null;
    submit();
    expect(await screen.findByText(READY)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([ALLOW, ASK])("asks for the password again when the API refuses at %s", async (path) => {
    const { api, check } = await open();
    api.failNext("POST", path, () => reply(403, errorBody("forbidden")));
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not confirm that you have just entered/);
    expect(field()).toHaveFocus();
    expect(check.signOut).toHaveBeenCalledTimes(1);
    expect(saved).toEqual([]);
    expect(where()).toBe("/your-data");
  });

  it.each([ASK, DOWNLOAD])("says what to do when the archive is too large at %s", async (path) => {
    const { api } = await open();
    api.failNext("POST", path, () => reply(413, errorBody("too_large")));
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/too much data for one file.*export people one at a time/);
    expect(saved).toEqual([]);
  });

  it("saves nothing if the file could not be downloaded", async () => {
    const { api } = await open();
    api.failNext("POST", DOWNLOAD, () => reply(500, { error: { ...errorBody("internal_error").error, message: "SECRET" } }));
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong on our side.");
    expect(document.body).not.toHaveTextContent("SECRET");
    expect(saved).toEqual([]);
  });

  it("stops if the user leaves while the password is being checked, and still ends that sign-in", async () => {
    const { api, check } = await open();
    check.gate = deferred<void>();
    submit();
    await waitFor(() => expect(check.signInWithPassword).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("link", { name: "People" }));
    await screen.findByRole("heading", { name: "People" });
    await act(async () => check.gate?.resolve());
    await waitFor(() => expect(check.signOut).toHaveBeenCalledTimes(1));
    expect(api.callsTo("POST", /./)).toHaveLength(0);
  });

  it("saves nothing if the user leaves while the file is being prepared", async () => {
    const { api } = await open();
    const gate = api.holdNext("POST", DOWNLOAD);
    submit();
    await waitFor(() => expect(api.callsTo("POST", DOWNLOAD)).toHaveLength(1));
    fireEvent.click(screen.getByRole("link", { name: "People" }));
    await screen.findByRole("heading", { name: "People" });
    await act(async () => gate.resolve(reply(200, { people: [] })));
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(saved).toEqual([]);
  });

  it("sends the password only to the sign-in service, and keeps it and the new token nowhere", async () => {
    const spies = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => {}));
    const { api } = await open();
    api.failNext("POST", DOWNLOAD, () => reply(500, errorBody("internal_error")));
    submit();
    await screen.findByRole("alert");
    submit();
    await screen.findByText(READY);
    expect(JSON.stringify(api.calls)).not.toContain(PASSWORD);
    for (const value of [PASSWORD, NEW_TOKEN]) expect(document.documentElement.outerHTML).not.toContain(value);
    expect(field()).toHaveValue("");
    expect(api.calls.filter((c) => JSON.stringify(c).includes(NEW_TOKEN)).every((c) => ALLOW.test(c.path))).toBe(true);
    for (const spy of spies) expect(spy).not.toHaveBeenCalled();
    expect(localStorage).toHaveLength(0);
    expect(sessionStorage).toHaveLength(0);
    expect(where()).toBe("/your-data");
  });
});

vi.setConfig({ testTimeout: 15_000 });
