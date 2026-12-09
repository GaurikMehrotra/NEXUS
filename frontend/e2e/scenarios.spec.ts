import { expect, orgs, readyReport, signIn, test, mockApi, ORG_ID } from "./fixtures";

/**
 * Demo scenarios that need a generation model, run against a mocked API (the real stack has
 * no model without credentials). Numbering follows docs/demo-scenarios.md.
 */
const O = `/api/v1/orgs/${ORG_ID}`;
const conv = { id: "c-1", title: "Leave", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" };
const base = {
  role: "assistant",
  status: "complete",
  redacted: false,
  provider: "fake",
  model: "fake-1",
  input_tokens: 100,
  output_tokens: 20,
  cost_usd: 0,
  latency_ms: 40,
  feedback: null,
  created_at: "2026-01-01T00:00:01Z",
  abstention_reason: null,
};
const cited = {
  ...base,
  id: "m-2",
  content: "Leave accrues monthly.",
  answer_mode: "generated",
  answer: {
    statements: [{ text: "Leave accrues monthly.", kind: "fact", markers: ["P1"] }],
    conflicts: [{ summary: "Policy A and policy B disagree on carry-over.", label: "detected", markers: ["P1", "P2"] }],
    passages: [],
  },
  citations: [
    { id: "k-1", marker: "P1", chunk_id: "x", document_id: "d1", version_id: "v1", support: "direct", has_quote: true },
  ],
};

async function setup(page: import("@playwright/test").Page, messages: unknown[]) {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api, [orgs.acme]);
  api.on(`GET ${O}/conversations`, { body: { items: [conv], next_cursor: null } });
  api.on(`GET ${O}/conversations/c-1`, () => ({ body: { ...conv, messages } }));
  return api;
}

test("scenarios 1 and 4: a cited answer opens its source and shows a detected conflict", async ({ page }) => {
  const api = await setup(page, [cited]);
  api.on(`GET ${O}/conversations/c-1/messages/m-2/citations/k-1/source`, {
    body: {
      citation_id: "k-1",
      document_id: "d1",
      document_title: "Leave policy",
      version_id: "v1",
      version_no: 2,
      section_path: ["Leave"],
      page_start: 3,
      page_end: 3,
      text: "Employees accrue leave every month.",
      quote_start: 0,
      quote_end: 9,
    },
  });
  await page.goto("/ask");
  await page.getByRole("button", { name: "Leave", exact: true }).click();
  await expect(page.getByText("Leave accrues monthly.")).toBeVisible();
  await expect(page.getByTestId("conflicts")).toContainText("Conflict detected");
  await page.getByRole("button", { name: "Open source P1" }).click();
  await expect(page.getByText("Version 2 · page 3")).toBeVisible();
  await expect(page.getByTestId("source-text").locator("mark")).toHaveText("Employees");
});

test("scenario 2: no evidence gives the fixed abstention, with nothing cited", async ({ page }) => {
  await setup(page, [
    {
      ...base,
      id: "m-3",
      content: "I couldn't find anything in the documents you can access that answers this.",
      answer_mode: "abstained",
      abstention_reason: "no_evidence",
      answer: { statements: [] },
      citations: [],
    },
  ]);
  await page.goto("/ask");
  await page.getByRole("button", { name: "Leave", exact: true }).click();
  await expect(page.getByTestId("abstained")).toContainText("couldn't find anything");
  await expect(page.getByRole("button", { name: /Open source/ })).toHaveCount(0);
});

test("scenario 6: after revocation the answer is hidden and its source is gone", async ({ page }) => {
  const api = await setup(page, [
    {
      ...cited,
      redacted: true,
      answer: null,
      citations: [],
      content: "This answer cited sources you can no longer access, so it is hidden.",
    },
  ]);
  await page.goto("/ask");
  await page.getByRole("button", { name: "Leave", exact: true }).click();
  await expect(page.getByText(/no longer access/)).toBeVisible();
  await expect(page.getByText("Leave accrues monthly.")).toHaveCount(0);
  expect(api.calls.some((c) => c.includes("/source"))).toBe(false);
});

test("scenario 5: a follow-up question is sent as a new turn", async ({ page }) => {
  const api = await setup(page, [cited]);
  api.on(`POST ${O}/conversations/c-1/messages`, { status: 200, body: { ...cited, id: "m-9" } });
  await page.goto("/ask");
  await page.getByRole("button", { name: "Leave", exact: true }).click();
  await page.getByLabel("Your question").fill("and for contractors?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect.poll(() => api.calls.filter((c) => c === `POST ${O}/conversations/c-1/messages`).length).toBe(1);
});
