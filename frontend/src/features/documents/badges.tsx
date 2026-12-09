import { Archive, Lock } from "lucide-react";

import { Badge } from "@/components/ui/badge";

import type { Classification, DocVersion, Lifecycle, ProcessingStatus } from "./api";

const CLASSIFICATION_TONE: Record<Classification, "neutral" | "accent" | "warning" | "danger"> = {
  public: "neutral",
  internal: "accent",
  confidential: "warning",
  restricted: "danger",
};

export function ClassificationBadge({ value }: { value: Classification }) {
  return <Badge tone={CLASSIFICATION_TONE[value]}>{value[0]!.toUpperCase() + value.slice(1)}</Badge>;
}

const STATUS_LABEL: Record<ProcessingStatus, string> = {
  uploaded: "Uploaded",
  queued: "Queued",
  extracting: "Extracting",
  chunking: "Chunking",
  embedding: "Embedding",
  indexing: "Indexing",
  verifying: "Verifying",
  completed: "Ready",
  partially_processed: "Partly processed",
  failed: "Failed",
};

export const QUEUED_HELP =
  "Waiting for processing. Text extraction and indexing arrive with the ingestion pipeline (roadmap Phase 4); until then the file is stored but not searchable.";

export function StatusBadge({ version }: { version: DocVersion | null }) {
  if (!version) return <Badge>No file</Badge>;
  const status = version.processing_status;
  const tone =
    status === "completed"
      ? "success"
      : status === "failed"
        ? "danger"
        : status === "partially_processed"
          ? "warning"
          : "neutral";
  return (
    <Badge tone={tone} title={status === "queued" ? QUEUED_HELP : (version.error_code ?? undefined)}>
      {STATUS_LABEL[status]}
    </Badge>
  );
}

export function LifecycleBadge({ value }: { value: Lifecycle }) {
  if (value === "active") return null;
  return (
    <Badge>
      <Archive aria-hidden /> {value === "archived" ? "Archived" : "Deleting"}
    </Badge>
  );
}

/** The admin-is-not-reader state: the caller may manage the document but cannot read it. */
export function ManagedNotReadable() {
  return (
    <Badge
      tone="warning"
      title="You can manage this document but not read its content. Request an access elevation if you need to."
      data-testid="managed-not-readable"
    >
      <Lock aria-hidden /> Managed, not readable
    </Badge>
  );
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
