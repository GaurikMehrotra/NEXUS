"use client";

import { Archive, Download, RefreshCw, RotateCcw, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiProblemError, errorMessage } from "@/lib/api/client";
import { formatDate } from "@/features/orgs/screens/shared";

import { useCurrentOrg } from "../../orgs/org-provider";
import { BookmarkButton } from "../../insights/bookmark-button";
import { ElevationRequest, PermissionPreview } from "../access-panels";
import { AclEditor } from "../acl-editor";
import {
  CLASSIFICATIONS,
  CLASSIFICATION_HELP,
  IN_FLIGHT,
  requestDownload,
  useCollections,
  useDeleteDocument,
  useDocument,
  useSetDocumentArchived,
  useUpdateDocument,
  useUploadVersion,
  useProcessing,
  useReprocess,
  useVersions,
  type Classification,
  type DocumentItem,
  type DocVersion,
} from "../api";
import {
  ClassificationBadge,
  LifecycleBadge,
  ManagedNotReadable,
  QUEUED_HELP,
  StatusBadge,
  formatBytes,
} from "../badges";

type Notice = { tone: "danger" | "success"; text: string } | null;

function Metadata({
  orgId,
  doc,
  etag,
  setNotice,
}: {
  orgId: string;
  doc: DocumentItem;
  etag: string | null;
  setNotice: (n: Notice) => void;
}) {
  const update = useUpdateDocument(orgId, doc.id);
  const collections = useCollections(orgId);
  const [title, setTitle] = useState(doc.title);
  const [tags, setTags] = useState(doc.tags.join(", "));
  const canManage = doc.access.manageable;

  const save = async (changes: Parameters<typeof update.mutateAsync>[0]["changes"]) => {
    try {
      await update.mutateAsync({ etag, changes });
      setNotice({ tone: "success", text: "Saved." });
    } catch (error) {
      setNotice({ tone: "danger", text: errorMessage(error) });
    }
  };

  return (
    <section aria-label="Details" className="grid gap-4 rounded-lg border bg-surface p-4 sm:grid-cols-2">
      <form
        className="flex flex-col gap-1.5 text-sm font-medium"
        onSubmit={(e) => {
          e.preventDefault();
          void save({ title: title.trim() });
        }}
      >
        <label htmlFor="doc-title">Title</label>
        <div className="flex gap-2">
          <Input
            id="doc-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            disabled={!canManage}
            maxLength={300}
          />
          {canManage ? (
            <Button
              type="submit"
              variant="outline"
              disabled={update.isPending || !title.trim() || title.trim() === doc.title}
            >
              Rename
            </Button>
          ) : null}
        </div>
      </form>
      <form
        className="flex flex-col gap-1.5 text-sm font-medium"
        onSubmit={(e) => {
          e.preventDefault();
          void save({
            tags: tags
              .split(",")
              .map((t) => t.trim())
              .filter(Boolean),
          });
        }}
      >
        <label htmlFor="doc-tags">Tags (comma separated)</label>
        <div className="flex gap-2">
          <Input id="doc-tags" value={tags} onChange={(e) => setTags(e.target.value)} disabled={!canManage} />
          {canManage ? (
            <Button type="submit" variant="outline" disabled={update.isPending}>
              Save tags
            </Button>
          ) : null}
        </div>
      </form>
      <label className="flex flex-col gap-1.5 text-sm font-medium">
        Classification
        <Select
          value={doc.classification}
          disabled={!canManage || update.isPending}
          onChange={(e) => void save({ classification: e.target.value as Classification })}
          aria-label="Classification"
        >
          {CLASSIFICATIONS.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </Select>
        <span className="text-xs font-normal text-muted-foreground">{CLASSIFICATION_HELP[doc.classification]}</span>
      </label>
      <label className="flex flex-col gap-1.5 text-sm font-medium">
        Collection
        <Select
          value={doc.collection_id}
          disabled={!canManage || update.isPending}
          onChange={(e) => void save({ collection_id: e.target.value })}
          aria-label="Collection"
        >
          {!collections.items.some((c) => c.id === doc.collection_id) ? (
            <option value={doc.collection_id}>{doc.collection_name}</option>
          ) : null}
          {collections.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
      </label>
      {canManage ? (
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input
            type="checkbox"
            checked={doc.inherit_collection_acl}
            disabled={update.isPending}
            onChange={(e) => void save({ inherit_collection_acl: e.target.checked })}
          />
          Inherit the collection&apos;s access list
        </label>
      ) : null}
    </section>
  );
}

const STAGE_LABEL: Record<string, string> = {
  extract: "Extract text",
  chunk: "Chunk",
  embed: "Embed",
  index: "Index",
  verify: "Verify",
  activate: "Activate",
};

function ProcessingDetails({
  orgId,
  doc,
  version,
  onError,
}: {
  orgId: string;
  doc: DocumentItem;
  version: DocVersion;
  onError: (message: string) => void;
}) {
  const processing = useProcessing(orgId, doc.id, version.id, true);
  const reprocess = useReprocess(orgId, doc.id);
  const data = processing.data;
  const inFlight = IN_FLIGHT.includes(data?.status ?? version.processing_status);
  return (
    <div className="basis-full rounded-md bg-muted/40 p-3 text-xs" data-testid={`processing-v${version.version_no}`}>
      {processing.isPending ? <Skeleton className="h-10 w-full" /> : null}
      {processing.error ? <Alert tone="danger">{errorMessage(processing.error)}</Alert> : null}
      {data ? (
        <div className="flex flex-col gap-2">
          {data.stages.length === 0 ? <p>No stage has run yet.</p> : null}
          <ol className="flex flex-col gap-1">
            {data.stages.map((s) => (
              <li key={`${s.stage}-${s.attempt}`} className="flex flex-wrap gap-2">
                <span className="w-28 font-medium">{STAGE_LABEL[s.stage] ?? s.stage}</span>
                <span>{s.status}</span>
                {s.attempt > 1 ? <span>attempt {s.attempt}</span> : null}
                {s.duration_ms != null ? <span>{s.duration_ms} ms</span> : null}
                {s.error_code ? <span className="text-danger">{s.error_code}</span> : null}
              </li>
            ))}
          </ol>
          {data.error_code ? <p className="text-danger">Failed: {data.error_code}</p> : null}
          {data.job ? (
            <p>
              Job {data.job.status} · attempt {data.job.attempts} of {data.job.max_attempts}
              {data.job.last_error ? ` · ${data.job.last_error}` : ""}
            </p>
          ) : null}
          {doc.access.manageable && !inFlight ? (
            <div>
              <Button
                variant="outline"
                size="sm"
                disabled={reprocess.isPending}
                onClick={() => reprocess.mutate(version.id, { onError: (e) => onError(errorMessage(e)) })}
              >
                <RefreshCw aria-hidden /> Reprocess
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function Versions({ orgId, doc, setNotice }: { orgId: string; doc: DocumentItem; setNotice: (n: Notice) => void }) {
  const versions = useVersions(orgId, doc.id);
  const upload = useUploadVersion(orgId, doc.id);
  const [open, setOpen] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [duplicate, setDuplicate] = useState<File | null>(null);

  const send = async (file: File, allowDuplicate: boolean) => {
    setProgress(0);
    setDuplicate(null);
    try {
      await upload.mutateAsync({
        file,
        allowDuplicate,
        onProgress: setProgress,
      });
      setNotice({
        tone: "success",
        text: `Uploaded ${file.name} as a new version.`,
      });
    } catch (error) {
      if (error instanceof ApiProblemError && error.type === "duplicate-document") setDuplicate(file);
      else setNotice({ tone: "danger", text: errorMessage(error) });
    } finally {
      setProgress(null);
    }
  };

  const download = async (versionId: string) => {
    try {
      const out = await requestDownload(orgId, doc.id, versionId);
      window.location.assign(out.url);
    } catch (error) {
      setNotice({ tone: "danger", text: errorMessage(error) });
    }
  };

  return (
    <section aria-label="Versions" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Versions</h2>
        {doc.access.contributable && doc.lifecycle_status === "active" ? (
          <>
            <input
              ref={input}
              type="file"
              hidden
              data-testid="version-input"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) void send(file, false);
              }}
            />
            <Button variant="outline" onClick={() => input.current?.click()} disabled={progress !== null}>
              <Upload aria-hidden />{" "}
              {progress !== null ? `Uploading ${Math.round(progress * 100)}%` : "Upload new version"}
            </Button>
          </>
        ) : null}
      </div>
      <p className="text-xs text-muted-foreground">
        The current version only changes once a new version has finished processing. {QUEUED_HELP}
      </p>
      {duplicate ? (
        <Alert tone="warning">
          <p>This exact file already exists in your organization.</p>
          <Button size="sm" variant="outline" className="mt-2" onClick={() => void send(duplicate, true)}>
            Upload anyway
          </Button>
        </Alert>
      ) : null}
      {versions.error ? <Alert tone="danger">{errorMessage(versions.error)}</Alert> : null}
      {versions.isPending ? <Skeleton className="h-16 w-full" /> : null}
      <ul className="divide-y rounded-lg border bg-surface" data-testid="versions">
        {(versions.data ?? []).map((v) => (
          <li key={v.id} className="flex flex-wrap items-center gap-2 p-3 text-sm">
            <span className="min-w-0 flex-1">
              <span className="font-medium">v{v.version_no}</span> · {v.original_filename} · {formatBytes(v.size_bytes)}{" "}
              · {formatDate(v.created_at)}
            </span>
            {v.is_current ? <Badge tone="accent">Current</Badge> : null}
            <StatusBadge version={v} />
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={open === v.id}
              onClick={() => setOpen(open === v.id ? null : v.id)}
            >
              Processing
            </Button>
            {doc.access.readable ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => void download(v.id)}
                aria-label={`Download v${v.version_no}`}
              >
                <Download aria-hidden /> Download
              </Button>
            ) : null}
            {open === v.id ? (
              <ProcessingDetails
                orgId={orgId}
                doc={doc}
                version={v}
                onError={(message) => setNotice({ tone: "danger", text: message })}
              />
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function DocumentDetailPage({ documentId }: { documentId: string }) {
  const org = useCurrentOrg();
  const router = useRouter();
  const query = useDocument(org.id, documentId);
  const doc = query.data?.document;
  const archive = useSetDocumentArchived(org.id, documentId);
  const remove = useDeleteDocument(org.id, documentId);
  const [notice, setNotice] = useState<Notice>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  if (query.isPending) return <Skeleton className="h-40 w-full" />;
  if (query.error || !doc) {
    return (
      <Alert tone="danger">
        <p>{query.error ? errorMessage(query.error) : "Document not found."}</p>
        <Link href="/documents" className="mt-2 inline-block underline">
          Back to documents
        </Link>
      </Alert>
    );
  }

  const canManage = doc.access.manageable;
  const managedOnly = canManage && !doc.access.readable;
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      setNotice({ tone: "success", text: ok });
    } catch (error) {
      setNotice({ tone: "danger", text: errorMessage(error) });
    }
  };

  return (
    <div className="flex flex-col gap-6" data-testid="document-detail">
      <PageHeader
        title={doc.title}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <ClassificationBadge value={doc.classification} />
            <LifecycleBadge value={doc.lifecycle_status} />
            {managedOnly ? <ManagedNotReadable /> : null}
            <BookmarkButton orgId={org.id} documentId={doc.id} />
            <span>
              {doc.collection_name} · owned by {doc.owner_name} · updated {formatDate(doc.updated_at)}
            </span>
          </span>
        }
        actions={
          canManage ? (
            <div className="flex flex-wrap gap-2">
              {doc.lifecycle_status === "archived" ? (
                <Button
                  variant="outline"
                  onClick={() => void act(() => archive.mutateAsync(false), "Restored.")}
                  disabled={archive.isPending}
                >
                  <RotateCcw aria-hidden /> Restore
                </Button>
              ) : (
                <Button
                  variant="outline"
                  onClick={() => void act(() => archive.mutateAsync(true), "Archived.")}
                  disabled={archive.isPending}
                >
                  <Archive aria-hidden /> Archive
                </Button>
              )}
              <Button variant="outline" onClick={() => setConfirmDelete(true)}>
                <Trash2 aria-hidden /> Delete
              </Button>
            </div>
          ) : null
        }
      />
      {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}
      {confirmDelete ? (
        <Alert tone="danger" data-testid="confirm-delete">
          <p>
            Permanently delete <strong>{doc.title}</strong>? Its files and index entries are purged and this cannot be
            undone.
          </p>
          <div className="mt-2 flex gap-2">
            <Button
              size="sm"
              onClick={() =>
                void act(async () => {
                  await remove.mutateAsync();
                  router.push("/documents");
                }, "Deletion started.")
              }
              disabled={remove.isPending}
            >
              Delete permanently
            </Button>
            <Button size="sm" variant="outline" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
          </div>
        </Alert>
      ) : null}
      {managedOnly ? (
        <Alert tone="warning" data-testid="not-readable-notice">
          You manage this document but are not allowed to read it. Owners and administrators do not read documents by
          default.
          {org.isAdmin ? " Take an elevation below if you have a legitimate need." : ""}
        </Alert>
      ) : null}

      <Metadata
        key={`${doc.id}-${query.dataUpdatedAt}`}
        orgId={org.id}
        doc={doc}
        etag={query.data?.etag ?? null}
        setNotice={setNotice}
      />
      <Versions orgId={org.id} doc={doc} setNotice={setNotice} />

      {canManage ? (
        <>
          <section className="flex flex-col gap-3">
            <h2 className="text-lg font-semibold">Access</h2>
            <AclEditor orgId={org.id} scope={{ kind: "document", id: doc.id }} />
          </section>
          <section className="flex flex-col gap-3">
            <h2 className="text-lg font-semibold">Why can (or can&apos;t) someone read this?</h2>
            <PermissionPreview orgId={org.id} documentId={doc.id} />
          </section>
          {managedOnly && org.isAdmin ? (
            <section className="flex flex-col gap-3">
              <h2 className="text-lg font-semibold">Elevation</h2>
              <ElevationRequest orgId={org.id} target={{ document_id: doc.id }} />
            </section>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
