import { vi } from "vitest";

export const fetchMock = vi.fn<typeof fetch>();

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

/** Route mocked requests by URL path. Unknown paths fail loudly. */
export function routeFetch(routes: Record<string, () => Response | Promise<Response>>) {
  fetchMock.mockImplementation(async (input) => {
    const url = new URL(input instanceof Request ? input.url : String(input));
    const handler = routes[url.pathname];
    if (!handler) throw new Error(`Unmocked request: ${url.pathname}`);
    return handler();
  });
}
