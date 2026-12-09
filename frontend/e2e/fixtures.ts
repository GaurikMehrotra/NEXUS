import { expect, test as base, type ConsoleMessage, type Page } from "@playwright/test";

export const readyReport = {
  status: "ready",
  checks: {
    database: { status: "up", latency_ms: 4.2, error: null },
    vector_store: { status: "up", latency_ms: 3.1, error: null },
    object_storage: { status: "up", latency_ms: 6.8, error: null },
  },
};

export const degradedReport = {
  status: "not_ready",
  checks: {
    ...readyReport.checks,
    vector_store: { status: "down", latency_ms: 2.0, error: "unavailable" },
  },
};

export const meta = {
  name: "nexus",
  version: "0.1.0",
  git_sha: "0123456789abcdef",
  environment: "development",
  features: {
    authentication: false,
    documents: false,
    retrieval: false,
    reranking: false,
    generation: false,
  },
};

const CORS = { "access-control-allow-origin": "*", "access-control-expose-headers": "X-Request-ID" };

export async function mockApi(page: Page, ready: { status: number; body: unknown } | "offline") {
  await page.route("**/api/v1/health/ready", (route) =>
    ready === "offline"
      ? route.abort("connectionrefused")
      : route.fulfill({
          status: ready.status,
          contentType: "application/json",
          headers: { ...CORS, "x-request-id": "e2e-request-0001" },
          body: JSON.stringify(ready.body),
        }),
  );
  await page.route("**/api/v1/meta", (route) =>
    ready === "offline"
      ? route.abort("connectionrefused")
      : route.fulfill({ status: 200, contentType: "application/json", headers: CORS, body: JSON.stringify(meta) }),
  );
}

/**
 * Fails the test on any console error or uncaught exception, except the browser's own
 * network log lines for responses the test deliberately made fail (503, refused).
 */
export const test = base.extend<{ consoleErrors: string[] }>({
  consoleErrors: [
    async ({ page }, use) => {
      const errors: string[] = [];
      const expectedNetwork = /Failed to load resource|net::ERR_CONNECTION_REFUSED|net::ERR_FAILED/;
      page.on("console", (msg: ConsoleMessage) => {
        if (msg.type() === "error" && !expectedNetwork.test(msg.text())) errors.push(msg.text());
      });
      page.on("pageerror", (error) => errors.push(error.message));
      await use(errors);
      expect(errors, "console errors").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
