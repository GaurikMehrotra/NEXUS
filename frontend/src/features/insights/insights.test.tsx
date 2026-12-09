import { screen } from "@testing-library/react";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, routeApi } from "@/test/fetch-mock";
import { profile } from "@/test/org-fixtures";

import { BookmarksPage } from "./bookmarks";
import { InsightsPage } from "./insights";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/insights",
}));

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const base = {
  "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "owner" }),
  "GET /api/v1/me": () => jsonResponse(profile),
};

describe("InsightsPage", () => {
  it("shows gaps, feedback totals, detected conflicts and what is hidden", async () => {
    routeApi({
      ...base,
      [`GET ${O}/insights/knowledge-gaps`]: () =>
        jsonResponse({
          window_days: 30,
          min_users: 2,
          note: "Only questions asked by at least 2 different people are listed.",
          gaps: [{ question: "relocation budget", times: 3, users: 2, last_seen: "2026-01-01T00:00:00Z" }],
        }),
      [`GET ${O}/insights/feedback`]: () =>
        jsonResponse({
          window_days: 30,
          helpful: 4,
          not_helpful: 1,
          rows: [{ rating: "down", category: "outdated", answer_mode: "generated", count: 1 }],
        }),
      [`GET ${O}/insights/conflicts`]: () =>
        jsonResponse({
          hidden: 2,
          conflicts: [
            {
              message_id: "m",
              summary: "Policies disagree.",
              label: "detected",
              documents: ["A", "B"],
              detected_at: "2026-01-01T00:00:00Z",
            },
          ],
        }),
      [`GET ${O}/insights/freshness`]: () =>
        jsonResponse([
          {
            document_id: "d1",
            title: "Old policy",
            reason: "not updated for 180+ days",
            processing_status: "completed",
            version_no: 1,
            version_created_at: "2025-01-01T00:00:00Z",
          },
        ]),
    });
    renderApp(<InsightsPage />);
    expect(await screen.findByText(/relocation budget/)).toBeInTheDocument();
    expect(screen.getByTestId("feedback-totals")).toHaveTextContent("4 helpful · 1 not helpful");
    expect(screen.getByText("Conflict detected")).toBeInTheDocument();
    expect(screen.getByText(/2 more cite documents you cannot read/)).toBeInTheDocument();
    expect(screen.getByText(/Old policy — not updated/)).toBeInTheDocument();
  });
});

describe("BookmarksPage", () => {
  it("lists bookmarks and shows an empty state", async () => {
    routeApi({
      ...base,
      [`GET ${O}/bookmarks`]: () =>
        jsonResponse([
          { id: "b1", document_id: "d1", title: "Leave policy", note: null, created_at: "2026-01-01T00:00:00Z" },
        ]),
    });
    renderApp(<BookmarksPage />);
    expect(await screen.findByRole("link", { name: "Leave policy" })).toHaveAttribute("href", "/documents/d1");
  });
});
