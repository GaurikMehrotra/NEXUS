import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, problem, routeApi } from "@/test/fetch-mock";
import { profile } from "@/test/org-fixtures";

import { AskPage, EVIDENCE_ONLY_LABEL } from "./ask";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/ask",
}));

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const C = `${O}/conversations/c-1`;
const conv = { id: "c-1", title: "Leave", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" };

const base = (messages: unknown[]) => ({
  "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "member" }),
  "GET /api/v1/me": () => jsonResponse(profile),
  [`GET ${O}/conversations`]: () => jsonResponse({ items: [conv], next_cursor: null }),
  [`GET ${C}`]: () => jsonResponse({ ...conv, messages }),
});

const assistant = (over: Record<string, unknown>) => ({
  id: "m-2",
  role: "assistant",
  content: "",
  status: "complete",
  answer_mode: "generated",
  abstention_reason: null,
  answer: null,
  citations: [],
  redacted: false,
  provider: null,
  model: null,
  input_tokens: null,
  output_tokens: null,
  cost_usd: null,
  latency_ms: null,
  feedback: null,
  created_at: "2026-01-01T00:00:01Z",
  ...over,
});

describe("AskPage", () => {
  it("shows cited statements and opens the source with the quote highlighted", async () => {
    routeApi({
      ...base([
        assistant({
          answer: {
            statements: [{ text: "Leave accrues monthly.", kind: "fact", markers: ["P1"] }],
            conflicts: [],
            passages: [],
          },
          citations: [
            {
              id: "k-1",
              marker: "P1",
              chunk_id: "x",
              document_id: "d",
              version_id: "v",
              support: "direct",
              has_quote: true,
            },
          ],
        }),
      ]),
      [`GET ${C}/messages/m-2/citations/k-1/source`]: () =>
        jsonResponse({
          citation_id: "k-1",
          document_id: "d",
          document_title: "Leave policy",
          version_id: "v",
          version_no: 2,
          section_path: ["Leave"],
          page_start: 3,
          page_end: 3,
          text: "Employees accrue leave every month.",
          quote_start: 0,
          quote_end: 9,
        }),
    });
    renderApp(<AskPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Leave" }));
    expect(await screen.findByText("Leave accrues monthly.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open source P1" }));
    expect(await screen.findByText(/Version 2 · page 3/)).toBeInTheDocument();
    expect((await screen.findByTestId("source-text")).querySelector("mark")?.textContent).toBe("Employees");
  });

  it("labels evidence-only answers and abstentions, and never shows redacted content", async () => {
    routeApi(
      base([
        assistant({
          id: "m-2",
          answer_mode: "evidence_only",
          content: EVIDENCE_ONLY_LABEL,
          answer: { excerpts: [], passages: [] },
        }),
        assistant({ id: "m-3", answer_mode: "abstained", abstention_reason: "no_evidence", content: "Nothing found." }),
        assistant({
          id: "m-4",
          redacted: true,
          content: "This answer cited sources you can no longer access, so it is hidden.",
        }),
      ]),
    );
    renderApp(<AskPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Leave" }));
    expect(await screen.findByText(EVIDENCE_ONLY_LABEL)).toBeInTheDocument();
    expect(screen.getByText("Nothing found.")).toBeInTheDocument();
    expect(screen.getByText(/no longer access/)).toBeInTheDocument();
  });

  it("tells the user a source is gone when re-validation fails", async () => {
    routeApi({
      ...base([
        assistant({
          answer: { statements: [{ text: "S.", kind: "fact", markers: ["P1"] }] },
          citations: [
            {
              id: "k-1",
              marker: "P1",
              chunk_id: "x",
              document_id: "d",
              version_id: "v",
              support: "direct",
              has_quote: true,
            },
          ],
        }),
      ]),
      [`GET ${C}/messages/m-2/citations/k-1/source`]: () => problem(404, "not-found", "gone"),
    });
    renderApp(<AskPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Leave" }));
    await userEvent.click(await screen.findByRole("button", { name: "Open source P1" }));
    expect(await screen.findByText(/no longer available to you/)).toBeInTheDocument();
  });
});
