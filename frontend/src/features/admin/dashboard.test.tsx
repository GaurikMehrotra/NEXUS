import { screen } from "@testing-library/react";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, routeApi } from "@/test/fetch-mock";
import { profile } from "@/test/org-fixtures";

import { DashboardPage, formatMetric } from "./dashboard";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/dashboard",
}));

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";

describe("formatMetric", () => {
  it("formats units", () => {
    expect(formatMetric(2048, "bytes")).toBe("2.0 KB");
    expect(formatMetric(0.5, "usd")).toBe("$0.5000");
    expect(formatMetric(null, "ms")).toBe("—");
    expect(formatMetric(1234, "count")).toMatch(/1.?234/);
  });
});

describe("DashboardPage", () => {
  it("shows metrics with the query behind each", async () => {
    routeApi({
      "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "owner" }),
      "GET /api/v1/me": () => jsonResponse(profile),
      [`GET ${O}/dashboard`]: () =>
        jsonResponse({
          window_days: 7,
          since: "2026-01-01T00:00:00Z",
          metrics: [
            {
              key: "questions",
              label: "Questions asked",
              unit: "count",
              value: 12,
              query: "SELECT COUNT(*) FROM nexus.messages",
            },
          ],
          documents_by_status: { counts: { completed: 3 }, query: "SELECT 1" },
        }),
    });
    renderApp(<DashboardPage />);
    expect(await screen.findByTestId("metric-questions")).toHaveTextContent("12");
    expect(screen.getByText("SELECT COUNT(*) FROM nexus.messages")).toBeInTheDocument();
    expect(screen.getByTestId("documents-by-status")).toHaveTextContent("3 completed");
  });
});
