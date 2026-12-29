import { defineConfig } from "@playwright/test";

/**
 * The end-to-end test (issue #17). `e2e/support/stack.ts` starts the real frontend, backend and
 * database with a local stand-in for Supabase Auth. See docs/end-to-end-tests.md.
 */
export default defineConfig({
  testDir: "./e2e",
  // Not `.test.ts` or `.spec.ts`, which Vitest would also try to run.
  testMatch: "**/*.e2e.ts",
  globalSetup: "./e2e/support/stack.ts",
  outputDir: "./test-results",
  forbidOnly: Boolean(process.env.CI),
  // No retries: a flaky journey should be seen, not hidden.
  retries: 0,
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: {
    browserName: "chromium",
    baseURL: process.env.E2E_BASE_URL,
    locale: "en-US",
    timezoneId: "UTC",
    screenshot: "only-on-failure",
    // Traces record request headers, so they would contain the access token.
    trace: "off",
    video: "off",
  },
});
