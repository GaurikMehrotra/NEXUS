import type { DependencyStatus, Meta } from "@/lib/api/client";

export const DEPENDENCIES: Record<string, { name: string; description: string }> = {
  database: {
    name: "Database",
    description: "PostgreSQL: tenants, permissions, documents and audit records.",
  },
  vector_store: {
    name: "Vector index",
    description: "Qdrant: dense embeddings for semantic retrieval.",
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

export const CAPABILITIES: Array<{ key: keyof Meta["features"]; label: string; phase: number }> = [
  { key: "authentication", label: "Sign-in and organizations", phase: 2 },
  { key: "documents", label: "Document management", phase: 3 },
  { key: "retrieval", label: "Hybrid retrieval", phase: 5 },
  { key: "reranking", label: "Reranking", phase: 5 },
  { key: "generation", label: "Grounded answers", phase: 6 },
];
