import { env } from "@/lib/env";

import { createDevAuthClient } from "./dev-client";
import { createSupabaseAuthClient } from "./supabase-client";
import type { AuthClient } from "./types";

let instance: AuthClient | null = null;

/** The configured auth client (browser only), created once. */
export function getAuthClient(): AuthClient {
  if (!instance) {
    instance =
      env.NEXT_PUBLIC_AUTH_MODE === "supabase"
        ? createSupabaseAuthClient(
            env.NEXT_PUBLIC_SUPABASE_URL as string,
            env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY as string,
          )
        : createDevAuthClient();
  }
  return instance;
}

/**
 * Only same-origin paths are accepted as post-sign-in destinations, so a crafted
 * `?next=` link cannot send a user to another site.
 */
export function safeNextPath(value: string | null | undefined, fallback = "/"): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) {
    return fallback;
  }
  try {
    const url = new URL(value, "http://nexus.invalid");
    if (url.origin !== "http://nexus.invalid") return fallback;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return fallback;
  }
}
