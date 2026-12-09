import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { fetchMock } from "./fetch-mock";

// openapi-fetch captures `globalThis.fetch` when the client module is created, so the
// stub must be installed before any application module is imported.
vi.stubGlobal("fetch", fetchMock);

// jsdom lacks these browser APIs; Radix and next-themes touch them.
if (!window.matchMedia) {
  window.matchMedia = (query: string) =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList;
}
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= NoopResizeObserver;

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
});
