import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchMock, jsonResponse, routeFetch } from "@/test/fetch-mock";
import { allDownReport, degradedReport, meta, readyReport } from "@/test/fixtures/api";
import { renderWithProviders } from "@/test/render";

import { SystemStatus } from "./system-status";

function mockApi(ready: () => Response) {
  routeFetch({ "/api/v1/health/ready": ready, "/api/v1/meta": () => jsonResponse(meta) });
}

async function overall() {
  return screen.findByTestId("overall-status");
}

describe("SystemStatus", () => {
  it("shows all systems operational when every dependency is up", async () => {
    mockApi(() => jsonResponse(readyReport, 200, { "x-request-id": "abcdef1234567890" }));
    renderWithProviders(<SystemStatus />);

    const status = await overall();
    expect(status).toHaveAttribute("data-tone", "success");
    expect(status).toHaveTextContent("All systems operational");
    expect(status).toHaveTextContent("req abcdef123456");
    for (const key of ["database", "vector_store", "object_storage"]) {
      expect(screen.getByTestId(`dependency-${key}`)).toHaveAttribute("data-status", "up");
    }
    expect(await screen.findByTestId("build-version")).toHaveTextContent("0.1.0");
  });

  it("shows a degraded state naming the failing dependency's error", async () => {
    mockApi(() => jsonResponse(degradedReport, 503));
    renderWithProviders(<SystemStatus />);

    const status = await overall();
    expect(status).toHaveAttribute("data-tone", "warning");
    expect(status).toHaveTextContent("Degraded");
    expect(status).toHaveTextContent("1 of 3 dependencies is unavailable");
    const vector = screen.getByTestId("dependency-vector_store");
    expect(vector).toHaveAttribute("data-status", "down");
    expect(within(vector).getByText("Could not be reached.")).toBeInTheDocument();
  });

  it("uses the danger tone when every dependency is down", async () => {
    mockApi(() => jsonResponse(allDownReport, 503));
    renderWithProviders(<SystemStatus />);

    const status = await overall();
    expect(status).toHaveAttribute("data-tone", "danger");
    expect(status).toHaveTextContent("All dependencies unavailable");
    expect(screen.getByText(/Run the database migrations/)).toBeInTheDocument();
  });

  it("reports an unreachable API without inventing dependency states", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    renderWithProviders(<SystemStatus />);

    const status = await overall();
    expect(status).toHaveAttribute("data-tone", "danger");
    expect(status).toHaveTextContent("API unreachable");
    expect(status).toHaveTextContent("http://api.test");
    expect(screen.queryByTestId("dependency-database")).not.toBeInTheDocument();
    expect(screen.getByText(/Dependency status is unknown/)).toBeInTheDocument();
  });

  it("reports an unexpected HTTP status with its request ID", async () => {
    mockApi(() => jsonResponse({ status: 500 }, 500, { "x-request-id": "req-500" }));
    renderWithProviders(<SystemStatus />);

    const status = await overall();
    expect(status).toHaveTextContent("Unexpected response from the API");
    expect(status).toHaveTextContent("HTTP 500");
    expect(status).toHaveTextContent("req-500");
  });

  it("marks reported capabilities available and says why the rest are not", async () => {
    mockApi(() => jsonResponse(readyReport));
    renderWithProviders(<SystemStatus />);

    const list = await screen.findByTestId("capabilities");
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(6);
    // The fixture reports only authentication.
    expect(items[0]).toHaveTextContent("Sign-in and organizations");
    expect(items[0]).toHaveTextContent("Available");
    expect(items[3]).toHaveTextContent("Semantic retrieval (embeddings)");
    expect(items[3]).toHaveTextContent("Not configured");
    expect(items[4]).toHaveTextContent("Evidence only");
    expect(items[5]).toHaveTextContent("Reranking");
    expect(items[5]).toHaveTextContent("Not enabled");
    for (const item of items.slice(1)) expect(item).not.toHaveTextContent("Available");
  });

  it("re-checks readiness on demand", async () => {
    let calls = 0;
    mockApi(() => {
      calls += 1;
      return jsonResponse(calls === 1 ? degradedReport : readyReport, calls === 1 ? 503 : 200);
    });
    renderWithProviders(<SystemStatus />);
    expect(await overall()).toHaveTextContent("Degraded");

    await userEvent.click(screen.getByTestId("refresh-status"));
    expect(await screen.findByText("All systems operational")).toBeInTheDocument();
    expect(calls).toBe(2);
  });
});
