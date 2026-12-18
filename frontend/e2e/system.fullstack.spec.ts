import { expect, test } from "./fixtures";

/**
 * Runs only with E2E_FULL_STACK=1 against a real API, Postgres (with pgvector) and object store
 * (docker compose --profile app). Nothing is mocked here.
 */
test("reports every real dependency as operational", async ({ page }) => {
  // Signing in (development auth) and creating an organization is the entry to the app.
  const id = Math.random().toString(36).slice(2, 10);
  const email = `status-${id}@example.com`;
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("no-organization")).toBeVisible({ timeout: 20_000 });
  await page.getByLabel("Organization name").fill(`Status ${id}`);
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page.getByTestId("org-switcher")).toBeVisible();
  await page.goto("/");
  const overall = page.getByTestId("overall-status");
  await expect(overall).toHaveAttribute("data-tone", "success", { timeout: 20_000 });
  for (const key of ["database", "vector_store", "object_storage"]) {
    await expect(page.getByTestId(`dependency-${key}`)).toHaveAttribute("data-status", "up");
  }
  await expect(page.getByTestId("build-version")).not.toBeEmpty();
});
