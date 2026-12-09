import { z } from "zod";

/**
 * Browser-visible configuration. Only NEXT_PUBLIC_* values belong here; they are
 * inlined into the client bundle at build time and must never contain secrets.
 */
const schema = z.object({
  NEXT_PUBLIC_API_BASE_URL: z
    .url({ protocol: /^https?$/ })
    .transform((value) => value.replace(/\/+$/, "")),
});

export const env = schema.parse({
  NEXT_PUBLIC_API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000",
});
