import AxeBuilder from "@axe-core/playwright";

import { expect, orgs, readyReport, signIn, test, mockApi, ORG_ID } from "./fixtures";

/**
 * Accessibility and responsiveness checks on the key pages (mocked API): zero serious or
 * critical axe violations, and no horizontal scrolling at the four supported widths.
 */
const O = `/api/v1/orgs/${ORG_ID}`;
const PAGES = [
  "/",
  "/ask",
  "/search",
  "/documents",
  "/collections",
  "/bookmarks",
  "/members",
  "/audit",
  "/dashboard",
  "/insights",
  "/evaluation",
];
const WIDTHS = [360, 768, 1280, 1920];

async function prepare(page: import("@playwright/test").Page) {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api, [orgs.acme]);
  const empty = { body: { items: [], next_cursor: null } };
  for (const p of [
    "conversations",
    "documents",
    "collections",
    "audit-events",
    "invitations",
    "groups",
    "evaluations/runs",
  ]) {
    api.on(`GET ${O}/${p}`, p === "evaluations/runs" ? { body: [] } : empty);
  }
  api.on(`GET ${O}/bookmarks`, { body: [] });
  api.on(`GET ${O}/insights/knowledge-gaps`, { body: { window_days: 30, min_users: 2, note: "n", gaps: [] } });
  api.on(`GET ${O}/insights/feedback`, { body: { window_days: 30, helpful: 0, not_helpful: 0, rows: [] } });
  api.on(`GET ${O}/insights/conflicts`, { body: { conflicts: [], hidden: 0 } });
  api.on(`GET ${O}/insights/freshness`, { body: [] });
  api.on(`GET ${O}/dashboard`, {
    body: {
      window_days: 7,
      since: "2026-01-01T00:00:00Z",
      metrics: [{ key: "questions", label: "Questions asked", unit: "count", value: 3, query: "SELECT 1" }],
      documents_by_status: { counts: { completed: 2 }, query: "SELECT 1" },
    },
  });
  return api;
}

for (const path of PAGES) {
  test(`no serious accessibility violations on ${path}`, async ({ page }) => {
    await prepare(page);
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.nodes[0]?.target}`)).toEqual([]);
  });
}

test("key pages do not scroll horizontally at 360, 768, 1280 and 1920 px", async ({ page }) => {
  await prepare(page);
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    for (const path of ["/", "/ask", "/documents", "/dashboard"]) {
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, `${path} at ${width}px`).toBeLessThanOrEqual(1);
    }
  }
});
