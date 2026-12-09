import { useQuery } from "@tanstack/react-query";

import {
  api,
  ApiResponseError,
  ApiUnreachableError,
  type Meta,
  type ReadinessReport,
} from "@/lib/api/client";

export const READINESS_REFRESH_MS = 15_000;

export interface ReadinessResult {
  report: ReadinessReport;
  requestId: string | null;
  checkedAt: Date;
}

/**
 * Readiness is a real backend call. 200 and 503 both carry a report (503 means a
 * dependency is down); anything else, or no response at all, is surfaced as an error.
 */
export async function fetchReadiness(signal?: AbortSignal): Promise<ReadinessResult> {
  let result;
  try {
    result = await api.GET("/api/v1/health/ready", { signal });
  } catch (cause) {
    if (signal?.aborted) throw cause;
    throw new ApiUnreachableError(cause);
  }
  const { data, error, response } = result;
  const requestId = response.headers.get("x-request-id");
  const report = data ?? (response.status === 503 ? error : undefined);
  if (!report || !("checks" in report)) {
    throw new ApiResponseError(response.status, requestId);
  }
  return { report, requestId, checkedAt: new Date() };
}

export async function fetchMeta(signal?: AbortSignal): Promise<Meta> {
  let result;
  try {
    result = await api.GET("/api/v1/meta", { signal });
  } catch (cause) {
    if (signal?.aborted) throw cause;
    throw new ApiUnreachableError(cause);
  }
  if (!result.data) {
    throw new ApiResponseError(result.response.status, result.response.headers.get("x-request-id"));
  }
  return result.data;
}

export function useReadiness() {
  return useQuery({
    queryKey: ["health", "ready"],
    queryFn: ({ signal }) => fetchReadiness(signal),
    refetchInterval: READINESS_REFRESH_MS,
    refetchOnWindowFocus: true,
    retry: false, // each poll is a fresh, honest observation
  });
}

export function useMeta() {
  return useQuery({
    queryKey: ["meta"],
    queryFn: ({ signal }) => fetchMeta(signal),
    staleTime: 5 * 60_000,
    retry: 1,
  });
}
