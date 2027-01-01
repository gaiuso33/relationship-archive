import { describe, expect, it, vi } from "vitest";

import { errorBody, FakeApi, TOKEN } from "../test/fakeApi";
import { NEW_TOKEN } from "../test/fakeAuth";
import { createApiClient } from "./client";
import { allowArchiveExport, archiveFileName, exportArchive, exportFileName, exportPerson } from "./exports";

const ASK = /\/exports$/;
const DOWNLOAD = /\/exports\/download$/;
const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function setup(fetchImpl?: typeof fetch) {
  const api = new FakeApi();
  const person = api.addPerson();
  const onUnauthorized = vi.fn();
  const client = createApiClient({
    baseUrl: "https://api.example.test",
    getAccessToken: async () => TOKEN,
    onUnauthorized,
    fetchImpl: fetchImpl ?? api.fetch,
  });
  return { api, person, client, onUnauthorized };
}

describe("exportPerson", () => {
  it("asks for a ticket, uses it, and returns exactly the bytes the server sent", async () => {
    const { api, person, client } = setup();
    // Parsing and rewriting this would change it.
    const bytes = '{\n  "people": [{"display_name": "Pérson \\u0041 🎂", "n": 1.0}]\n}\n';
    api.failNext("POST", DOWNLOAD, () => new Response(bytes, { headers: { "Content-Type": "application/json; charset=utf-8" } }));

    const file = await exportPerson(client, person.id);

    expect(await file.text()).toBe(bytes);
    const [ask, download] = api.calls;
    expect(api.calls).toHaveLength(2);
    expect(ask).toMatchObject({ method: "POST", path: "/api/v1/exports", body: { scope: "person", person_id: person.id } });
    const [ticket] = api.tickets.keys();
    expect(download).toMatchObject({ method: "POST", path: "/api/v1/exports/download", body: { scope: "person", ticket } });
    expect(api.calls.map((c) => c.search)).toEqual(["", ""]);
    expect(api.calls.every((c) => c.authorization === `Bearer ${TOKEN}`)).toBe(true);
  });

  it("uses a new ticket every time", async () => {
    const { api, person, client } = setup();
    await exportPerson(client, person.id);
    await exportPerson(client, person.id);
    const used = api.callsTo("POST", DOWNLOAD).map((c) => (c.body as { ticket: string }).ticket);
    expect(new Set(used).size).toBe(2);
  });

  it("says a missing person is not found, and a refused ticket is worth another try", async () => {
    const { api, person, client } = setup();
    await expect(exportPerson(client, "not-a-uuid")).rejects.toMatchObject({ kind: "not_found" });
    expect(api.calls).toHaveLength(0);
    await expect(exportPerson(client, api.nextId())).rejects.toMatchObject({ kind: "not_found" });
    expect(api.callsTo("POST", DOWNLOAD)).toHaveLength(0);
    api.failNext("POST", DOWNLOAD, () => reply(404, errorBody("not_found")));
    await expect(exportPerson(client, person.id)).rejects.toMatchObject({ kind: "server", status: 404, requestId: "req-test" });
  });

  it.each([{}, { ticket: 5 }, { ticket: "short" }, { ticket: `${"a".repeat(42)}/` }, null])(
    "does not use a malformed ticket: %j",
    async (body) => {
      const { api, person, client } = setup();
      api.failNext("POST", ASK, () => reply(201, body));
      await expect(exportPerson(client, person.id)).rejects.toMatchObject({ kind: "unexpected" });
      expect(api.callsTo("POST", DOWNLOAD)).toHaveLength(0);
    },
  );

  it.each([
    ["a web page", () => new Response("<html></html>", { headers: { "Content-Type": "text/html" } })],
    ["no type", () => new Response(new Uint8Array([123, 125]))],
    ["no content", () => new Response(null, { status: 204 })],
  ])("does not treat %s as the file", async (_, respond) => {
    const { api, person, client } = setup();
    api.failNext("POST", DOWNLOAD, respond);
    await expect(exportPerson(client, person.id)).rejects.toMatchObject({ kind: "unexpected" });
  });

  it("reports a connection lost part of the way through the file", async () => {
    const { api, person, client } = setup();
    const cut = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('{"people": ['));
        controller.error(new TypeError("SECRET"));
      },
    });
    api.failNext("POST", DOWNLOAD, () => new Response(cut, { headers: { "Content-Type": "application/json" } }));
    await expect(exportPerson(client, person.id)).rejects.toMatchObject({ kind: "network" });
  });

  it("ends the session when the download is refused with a 401", async () => {
    const { api, person, client, onUnauthorized } = setup();
    api.failNext("POST", DOWNLOAD, () => reply(401, errorBody("unauthorized")));
    await expect(exportPerson(client, person.id)).rejects.toMatchObject({ kind: "unauthorized" });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });
});

describe("exportArchive", () => {
  it("sends the new token only in the body, then uses one ticket for the archive", async () => {
    const { api, client } = setup();
    await allowArchiveExport(client, NEW_TOKEN);
    const file = await exportArchive(client);

    expect(JSON.parse(await file.text())).toMatchObject({ scope: "archive", people: [{ display_name: "Ada Example" }] });
    const [allow, ask, download] = api.calls;
    expect(api.calls).toHaveLength(3);
    const body = { access_token: NEW_TOKEN, purpose: "archive_export" };
    expect(allow).toMatchObject({ method: "POST", path: "/api/v1/reauthentication", body });
    expect(ask).toMatchObject({ method: "POST", path: "/api/v1/exports", body: { scope: "archive" } });
    expect(download).toMatchObject({ path: "/api/v1/exports/download", body: { scope: "archive", ticket: expect.any(String) } });
    expect(api.calls.every((c) => c.search === "" && c.authorization === `Bearer ${TOKEN}`)).toBe(true);
  });

  it("is refused without a new sign-in, which does not end the session", async () => {
    const { api, client, onUnauthorized } = setup();
    await expect(allowArchiveExport(client, "another-token")).rejects.toMatchObject({ kind: "forbidden" });
    await expect(exportArchive(client)).rejects.toMatchObject({ kind: "forbidden", status: 403 });
    expect(api.callsTo("POST", DOWNLOAD)).toHaveLength(0);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});

it("names the file with the UTC date", () => {
  expect(archiveFileName(new Date("2026-12-30T23:30:00-05:00"))).toBe("relationship-archive-full-export-2026-12-31.json");
  expect(exportFileName(new Date("2026-12-30T23:30:00-05:00"))).toBe("relationship-archive-export-2026-12-31.json");
});
