import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { createQueryClient } from "./query-client";

/**
 * Regression: a list whose first load is still in flight when the user creates an item must
 * show the item once the creation succeeds (seen as a flaky full-stack test on mobile).
 */
async function createWhileFirstLoadIsInFlight(client: QueryClient) {
  const server: string[] = [];
  const key = ["org", "o1", "collections"];
  const observer = new QueryObserver<string[]>(client, {
    queryKey: key,
    queryFn: async () => {
      const snapshot = [...server]; // the server answers with the state at request time
      await new Promise((resolve) => setTimeout(resolve, 30));
      return snapshot;
    },
  });
  const unsubscribe = observer.subscribe(() => {});
  await new Promise((resolve) => setTimeout(resolve, 5)); // first GET is in flight
  server.push("Policies"); // POST commits
  await client.invalidateQueries({ queryKey: key }); // the mutation's onSuccess
  await new Promise((resolve) => setTimeout(resolve, 60));
  const data = client.getQueryData<string[]>(key);
  unsubscribe();
  return data;
}

describe("createQueryClient", () => {
  it("refetches after invalidation even when the first fetch was still in flight", async () => {
    expect(await createWhileFirstLoadIsInFlight(createQueryClient())).toEqual(["Policies"]);
  });

  it("documents the upstream behaviour it guards against", async () => {
    expect(await createWhileFirstLoadIsInFlight(new QueryClient())).toEqual([]);
  });
});
