"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, call, type Schemas } from "@/lib/api/client";

export type SearchResult = Schemas["SearchOut"];
export type Passage = Schemas["PassageOut"];
export type EvaluationRun = Schemas["RunOut"];
export type Strategy = Schemas["SearchRequest"]["strategy"];

export const STRATEGIES = ["bm25", "dense", "hybrid", "hybrid_rerank"] as const;

export function useSearch(orgId: string) {
  return useMutation({
    mutationFn: async (input: { query: string; strategy?: (typeof STRATEGIES)[number]; classification?: string }) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/search", {
            params: { path: { org_id: orgId } },
            body: {
              query: input.query,
              top_k: 10,
              strategy: input.strategy,
              filters: input.classification ? { classifications: [input.classification] } : undefined,
            },
          }),
        )
      ).data,
  });
}

export function useEvaluationRuns(orgId: string) {
  return useQuery({
    queryKey: ["org", orgId, "evaluations"],
    queryFn: async () =>
      (await call(api.GET("/api/v1/orgs/{org_id}/evaluations/runs", { params: { path: { org_id: orgId } } }))).data,
  });
}

export function useRunEvaluation(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/evaluations/runs", {
            params: { path: { org_id: orgId } },
            body: { dataset: "acme-golden-v1", k: 5 },
          }),
        )
      ).data,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["org", orgId, "evaluations"] }),
  });
}
