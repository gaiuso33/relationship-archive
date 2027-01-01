import { randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";

import { expect, test } from "@playwright/test";

function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set. Run this through "npm run test:e2e".`);
  return value;
}

test("sign in, add a person and a note, see both again, export them and the whole archive, and delete them", async ({ page, request }) => {
  const run = randomBytes(4).toString("hex");
  const name = `Synthetic Person ${run}`;
  const note = `Synthetic note ${run}: suggested a trail walk.`;
  const notes = page.getByRole("list", { name: "Notes, newest first" });

  await test.step("a signed-out visitor is sent to sign in, then back", async () => {
    await page.goto("/people");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await page.getByLabel("Email").fill(required("E2E_EMAIL"));
    await page.getByLabel("Password").fill(required("E2E_PASSWORD"));
    await page.getByRole("button", { name: "Sign in" }).click();
    // This text needs an answer from the API, so the backend has accepted the token.
    await expect(page.getByText("You have not added anyone yet.")).toBeVisible();
    await expect(page).toHaveURL(/\/people$/);
  });

  await test.step("add a person", async () => {
    await page.getByRole("link", { name: "Add your first person" }).click();
    await page.getByLabel("Name", { exact: true }).fill(name);
    await page.getByLabel("Birthday (optional)").fill("1990-03-12");
    await page.getByLabel("New interest").fill("hiking");
    await page.getByRole("button", { name: "Add interest" }).click();
    await page.getByRole("button", { name: "Add person" }).click();
    await expect(page.getByText("Person added.")).toBeVisible();
  });

  await test.step("add a note", async () => {
    await page.getByLabel("New note").fill(note);
    await page.getByRole("button", { name: "Add note" }).click();
    await expect(page.getByText("Note added.")).toBeVisible();
  });

  await test.step("everything is still there after a reload and from the list", async () => {
    await page.reload(); // Drops the page's own state: what shows now came from the database.
    await expect(notes).toContainText(note);
    await page.getByRole("link", { name: "Back to people" }).click();
    await page.getByRole("list", { name: "People" }).getByRole("link", { name }).click();
    await expect(page.getByRole("heading", { name })).toBeVisible();
    await expect(page.getByText("March 12, 1990")).toBeVisible();
    await expect(page.getByRole("list", { name: "Interests" })).toContainText("hiking");
    await expect(notes).toContainText(note);
  });

  await test.step("export the person as a file", async () => {
    const downloading = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export person" }).click();
    const download = await downloading;
    expect(download.suggestedFilename()).toMatch(/^relationship-archive-export-\d{4}-\d{2}-\d{2}\.json$/);
    const file = JSON.parse(await readFile(await download.path(), "utf8")) as unknown;
    expect(file).toMatchObject({
      format: "relationship-archive-export",
      format_version: 1,
      scope: "person",
      people: [{ display_name: name, birthday: "1990-03-12", interests: ["hiking"], preferences: [], notes: [{ content: note }] }],
    });
    await expect(page.getByText("The file is ready.")).toBeVisible();
  });

  await test.step("download the whole archive after entering the password again", async () => {
    // Only ever compared as true or false, so that a failure cannot print the session.
    const storedSession = () => page.evaluate<string>("JSON.stringify({ ...localStorage })");
    await page.getByRole("link", { name: "Your data" }).click();
    const before = await storedSession();
    expect(before.includes("access_token")).toBe(true);
    await page.getByLabel("Password").fill("not the password");
    await page.getByRole("button", { name: "Download my archive" }).click();
    await expect(page.getByRole("alert")).toContainText("We could not confirm your password.");

    const downloading = page.waitForEvent("download");
    await page.getByLabel("Password").fill(required("E2E_PASSWORD"));
    await page.keyboard.press("Enter");
    const download = await downloading;
    expect(download.suggestedFilename()).toMatch(/^relationship-archive-full-export-\d{4}-\d{2}-\d{2}\.json$/);
    const file = JSON.parse(await readFile(await download.path(), "utf8")) as unknown;
    expect(file).toMatchObject({
      format: "relationship-archive-export",
      format_version: 1,
      scope: "archive",
      people: [{ display_name: name, interests: ["hiking"], notes: [{ content: note }] }],
    });
    await expect(page.getByText("The file is ready.")).toBeVisible();
    await expect(page.getByLabel("Password")).toHaveValue("");

    // The second sign-in was ended, and the first one is still the one in use.
    await expect
      .poll(async () => (await request.get(`${required("E2E_AUTH_URL")}/e2e/stats`)).json())
      .toMatchObject({ signIns: 2, signedOut: ["sign-in 2"] });
    expect((await storedSession()) === before).toBe(true);
    await page.getByRole("link", { name: "People" }).click();
    await page.getByRole("list", { name: "People" }).getByRole("link", { name }).click();
    await expect(page.getByRole("heading", { name })).toBeVisible();
  });

  await test.step("delete the person and their note", async () => {
    await page.getByRole("button", { name: "Delete person" }).click();
    await page.getByRole("button", { name: "Delete permanently" }).click();
    await expect(page.getByText("Person deleted, along with 1 note.")).toBeVisible();
    await page.reload();
    await expect(page.getByText("You have not added anyone yet.")).toBeVisible();
  });

  await test.step("the backend checked the token with the stub's public key", async () => {
    const stats = (await (await request.get(`${required("E2E_AUTH_URL")}/e2e/stats`)).json()) as { jwksRequests: number };
    expect(stats.jwksRequests).toBeGreaterThan(0);
  });
});
