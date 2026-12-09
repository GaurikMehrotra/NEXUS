import { degradedReport, expect, mockApi, readyReport, signIn, test } from "./fixtures";

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`${colorScheme} theme`, () => {
    test.use({ colorScheme });

    test("shows live readiness when all dependencies are up", async ({ page }) => {
      const api = await mockApi(page, { status: 200, body: readyReport });
      await signIn(page, api);
      await page.goto("/");

      await expect(page.locator("html")).toHaveClass(new RegExp(colorScheme));
      await expect(page.getByRole("heading", { name: "System status" })).toBeVisible();
      const overall = page.getByTestId("overall-status");
      await expect(overall).toHaveAttribute("data-tone", "success");
      await expect(overall).toContainText("All systems operational");
      await expect(overall).toContainText("req e2e-request-");
      await expect(page.getByTestId("dependency-database")).toHaveAttribute("data-status", "up");
      await expect(page.getByTestId("build-version")).toHaveText("0.1.0");
      await page.screenshot({ path: test.info().outputPath("ready.png"), fullPage: true });
    });

    test("shows a degraded state when a dependency is down", async ({ page }) => {
      const api = await mockApi(page, { status: 503, body: degradedReport });
      await signIn(page, api);
      await page.goto("/");

      await expect(page.getByTestId("overall-status")).toHaveAttribute("data-tone", "warning");
      const vector = page.getByTestId("dependency-vector_store");
      await expect(vector).toHaveAttribute("data-status", "down");
      await expect(vector).toContainText("Could not be reached.");
    });

    test("says so plainly when the API is unreachable", async ({ page }) => {
      const api = await mockApi(page, "offline");
      await signIn(page, api);
      await page.goto("/");

      const overall = page.getByTestId("overall-status");
      await expect(overall).toContainText("API unreachable");
      await expect(page.getByTestId("dependency-database")).toHaveCount(0);
    });
  });
}

test("navigation never links to unbuilt features", async ({ page, isMobile }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  await page.goto("/");

  if (isMobile) {
    await expect(page.getByTestId("sidebar")).toBeHidden();
    await page.getByTestId("mobile-nav-trigger").click();
  }
  const nav = isMobile ? page.getByTestId("mobile-nav") : page.getByTestId("sidebar");
  await expect(nav).toBeVisible();
  const ask = nav.getByTestId("nav-unavailable-Ask");
  await expect(ask).toHaveAttribute("aria-disabled", "true");
  await expect(nav.locator("a[href='/ask']")).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "System status" })).toHaveAttribute("aria-current", "page");
  // Phase 2 screens are real links; admin-only ones appear for owners and admins.
  for (const name of ["Members", "Invitations", "Groups", "Departments", "Audit log"]) {
    await expect(nav.getByRole("link", { name })).toBeVisible();
  }
});

test("theme can be switched and persists across reloads", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");

  await page.getByTestId("theme-toggle").click();
  await page.getByRole("menuitemradio", { name: "Dark" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/dark/);
});

test("unknown routes render the not-found page", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  const response = await page.goto("/does-not-exist");
  expect(response?.status()).toBe(404);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});

test("sends baseline security headers", async ({ request }) => {
  const response = await request.get("/");
  const headers = response.headers();
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(headers["x-frame-options"]).toBe("DENY");
  expect(headers["referrer-policy"]).toBeDefined();
  expect(headers["x-powered-by"]).toBeUndefined();
});
