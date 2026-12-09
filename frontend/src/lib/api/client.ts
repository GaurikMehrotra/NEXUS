import createClient from "openapi-fetch";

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
