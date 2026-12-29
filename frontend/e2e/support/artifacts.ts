import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { dirname, extname, join, relative } from "node:path";

/** Text formats that can be searched for credentials. */
const SCANNED = new Set([".log", ".md", ".txt", ".json"]);
/** Not searchable. Allowed because the application never renders a token and masks the password. */
const IMAGES = new Set([".png"]);

const TOKEN_SHAPES = [
  /eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/, // any JWT
  /\bBearer\s+[A-Za-z0-9_-]{8,}/i,
];

export function containsCredential(text: string, secrets: readonly string[]): boolean {
  return TOKEN_SHAPES.some((shape) => shape.test(text)) || secrets.some((secret) => secret !== "" && text.includes(secret));
}

/**
 * Copies what a run left in `from` to `to`, the only folder CI uploads. If any text file holds a
 * credential, nothing is copied and this throws, naming the file but never the value. Other file
 * types, notably Playwright traces (which record request headers), are never copied.
 */
export function publishArtifacts(from: string, to: string, secrets: readonly string[]): void {
  rmSync(to, { recursive: true, force: true });
  if (!existsSync(from)) return;
  const files = readdirSync(from, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => join(entry.parentPath, entry.name));
  const scanned = files.filter((file) => SCANNED.has(extname(file)));

  const unsafe = scanned.filter((file) => containsCredential(readFileSync(file, "utf8"), secrets));
  if (unsafe.length > 0) {
    const names = unsafe.map((file) => relative(from, file)).join(", ");
    throw new Error(`A credential was found in: ${names}. No artifacts were published.`);
  }
  for (const file of [...scanned, ...files.filter((name) => IMAGES.has(extname(name)))]) {
    const target = join(to, relative(from, file));
    mkdirSync(dirname(target), { recursive: true });
    cpSync(file, target);
  }
}
