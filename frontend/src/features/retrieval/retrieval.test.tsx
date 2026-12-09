import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, problem, routeApi } from "@/test/fetch-mock";
import { profile } from "@/test/org-fixtures";

import { EvaluationPage } from "./evaluation";
import { SearchPage } from "./search";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/search",
}));

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const base = (role: "owner" | "member" = "owner") => ({
  "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role }),
  "GET /api/v1/me": () => jsonResponse(profile),
});

const passage = {
  rank: 1,
  score: 1.2345,
  chunk_id: "c-1",
  document_id: "d-1",
  version_id: "v-1",
  document_title: "Leave policy",
  kind: "passage",
  section_path: ["Leave", "Annual leave"],
  page_start: null,
  page_end: null,
  char_start: 0,
  char_end: 10,
  text: "Employees accrue 25 days.",
  sources: {},
};

describe("SearchPage", () => {
  it("searches with the chosen strategy and shows passages with provenance", async () => {
    const seen = routeApi({
      ...base("member"),
      [`POST ${O}/search`]: () =>
        jsonResponse({ trace_id: "t-1", strategy: "bm25", passages: [passage], stats: { latency_ms: 7 } }),
    });
    renderApp(<SearchPage />);
    await userEvent.type(await screen.findByLabelText("Search query"), "annual leave");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Employees accrue 25 days.")).toBeInTheDocument();
    expect(screen.getByText("Leave › Annual leave")).toBeInTheDocument();
    const post = seen.find((r) => r.method === "POST" && r.path.endsWith("/search"));
    expect(post?.body).toMatchObject({ query: "annual leave", strategy: "bm25" });
  });

  it("explains when a strategy is unavailable", async () => {
    routeApi({
      ...base("member"),
      [`POST ${O}/search`]: () =>
        problem(409, "strategy-unavailable", "The embedding model is not configured, so this strategy is unavailable."),
    });
    renderApp(<SearchPage />);
    await userEvent.type(await screen.findByLabelText("Search query"), "x");
    await userEvent.selectOptions(screen.getByLabelText("Strategy"), "hybrid");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText(/strategy is unavailable/)).toBeInTheDocument();
  });
});

describe("EvaluationPage", () => {
  const run = {
    id: "r-1",
    dataset: "acme-golden-v1",
    k: 5,
    params: {},
    created_at: "2026-01-01T00:00:00Z",
    results: {
      strategies: {
        bm25: {
          status: "ok",
          "recall@5": 0.9,
          "precision@5": 0.47,
          mrr: 0.9,
          "ndcg@5": 0.9,
          restricted_leaks: 0,
          latency_ms_p50: 6,
        },
        dense: { status: "unavailable", reason: "no embedding model" },
      },
    },
  };

  it("shows a comparison table, marking unavailable strategies honestly", async () => {
    routeApi({ ...base(), [`GET ${O}/evaluations/runs`]: () => jsonResponse([run]) });
    renderApp(<EvaluationPage />);
    const table = await screen.findByTestId("evaluation-table");
    expect(table).toHaveTextContent("0.900");
    expect(table).toHaveTextContent("Unavailable: no embedding model");
  });

  it("runs an evaluation", async () => {
    const seen = routeApi({
      ...base(),
      [`GET ${O}/evaluations/runs`]: () => jsonResponse([]),
      [`POST ${O}/evaluations/runs`]: () => jsonResponse(run, 201),
    });
    renderApp(<EvaluationPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Run evaluation" }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST")).toBe(true));
  });

  it("is for administrators only", async () => {
    routeApi({ ...base("member"), [`GET ${O}/evaluations/runs`]: () => jsonResponse([]) });
    renderApp(<EvaluationPage />);
    expect(await screen.findByTestId("admin-required")).toBeInTheDocument();
  });
});
