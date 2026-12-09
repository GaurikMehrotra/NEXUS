import createClient, { type Middleware } from "openapi-fetch";

import { env } from "@/lib/env";

import type { components, paths } from "./schema";

/** Typed client generated from the backend's OpenAPI document (`pnpm gen:api`). */
export const api = createClient<paths>({ baseUrl: env.NEXT_PUBLIC_API_BASE_URL });

export type Schemas = components["schemas"];
export type ReadinessReport = Schemas["ReadinessReport"];
export type DependencyStatus = Schemas["DependencyStatus"];
export type Meta = Schemas["Meta"];

/** The API could not be reached at all (network error, CORS, server asleep). */
export class ApiUnreachableError extends Error {
  constructor(cause: unknown) {
    super("The NEXUS API could not be reached.", { cause });
    this.name = "ApiUnreachableError";
  }
}

/** The API answered, but not with a response this client understands. */
export class ApiResponseError extends Error {
  constructor(
    readonly status: number,
    readonly requestId: string | null,
  ) {
    super(`The NEXUS API returned HTTP ${status}.`);
    this.name = "ApiResponseError";
  }
}

/** An RFC 9457 problem returned by the API (`application/problem+json`). */
export interface ProblemBody {
  type?: string;
  title?: string;
  status?: number;
  detail?: string;
  request_id?: string;
  errors?: Array<{ loc?: string[]; msg?: string }>;
  /** Extension members some problems carry (e.g. the duplicates of a refused upload). */
  duplicates?: Array<{ document_id: string; title: string }>;
}

/** The API refused the request with a problem document. */
export class ApiProblemError extends ApiResponseError {
  /** The problem type without the `nexus:errors/` prefix, e.g. `last-owner`. */
  readonly type: string;
  readonly detail: string;
  readonly fieldErrors: Array<{ loc?: string[]; msg?: string }>;
  readonly duplicates: Array<{ document_id: string; title: string }>;

  constructor(status: number, requestId: string | null, body: ProblemBody | undefined) {
    super(status, requestId);
    this.name = "ApiProblemError";
    this.type = (body?.type ?? "").replace(/^nexus:errors\//, "");
    this.detail = body?.detail ?? body?.title ?? `The request failed (HTTP ${status}).`;
    this.fieldErrors = body?.errors ?? [];
    this.duplicates = body?.duplicates ?? [];
    this.message = this.detail;
  }
}

/* --- authentication ------------------------------------------------------------ */

type TokenSource = () => Promise<string | null>;
let tokenSource: TokenSource = async () => null;
let onUnauthorized: () => void = () => {};

/** Registered by the auth provider: where bearer tokens come from, and what to do on 401. */
export function configureApiAuth(source: TokenSource, unauthorized: () => void) {
  tokenSource = source;
  onUnauthorized = unauthorized;
}

/** The current bearer token, for requests that cannot go through the typed client (uploads). */
export async function currentAccessToken(): Promise<string | null> {
  return tokenSource();
}

/** Signals "the session is over" for requests made outside the typed client. */
export function reportUnauthorized() {
  onUnauthorized();
}

const authMiddleware: Middleware = {
  async onRequest({ request }) {
    const token = await tokenSource();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
  async onResponse({ request, response }) {
    // A rejected token means the session is over; a 401 without one is expected.
    if (response.status === 401 && request.headers.has("Authorization")) onUnauthorized();
    return response;
  },
};
api.use(authMiddleware);

/**
 * Awaits an openapi-fetch call and returns its data, or throws a typed error:
 * `ApiUnreachableError` without a response, `ApiProblemError` for refusals.
 */
export async function call<T>(
  request: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<{ data: T; response: Response }> {
  let result;
  try {
    result = await request;
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiUnreachableError(cause);
  }
  const { data, error, response } = result;
  if (!response.ok) {
    throw new ApiProblemError(
      response.status,
      response.headers.get("x-request-id"),
      (error ?? undefined) as ProblemBody | undefined,
    );
  }
  return { data: data as T, response };
}

/** A user-facing message for any error thrown by `call`. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiProblemError) {
    const fields = error.fieldErrors
      .filter((e) => e.msg)
      .map((e) => {
        const field = e.loc?.at(-1);
        return field && field !== "body" ? `${field}: ${e.msg}` : e.msg;
      });
    return fields.length ? `${error.detail} ${fields.join("; ")}` : error.detail;
  }
  if (error instanceof ApiUnreachableError) return "The NEXUS API could not be reached. Try again.";
  if (error instanceof Error && error.message) return error.message;
  return "Something went wrong. Try again.";
}
