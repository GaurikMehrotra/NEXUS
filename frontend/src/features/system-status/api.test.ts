import { ApiResponseError, ApiUnreachableError } from "@/lib/api/client";
import { fetchMock, jsonResponse, routeFetch } from "@/test/fetch-mock";
import { degradedReport, meta, readyReport } from "@/test/fixtures/api";

import { fetchMeta, fetchReadiness } from "./api";

describe("fetchReadiness", () => {
  it("returns the report and request ID when the API is ready", async () => {
    routeFetch({
      "/api/v1/health/ready": () => jsonResponse(readyReport, 200, { "x-request-id": "req-1" }),
    });
    const result = await fetchReadiness();
    expect(result.report).toEqual(readyReport);
    expect(result.requestId).toBe("req-1");
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("treats a 503 with a readiness body as a degraded report, not an error", async () => {
    routeFetch({ "/api/v1/health/ready": () => jsonResponse(degradedReport, 503) });
    const result = await fetchReadiness();
    expect(result.report.status).toBe("not_ready");
  });

  it("raises ApiResponseError for any other status", async () => {
    routeFetch({
      "/api/v1/health/ready": () =>
        jsonResponse({ type: "nexus:errors/internal", status: 500 }, 500, { "x-request-id": "r9" }),
    });
    const error = await fetchReadiness().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiResponseError);
    expect(error).toMatchObject({ status: 500, requestId: "r9" });
  });

  it("raises ApiResponseError for a 503 that is not a readiness report", async () => {
    routeFetch({ "/api/v1/health/ready": () => jsonResponse({ detail: "busy" }, 503) });
    await expect(fetchReadiness()).rejects.toBeInstanceOf(ApiResponseError);
  });

  it("raises ApiUnreachableError when the request fails at the network layer", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(fetchReadiness()).rejects.toBeInstanceOf(ApiUnreachableError);
  });
});

describe("fetchMeta", () => {
  it("returns build metadata", async () => {
    routeFetch({ "/api/v1/meta": () => jsonResponse(meta) });
    await expect(fetchMeta()).resolves.toEqual(meta);
  });

  it("raises ApiResponseError on a non-2xx response", async () => {
    routeFetch({ "/api/v1/meta": () => jsonResponse({}, 404) });
    await expect(fetchMeta()).rejects.toBeInstanceOf(ApiResponseError);
  });
});
