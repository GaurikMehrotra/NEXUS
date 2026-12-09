import { ORG_ID, expect, mockApi, overflowsHorizontally, readyReport, signIn, test } from "./fixtures";

const O = `/api/v1/orgs/${ORG_ID}`;
const page_ = (items: unknown[]) => ({ body: { items, next_cursor: null } });
const version = {
  id: "v-1",
  version_no: 1,
  original_filename: "a-rather-long-file-name-for-the-handbook-of-leave-policies.pdf",
  size_bytes: 2048,
  sha256: "a".repeat(64),
  detected_format: "pdf",
  detected_mime: "application/pdf",
  processing_status: "queued",
  is_current: false,
  page_count: null,
  error_code: null,
  uploaded_by: "u-1",
  created_at: "2026-01-02T00:00:00Z",
  completed_at: null,
};
const doc = (over: Record<string, unknown> = {}) => ({
  id: "d-1",
  title: "Leave policy with a deliberately long title that must truncate instead of overflowing the page",
  classification: "internal",
  lifecycle_status: "active",
  collection_id: "c-1",
  collection_name: "HR",
  owner_user_id: "u-1",
  owner_name: "Alice Owner",
  tags: ["hr", "policy"],
  inherit_collection_acl: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
  current_version: null,
  latest_version: version,
  access: { readable: true, manageable: true, contributable: true },
  ...over,
});
const collection = {
  id: "c-1",
  name: "HR",
  description: "People documents",
  default_classification: "internal",
  archived: false,
  document_count: 2,
  can_manage: true,
  can_contribute: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

test.describe("documents", () => {
  test("list, detail and collections render and fit on every screen size", async ({ page }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api);
    api.on(`GET ${O}/collections`, page_([collection]));
    api.on(
      `GET ${O}/documents`,
      page_([
        doc(),
        doc({
          id: "d-2",
          title: "Salary bands",
          classification: "restricted",
          access: { readable: false, manageable: true, contributable: false },
        }),
      ]),
    );
    api.on(`GET ${O}/documents/d-1`, {
      body: doc(),
      headers: { etag: '"e1"' },
    });
    api.on(`GET ${O}/documents/d-1/versions`, { body: [version] });
    api.on(`GET ${O}/documents/d-1/acl`, { body: [] });
    api.on(`GET ${O}/collections/c-1/acl`, { body: [] });

    await page.goto("/documents");
    await expect(page.getByTestId("documents-table")).toBeVisible();
    await expect(page.getByTestId("managed-not-readable")).toHaveCount(1);
    expect(await overflowsHorizontally(page), "documents overflows").toBe(false);
    await page.screenshot({
      path: test.info().outputPath("documents.png"),
      fullPage: true,
    });

    await page.goto("/documents/d-1");
    await expect(page.getByTestId("document-detail")).toBeVisible();
    await expect(page.getByTestId("acl-editor")).toBeVisible();
    expect(await overflowsHorizontally(page), "detail overflows").toBe(false);
    await page.screenshot({
      path: test.info().outputPath("document-detail.png"),
      fullPage: true,
    });

    await page.goto("/collections");
    await expect(page.getByTestId("collection-c-1")).toBeVisible();
    expect(await overflowsHorizontally(page), "collections overflows").toBe(false);
  });

  test("uploading shows progress and the duplicate warning can be overridden", async ({ page }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api);
    api.on(`GET ${O}/collections`, page_([collection]));
    api.on(`GET ${O}/documents`, page_([]));
    let attempts = 0;
    api.on(`POST ${O}/documents`, () => {
      attempts += 1;
      return attempts === 1
        ? {
            status: 409,
            body: {
              type: "nexus:errors/duplicate-document",
              title: "Duplicate",
              status: 409,
              detail: "This file already exists.",
              duplicates: [{ document_id: "d-9", title: "Existing" }],
            },
          }
        : { status: 201, body: doc({ id: "d-3", title: "handbook" }) };
    });
    await page.goto("/documents");
    await expect(page.getByRole("button", { name: "Choose files" })).toBeEnabled();
    await page.getByTestId("file-input").setInputFiles({
      name: "handbook.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Handbook\n"),
    });
    await expect(page.getByTestId("upload-handbook.md")).toContainText("already exists");
    await page.getByRole("button", { name: "Upload anyway" }).click();
    await expect(page.getByTestId("upload-handbook.md")).toContainText(/done|uploaded/i);
    expect(attempts).toBe(2);
  });
});
