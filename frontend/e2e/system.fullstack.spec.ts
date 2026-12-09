import { expect, test } from "./fixtures";

/**
 * Runs only with E2E_FULL_STACK=1 against a real API, Postgres, Qdrant and object store
 * (docker compose --profile app). Nothing is mocked here.
 */
test("reports every real dependency as operational", async ({ page }) => {
  await page.goto("/");
  const overall = page.getByTestId("overall-status");
  await expect(overall).toHaveAttribute("data-tone", "success", { timeout: 20_000 });
  for (const key of ["database", "vector_store", "object_storage"]) {
    await expect(page.getByTestId(`dependency-${key}`)).toHaveAttribute("data-status", "up");
  }
  await expect(page.getByTestId("build-version")).not.toBeEmpty();
});
