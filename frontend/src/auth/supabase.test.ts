import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { createAuthClient, createPasswordCheckClient } from "./supabase";

/** These use the real Supabase SDK, with only the network replaced. */
const config = {
  supabaseUrl: "https://synthetic-project.supabase.co",
  supabasePublishableKey: "sb_publishable_synthetic",
  apiBaseUrl: "",
};
const CREDENTIALS = { email: "user@example.test", password: "synthetic-password" };
let signIns = 0;
let calls: { url: string; authorization: string | null }[] = [];

beforeEach(() => {
  signIns = 0;
  calls = [];
  localStorage.clear();
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    calls.push({ url, authorization: new Headers(init?.headers).get("Authorization") });
    if (url.includes("/logout")) return new Response(null, { status: 204 });
    signIns += 1;
    const claims = btoa(JSON.stringify({ sub: "u", exp: Math.floor(Date.now() / 1000) + 3600, n: signIns }));
    const body = {
      access_token: `aaaa.${claims.replaceAll("=", "")}.aaaa`,
      refresh_token: `refresh-${signIns}`,
      token_type: "bearer",
      expires_in: 3600,
      user: { id: "u", email: CREDENTIALS.email },
    };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
});

it("checks a password without storing anything or touching the normal session", async () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const auth = createAuthClient(config);
  const { data: normal } = await auth.signInWithPassword(CREDENTIALS);
  const events: string[] = [];
  auth.onAuthStateChange((event) => events.push(event));
  await vi.waitFor(() => expect(events).toEqual(["INITIAL_SESSION"]));
  const stored = JSON.stringify({ ...localStorage });
  expect(stored).toContain("refresh-1");

  for (let attempt = 0; attempt < 2; attempt += 1) {
    const check = createPasswordCheckClient(config);
    const { data } = await check.signInWithPassword(CREDENTIALS);
    expect(data.session?.access_token).not.toBe(normal.session?.access_token);
    expect(JSON.stringify({ ...localStorage })).toBe(stored);
    expect(await check.signOut({ scope: "local" })).toEqual({ error: null });
    await check.dispose();
    // Only the temporary sign-in is ended at the service.
    const logout = calls.at(-1);
    expect(logout?.url).toMatch(/\/logout\?scope=local$/);
    expect(logout?.authorization).toBe(`Bearer ${data.session?.access_token}`);
  }

  expect(JSON.stringify({ ...localStorage })).toBe(stored);
  expect(sessionStorage).toHaveLength(0);
  expect((await auth.getSession()).data.session?.access_token).toBe(normal.session?.access_token);
  expect(events).toEqual(["INITIAL_SESSION"]);
  expect(warn).not.toHaveBeenCalled();
});
