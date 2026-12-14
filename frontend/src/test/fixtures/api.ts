import type { DependencyStatus, Meta, ReadinessReport } from "@/lib/api/client";

const up = (latency_ms: number): DependencyStatus => ({ status: "up", latency_ms, error: null });

export const readyReport: ReadinessReport = {
  status: "ready",
  checks: { database: up(4.2), vector_store: up(3.1), object_storage: up(6.8) },
};

export const degradedReport: ReadinessReport = {
  status: "not_ready",
  checks: {
    database: up(4.2),
    vector_store: { status: "down", latency_ms: 2.0, error: "unavailable" },
    object_storage: up(6.8),
  },
};

export const allDownReport: ReadinessReport = {
  status: "not_ready",
  checks: {
    database: { status: "down", latency_ms: 1, error: "schema_outdated" },
    vector_store: { status: "down", latency_ms: 1, error: "unauthorized" },
    object_storage: { status: "down", latency_ms: 1, error: "timeout" },
  },
};

export const meta: Meta = {
  name: "nexus",
  version: "0.1.0",
  git_sha: "0123456789abcdef0123",
  environment: "development",
  features: {
    authentication: true,
    documents: false,
    retrieval: false,
    dense_retrieval: false,
    reranking: false,
    generation: false,
  },
};
