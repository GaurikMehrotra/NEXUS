import {
  QueryClient,
  type InvalidateOptions,
  type InvalidateQueryFilters,
  type QueryClientConfig,
} from "@tanstack/react-query";

/**
 * A QueryClient whose invalidation always reflects the write that triggered it.
 *
 * TanStack Query reuses an in-flight fetch when a query is invalidated before its first
 * response arrives (it only cancels in-flight fetches of queries that already have data).
 * That fetch was sent before the mutation committed, so a list loaded while the user
 * creates an item would show the pre-write result (for example "No collections yet").
 * Here such first fetches are cancelled first, so the invalidation starts a fresh one.
 */
export class AppQueryClient extends QueryClient {
  override async invalidateQueries(filters?: InvalidateQueryFilters, options?: InvalidateOptions): Promise<void> {
    await this.cancelQueries({
      ...filters,
      predicate: (query) =>
        query.state.data === undefined &&
        query.state.fetchStatus === "fetching" &&
        (filters?.predicate?.(query) ?? true),
    });
    return super.invalidateQueries(filters, options);
  }
}

export function createQueryClient(config?: QueryClientConfig) {
  return new AppQueryClient(config);
}
