import { useSyncExternalStore } from "react";

const subscribeToNothing = () => () => {};

/**
 * Reads a value that only exists in the browser (storage, location). Prerendering and
 * hydration see `serverValue`; the browser then re-renders with `read()`. `read` must
 * return the same value for the same underlying state (strings, null, singletons).
 */
export function useBrowserValue<T>(read: () => T, serverValue: T): T {
  return useSyncExternalStore(subscribeToNothing, read, () => serverValue);
}
