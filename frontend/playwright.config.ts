import { defineConfig, devices } from "@playwright/test";

const PORT = Number(process.env.E2E_PORT ?? 3100);
const fullStack = process.env.E2E_FULL_STACK === "1";

/**
 * Smoke tests run against the production build (`pnpm build` first).
 * - Default: the API is mocked per test with `page.route`, so the UI states are deterministic.
 * - E2E_FULL_STACK=1: only `*.fullstack.spec.ts` runs, against a real API (docker compose).
 *   The API must allow the frontend origin in NEXUS_CORS_ORIGINS (E2E_PORT=3000 matches .env.example).
 */
export default defineConfig({
  testDir: "./e2e",
  testMatch: fullStack ? /.*\.fullstack\.spec\.ts/ : /.*(?<!\.fullstack)\.spec\.ts/,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: "off",
    contextOptions: { reducedMotion: "reduce" },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: `pnpm start --hostname localhost --port ${PORT}`,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
