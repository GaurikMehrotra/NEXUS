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
    authentication: true,
    documents: false,
    retrieval: false,
    dense_retrieval: false,
    reranking: false,
    generation: false,
  },
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-expose-headers": "X-Request-ID, ETag, Retry-After",
};

type Reply = { status?: number; body?: unknown; headers?: Record<string, string> } | "offline";
type Handler = Reply | ((request: { body: unknown; url: URL }) => Reply);

export interface MockedApi {
  /** Register a response for "METHOD /api/v1/path". Later registrations replace earlier ones. */
  on(route: string, handler: Handler): void;
  /** Every request the page made to the API, as "METHOD /path". */
  readonly calls: string[];
  /** Parsed JSON bodies of requests, by "METHOD /path". */
  readonly bodies: Map<string, unknown[]>;
}

/**
 * Mocks the whole API with one router, so CORS preflights (the app sends an
 * Authorization header once signed in) are answered for every path.
 */
export async function mockApi(
  page: Page,
  ready: { status: number; body: unknown } | "offline",
): Promise<MockedApi> {
  const handlers = new Map<string, Handler>();
  const calls: string[] = [];
  const bodies = new Map<string, unknown[]>();
  const api: MockedApi = {
    on: (route, handler) => void handlers.set(route, handler),
    calls,
    bodies,
  };
  api.on("GET /api/v1/health/ready", ready === "offline" ? "offline" : { status: ready.status, body: ready.body });
  api.on("GET /api/v1/meta", ready === "offline" ? "offline" : { body: meta });

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() === "OPTIONS") {
      return route.fulfill({
        status: 204,
        headers: {
          ...CORS,
          "access-control-allow-methods": "GET, POST, PUT, PATCH, DELETE",
          "access-control-allow-headers": "authorization, content-type, idempotency-key, if-match, x-request-id",
        },
      });
    }
    const key = `${request.method()} ${url.pathname}`;
    calls.push(key);
    const raw = request.postData();
    const isJson = (request.headers()["content-type"] ?? "").includes("json");
    const parsed = raw && isJson ? (JSON.parse(raw) as unknown) : undefined;
    bodies.set(key, [...(bodies.get(key) ?? []), parsed]);
    const handler = handlers.get(key);
    if (!handler) {
      return route.fulfill({ status: 501, headers: CORS, contentType: "application/json", body: JSON.stringify({ detail: `unmocked ${key}` }) });
    }
    const reply = typeof handler === "function" ? handler({ body: parsed, url }) : handler;
    if (reply === "offline") return route.abort("connectionrefused");
    const status = reply.status ?? 200;
    return route.fulfill({
      status,
      headers: { ...CORS, "x-request-id": "e2e-request-0001", ...reply.headers },
      contentType: status >= 400 ? "application/problem+json" : "application/json",
      body: reply.body === undefined ? undefined : JSON.stringify(reply.body),
    });
  });
  return api;
}

export const ORG_ID = "11111111-1111-4111-8111-111111111111";
export const orgs = {
  acme: { id: ORG_ID, membership_id: "m-1", name: "Acme", slug: "acme", role: "owner", status: "active" },
  globex: {
    id: "33333333-3333-4333-8333-333333333333",
    membership_id: "m-9",
    name: "Globex",
    slug: "globex",
    role: "member",
    status: "active",
  },
};
export const profile = { id: "u-1", email: "alice@example.com", display_name: "Alice Owner", avatar_url: null, email_verified: true };
export const members = [
  { membership_id: "m-1", user_id: "u-1", display_name: "Alice Owner", email: "alice@example.com", avatar_url: null, role: "owner", status: "active", department_id: null, joined_at: "2026-01-02T10:00:00Z", etag: '"a"' },
  { membership_id: "m-2", user_id: "u-2", display_name: "Bob With A Rather Long Display Name", email: "bob.with.a.very.long.email.address@example.com", avatar_url: null, role: "member", status: "active", department_id: null, joined_at: "2026-01-03T10:00:00Z", etag: '"b"' },
];

/** Signs the page in with a development session (the build defaults to dev auth). */
export async function signIn(page: Page, api: MockedApi, organizations: unknown[] = [orgs.acme]) {
  await page.addInitScript(() => {
    // Seed once per browser context, so signing out stays signed out across navigations.
    if (!window.location.protocol.startsWith("http")) return;
    if (!window.localStorage.getItem("e2e-seeded")) {
      window.localStorage.setItem("e2e-seeded", "1");
      window.sessionStorage.setItem(
        "nexus.dev-session",
        JSON.stringify({ accessToken: "e2e-token", email: "alice@example.com", expiresAt: null }),
      );
    }
  });
  api.on("GET /api/v1/me/organizations", { body: organizations });
  api.on("GET /api/v1/me", { body: profile });
  api.on(`GET /api/v1/orgs/${ORG_ID}/departments`, { body: { items: [], next_cursor: null } });
  api.on(`GET /api/v1/orgs/${ORG_ID}/members`, { body: { items: members, next_cursor: null } });
}

/** True when the page scrolls sideways (a responsive-layout bug). */
export async function overflowsHorizontally(page: Page) {
  return page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1);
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
