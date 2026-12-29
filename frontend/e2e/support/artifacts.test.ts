// @vitest-environment node
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { publishArtifacts } from "./artifacts";

// Built at run time, so no token-shaped text is committed.
const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
const JWT = `${encode({ alg: "ES256", kid: "synthetic" })}.${encode({ sub: "synthetic-user" })}.c2lnbmF0dXJl`;
const PASSWORD = "synthetic-run-password";

let root: string;
let from: string;
let to: string;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "ra-artifacts-"));
  from = join(root, "from");
  to = join(root, "to");
  mkdirSync(join(from, "nested"), { recursive: true });
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

describe("publishArtifacts", () => {
  it("copies clean logs and screenshots, but never a trace", () => {
    writeFileSync(join(from, "backend.log"), '{"event": "request_completed"}');
    writeFileSync(join(from, "nested", "failed.png"), "image");
    writeFileSync(join(from, "nested", "trace.zip"), "trace");
    publishArtifacts(from, to, [PASSWORD]);
    expect(existsSync(join(to, "backend.log"))).toBe(true);
    expect(existsSync(join(to, "nested", "failed.png"))).toBe(true);
    expect(existsSync(join(to, "nested", "trace.zip"))).toBe(false);
  });

  it.each([
    ["a JWT", `token=${JWT}`],
    ["an authorization header", "authorization: bearer synthetic-opaque-value"],
    ["a credential of this run", `typed ${PASSWORD} here`],
  ])("publishes nothing when a file holds %s, and does not repeat it", (_name, content) => {
    writeFileSync(join(from, "backend.log"), "clean");
    writeFileSync(join(from, "nested", "error-context.md"), content);
    let message = "";
    try {
      publishArtifacts(from, to, [PASSWORD]);
    } catch (error) {
      message = String(error);
    }
    expect(message).toContain("error-context.md");
    expect(message).not.toContain(content);
    expect(existsSync(to)).toBe(false);
  });

  it("removes what an earlier run published", () => {
    mkdirSync(to);
    writeFileSync(join(to, "old.log"), "old");
    publishArtifacts(join(root, "missing"), to, []);
    expect(existsSync(to)).toBe(false);
  });
});
