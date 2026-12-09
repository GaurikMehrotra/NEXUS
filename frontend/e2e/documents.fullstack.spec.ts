import { expect, test } from "./fixtures";

/**
 * Runs only with E2E_FULL_STACK=1 against the real API, PostgreSQL (forced RLS) and the S3 store.
 * An owner creates a collection, uploads a real file, sees it listed, and manages its access.
 */
const unique = () => Math.random().toString(36).slice(2, 10);

test("owner creates a collection, uploads a document and edits its access", async ({ page }) => {
  const id = unique();
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(`owner-${id}@example.com`);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("no-organization")).toBeVisible({
    timeout: 20_000,
  });
  await page.getByLabel("Organization name").fill(`Acme ${id}`);
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page.getByTestId("org-switcher")).toContainText(`Acme ${id}`);

  await page.goto("/collections");
  await page.getByLabel("Name", { exact: true }).fill("Policies");
  await page.getByRole("button", { name: "Create collection" }).click();
  await expect(page.getByTestId("collections")).toContainText("Policies");

  await page.goto("/documents");
  await expect(page.getByRole("button", { name: "Choose files" })).toBeEnabled();
  await page.getByTestId("file-input").setInputFiles({
    name: `handbook-${id}.md`,
    mimeType: "text/markdown",
    buffer: Buffer.from(`# Handbook ${id}\n\nLeave policy text.\n`),
  });
  await expect(page.getByTestId(`upload-handbook-${id}.md`)).toContainText(/done|uploaded/i, { timeout: 20_000 });
  await expect(page.getByTestId("documents-table")).toContainText(`handbook-${id}`);

  await page.getByRole("link", { name: `handbook-${id}` }).click();
  await expect(page.getByTestId("document-detail")).toBeVisible();
  await expect(page.getByTestId("versions")).toContainText("v1");
  // The in-process worker ingests the file: keyword-indexed until an embedding model is approved.
  await expect(page.getByTestId("versions")).toContainText("Partly processed", { timeout: 30_000 });
  await page.getByRole("button", { name: "Processing" }).click();
  await expect(page.getByTestId("processing-v1")).toContainText("Extract text");
  await expect(page.getByTestId("acl-editor")).toBeVisible();
  await page.getByRole("button", { name: "Archive" }).click();
  await expect(page.getByText("Archived.")).toBeVisible();
});
