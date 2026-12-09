"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, call, currentAccessToken } from "@/lib/api/client";
import { env } from "@/lib/env";

export function useGaps(orgId: string, days: number) {
  return useQuery({
    queryKey: ["org", orgId, "insights", "gaps", days],
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/insights/knowledge-gaps", {
            params: { path: { org_id: orgId }, query: { days } },
          }),
        )
      ).data,
  });
}

export function useFeedbackAnalytics(orgId: string, days: number) {
  return useQuery({
    queryKey: ["org", orgId, "insights", "feedback", days],
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/insights/feedback", { params: { path: { org_id: orgId }, query: { days } } }),
        )
      ).data,
  });
}

export function useConflicts(orgId: string) {
  return useQuery({
    queryKey: ["org", orgId, "insights", "conflicts"],
    queryFn: async () =>
      (await call(api.GET("/api/v1/orgs/{org_id}/insights/conflicts", { params: { path: { org_id: orgId } } }))).data,
  });
}

export function useFreshness(orgId: string) {
  return useQuery({
    queryKey: ["org", orgId, "insights", "freshness"],
    queryFn: async () =>
      (await call(api.GET("/api/v1/orgs/{org_id}/insights/freshness", { params: { path: { org_id: orgId } } }))).data,
  });
}

export function useDiscover(orgId: string, q: string) {
  return useQuery({
    queryKey: ["org", orgId, "discover", q],
    enabled: q.trim().length > 0,
    queryFn: async () =>
      (await call(api.GET("/api/v1/orgs/{org_id}/discover", { params: { path: { org_id: orgId }, query: { q } } })))
        .data,
  });
}

const bookmarksKey = (orgId: string) => ["org", orgId, "bookmarks"] as const;

export function useBookmarks(orgId: string) {
  return useQuery({
    queryKey: bookmarksKey(orgId),
    queryFn: async () =>
      (await call(api.GET("/api/v1/orgs/{org_id}/bookmarks", { params: { path: { org_id: orgId } } }))).data,
  });
}

export function useToggleBookmark(orgId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { documentId: string; on: boolean }) =>
      v.on
        ? call(
            api.PUT("/api/v1/orgs/{org_id}/bookmarks", {
              params: { path: { org_id: orgId } },
              body: { document_id: v.documentId },
            }),
          )
        : call(
            api.DELETE("/api/v1/orgs/{org_id}/bookmarks/{document_id}", {
              params: { path: { org_id: orgId, document_id: v.documentId } },
            }),
          ),
    onSuccess: () => qc.invalidateQueries({ queryKey: bookmarksKey(orgId) }),
  });
}

/** Download a CSV export from the API (the server neutralizes spreadsheet formulas). */
export async function downloadCsv(path: string, filename: string): Promise<void> {
  const token = await currentAccessToken();
  const response = await fetch(`${env.NEXT_PUBLIC_API_BASE_URL}${path}`, {
    headers: token ? { authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) throw new Error(`The export failed (HTTP ${response.status}).`);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
