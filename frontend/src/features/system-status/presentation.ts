import type { DependencyStatus, Meta } from "@/lib/api/client";

export const DEPENDENCIES: Record<string, { name: string; description: string }> = {
  database: {
    name: "Database",
    description: "PostgreSQL: tenants, permissions, documents and audit records.",
  },
  vector_store: {
    name: "Vector index",
    description: "pgvector in PostgreSQL: chunk embeddings for semantic retrieval.",
  },
  object_storage: {
    name: "Object storage",
    description: "S3-compatible bucket for original uploaded files.",
  },
};

type ErrorCategory = NonNullable<DependencyStatus["error"]>;

export const ERROR_EXPLANATIONS: Record<ErrorCategory, string> = {
  timeout: "Did not respond within the time limit.",
  unavailable: "Could not be reached.",
  unauthorized: "Rejected the API's credentials.",
  schema_outdated: "Schema is not at the version this build expects. Run the database migrations.",
  error: "Failed with an unexpected error. Check the API logs using the request ID.",
};

export function describeDependency(key: string): { name: string; description: string } {
  return DEPENDENCIES[key] ?? { name: key.replaceAll("_", " "), description: "" };
}

/** Known dependencies first, in a stable order; anything new the API adds follows. */
export function orderedChecks(
  checks: Record<string, DependencyStatus>,
): Array<[string, DependencyStatus]> {
  const known = Object.keys(DEPENDENCIES).filter((key) => key in checks);
  const extra = Object.keys(checks)
    .filter((key) => !(key in DEPENDENCIES))
    .sort();
  return [...known, ...extra].map((key) => [key, checks[key] as DependencyStatus]);
}

/** Capabilities of this deployment; `off` says why one is unavailable. */
export const CAPABILITIES: Array<{ key: keyof Meta["features"]; label: string; off: string }> = [
  { key: "authentication", label: "Sign-in and organizations", off: "Not configured" },
  { key: "documents", label: "Document management", off: "Not configured" },
  { key: "retrieval", label: "Keyword retrieval", off: "Not configured" },
  { key: "dense_retrieval", label: "Semantic retrieval (embeddings)", off: "Not configured" },
  { key: "generation", label: "Generated answers", off: "Evidence only" },
  { key: "reranking", label: "Reranking", off: "Not enabled" },
];
