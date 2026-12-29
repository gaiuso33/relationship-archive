import { execFile, execFileSync, spawn, type ChildProcess } from "node:child_process";
import { closeSync, existsSync, mkdirSync, mkdtempSync, openSync, rmSync } from "node:fs";
import { createServer, type AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";

import { publishArtifacts } from "./artifacts.ts";
import { startAuthStub } from "./authStub.ts";

/**
 * Playwright global setup: starts everything one run needs, in order, and returns the function
 * that removes it all again, whether or not the test passed.
 *
 *   new empty database -> migrations -> auth stub -> real backend -> production build of the frontend
 */
const FRONTEND = resolve(import.meta.dirname, "../..");
const BACKEND = resolve(FRONTEND, "../backend");
const VITE = join(FRONTEND, "node_modules/vite/bin/vite.js");
export const RESULTS_DIR = join(FRONTEND, "test-results");
/** The only folder CI uploads. Filled after the credential check. */
export const ARTIFACTS_DIR = join(FRONTEND, "e2e-artifacts");
const START_TIMEOUT_MS = 30_000;

const run = promisify(execFile);

function findPython(): string {
  const venv = join(BACKEND, ".venv/bin/python");
  return process.env.E2E_PYTHON || (existsSync(venv) ? venv : "python");
}

async function freePort(): Promise<number> {
  const server = createServer();
  await new Promise<void>((done) => server.listen(0, "127.0.0.1", done));
  const { port } = server.address() as AddressInfo;
  await new Promise((done) => server.close(done));
  return port;
}

async function waitUntilReady(name: string, url: string, child: ChildProcess): Promise<void> {
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline && child.exitCode === null) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // Not listening yet.
    }
    await new Promise((done) => setTimeout(done, 100));
  }
  throw new Error(`The ${name} did not start. See e2e-artifacts/server-logs/${name}.log.`);
}

async function stop(child: ChildProcess): Promise<void> {
  if (child.exitCode !== null || child.signalCode !== null) return;
  const exited = new Promise((done) => child.once("exit", done));
  child.kill("SIGTERM");
  const force = setTimeout(() => child.kill("SIGKILL"), 10_000);
  await exited;
  clearTimeout(force);
}

