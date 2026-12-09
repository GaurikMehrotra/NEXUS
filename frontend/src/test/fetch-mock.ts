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

export interface RecordedRequest {
  method: string;
  path: string;
  search: string;
  headers: Headers;
  body: unknown;
}

/**
 * Route mocked requests by "METHOD /path". Handlers receive the recorded request.
 * Unknown routes fail loudly. Returns the list of requests seen, in order.
 */
export function routeApi(routes: Record<string, (request: RecordedRequest) => Response | Promise<Response>>) {
  const seen: RecordedRequest[] = [];
  fetchMock.mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(request.url);
    const text = request.method === "GET" || request.method === "DELETE" ? "" : await request.clone().text();
    const recorded: RecordedRequest = {
      method: request.method,
      path: url.pathname,
      search: url.search,
      headers: request.headers,
      body: text ? JSON.parse(text) : undefined,
    };
    seen.push(recorded);
    const handler = routes[`${request.method} ${url.pathname}`];
    if (!handler) throw new Error(`Unmocked request: ${request.method} ${url.pathname}`);
    return handler(recorded);
  });
  return seen;
}

export const noContent = () => new Response(null, { status: 204 });

export function problem(status: number, type: string, detail: string) {
  return new Response(JSON.stringify({ type: `nexus:errors/${type}`, title: detail, status, detail }), {
    status,
    headers: { "content-type": "application/problem+json" },
  });
}
