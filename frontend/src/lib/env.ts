import { z } from "zod";

/**
 * Browser-visible configuration. Only NEXT_PUBLIC_* values belong here; they are
 * inlined into the client bundle at build time and must never contain secrets.
 * (The Supabase publishable key is designed to be public: it identifies the
 * project, and grants nothing on its own.)
 */
const schema = z
  .object({
    NEXT_PUBLIC_API_BASE_URL: z
      .url({ protocol: /^https?$/ })
      .transform((value) => value.replace(/\/+$/, "")),
    /** `dev`: the API's development token endpoint. `supabase`: Supabase Auth. */
    NEXT_PUBLIC_AUTH_MODE: z.enum(["dev", "supabase"]),
    NEXT_PUBLIC_SUPABASE_URL: z
      .url({ protocol: /^https?$/ })
      .transform((value) => value.replace(/\/+$/, ""))
      .optional(),
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: z.string().min(20).optional(),
  })
  .superRefine((value, ctx) => {
    if (value.NEXT_PUBLIC_AUTH_MODE !== "supabase") return;
    for (const key of ["NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY"] as const) {
      if (!value[key]) {
        ctx.addIssue({ code: "custom", path: [key], message: `${key} is required with supabase auth` });
      }
    }
  });

const blankToUndefined = (value: string | undefined) => (value ? value : undefined);

export const env = schema.parse({
  NEXT_PUBLIC_API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000",
  NEXT_PUBLIC_AUTH_MODE: process.env.NEXT_PUBLIC_AUTH_MODE || "dev",
  NEXT_PUBLIC_SUPABASE_URL: blankToUndefined(process.env.NEXT_PUBLIC_SUPABASE_URL),
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: blankToUndefined(
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  ),
});