export default async function startStack(): Promise<() => Promise<void>> {
  const python = findPython();
  const logs = join(RESULTS_DIR, "server-logs");
  mkdirSync(logs, { recursive: true });

  // Undone in reverse order.
  const cleanups: (() => unknown)[] = [];
  async function tearDown(): Promise<void> {
    const errors: unknown[] = [];
    for (const cleanup of cleanups.splice(0).reverse()) {
      try {
        await cleanup();
      } catch (error) {
        errors.push(error);
      }
    }
    if (errors.length === 0) process.off("exit", cleanUpOnExit);
    if (errors.length === 1) throw errors[0];
    if (errors.length > 1) throw new AggregateError(errors, errors.map(String).join("\n"));
  }

  // Playwright exits without calling the teardown when it is interrupted (Ctrl-C) during the setup.
  // An exit handler cannot wait for anything, so this is a blunt, synchronous version of the above.
  const children: ChildProcess[] = [];
  let temporary = "";
  let databaseName = "";
  function cleanUpOnExit(): void {
    for (const child of children) child.kill("SIGKILL");
    if (temporary) rmSync(temporary, { recursive: true, force: true });
    if (databaseName) execFileSync(python, ["-m", "tests.e2e_database", "drop", databaseName], { cwd: BACKEND });
  }
  process.once("exit", cleanUpOnExit);

  // Only what a program needs to run. The developer's own settings are not passed on, and the
  // backend's are all given explicitly below because it would otherwise read them from `.env`.
  const baseEnv = { PATH: process.env.PATH ?? "", HOME: process.env.HOME ?? "" };

  function start(name: string, command: string, args: string[], cwd: string, env: Record<string, string>): ChildProcess {
    const log = openSync(join(logs, `${name}.log`), "w");
    const child = spawn(command, args, { cwd, env: { ...baseEnv, ...env }, stdio: ["ignore", log, log] });
    closeSync(log);
    child.on("error", () => undefined); // Reported by `waitUntilReady`.
    children.push(child);
    cleanups.push(() => stop(child));
    return child;
  }

  try {
    const secrets: (() => string[])[] = [];
    // First in, so it runs last: by then every server has stopped writing its log.
    cleanups.push(() => publishArtifacts(RESULTS_DIR, ARTIFACTS_DIR, secrets.flatMap((get) => get())));

    temporary = mkdtempSync(join(tmpdir(), "ra-e2e-"));
    cleanups.push(() => rmSync(temporary, { recursive: true, force: true }));

    // This command alone sees the developer's environment: it reads TEST_DATABASE_URL.
    const created = await run(python, ["-m", "tests.e2e_database", "create"], { cwd: BACKEND });
    const databaseUrl = created.stdout.trim();
    const { pathname, password: databasePassword } = new URL(databaseUrl);
    databaseName = pathname.slice(1);
    cleanups.push(() => run(python, ["-m", "tests.e2e_database", "drop", databaseName], { cwd: BACKEND }));
    secrets.push(() => [databasePassword]);

    const [backendPort, frontendPort] = [await freePort(), await freePort()];
    const frontendUrl = `http://127.0.0.1:${frontendPort}`;
    const backendUrl = `http://127.0.0.1:${backendPort}`;

    const auth = await startAuthStub(frontendUrl);
    cleanups.push(() => auth.close());
    secrets.push(auth.secrets);
    if (process.env.GITHUB_ACTIONS) process.stdout.write(`::add-mask::${auth.password}\n`);

    const backendEnv = {
      APP_ENV: "test",
      LOG_LEVEL: "INFO",
      LOG_FORMAT: "json",
      DATABASE_URL: databaseUrl,
      TEST_DATABASE_URL: databaseUrl,
      SUPABASE_URL: auth.url,
      SUPABASE_JWT_AUDIENCE: "authenticated",
      SUPABASE_JWKS_TIMEOUT_SECONDS: "10",
      PYTHONUNBUFFERED: "1",
    };
    await run(python, ["-m", "alembic", "upgrade", "head"], { cwd: BACKEND, env: { ...baseEnv, ...backendEnv } });
    const uvicorn = ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(backendPort)];
    const backend = start("backend", python, uvicorn, BACKEND, backendEnv);

    // The same build a deployment would use. Real variables win over any `.env.local`.
    const frontendEnv = {
      VITE_SUPABASE_URL: auth.url,
      VITE_SUPABASE_PUBLISHABLE_KEY: auth.publishableKey,
      VITE_API_BASE_URL: "/",
      DEV_API_PROXY_TARGET: backendUrl,
    };
    const dist = join(temporary, "dist");
    await run(process.execPath, [VITE, "build", "--outDir", dist, "--emptyOutDir"], {
      cwd: FRONTEND,
      env: { ...baseEnv, ...frontendEnv },
    });
    const preview = [VITE, "preview", "--outDir", dist, "--host", "127.0.0.1", "--port", String(frontendPort), "--strictPort"];
    const frontend = start("frontend", process.execPath, preview, FRONTEND, frontendEnv);

    await waitUntilReady("backend", `${backendUrl}/api/v1/health`, backend);
    await waitUntilReady("frontend", frontendUrl, frontend);

    // Playwright passes the environment on to the process that runs the test.
    process.env.E2E_BASE_URL = frontendUrl;
    process.env.E2E_AUTH_URL = auth.url;
    process.env.E2E_EMAIL = auth.email;
    process.env.E2E_PASSWORD = auth.password;
  } catch (error) {
    // Playwright does not call the teardown when the setup itself fails.
    await tearDown().catch((cleanupError: unknown) => process.stderr.write(`Cleanup failed: ${String(cleanupError)}\n`));
    throw error;
  }
  return tearDown;
}
