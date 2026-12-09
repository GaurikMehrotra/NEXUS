"use client";

import { FileUp, X } from "lucide-react";
import { useRef, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { ApiProblemError, errorMessage } from "@/lib/api/client";

import { CLASSIFICATIONS, useCollections, useUploadDocument, type Classification } from "./api";
import { useCurrentOrg } from "../orgs/org-provider";

type Item = {
  id: number;
  file: File;
  state: "uploading" | "done" | "error" | "duplicate";
  progress: number;
  message?: string;
  duplicates?: Array<{ document_id: string; title: string }>;
};

const MAX_PARALLEL = 3;
let nextId = 1;

/**
 * Drag-and-drop, bulk upload with per-file progress. Each file is its own request, so one
 * rejected file (wrong type, too large, duplicate) never blocks the others.
 */
export function UploadPanel({ defaultCollectionId }: { defaultCollectionId?: string }) {
  const org = useCurrentOrg();
  const collections = useCollections(org.id);
  const upload = useUploadDocument(org.id);
  const [collectionId, setCollectionId] = useState(defaultCollectionId ?? "");
  const [classification, setClassification] = useState<Classification | "">("");
  const [items, setItems] = useState<Item[]>([]);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const running = useRef(0);
  const waiting = useRef<Array<() => void>>([]);

  const writable = collections.items.filter((c) => c.can_contribute && !c.archived);
  const chosen = collectionId || writable[0]?.id || "";

  const patch = (id: number, changes: Partial<Item>) => {
    setItems((current) => current.map((item) => (item.id === id ? { ...item, ...changes } : item)));
  };

  const send = async (item: Item, allowDuplicate: boolean) => {
    while (running.current >= MAX_PARALLEL) await new Promise<void>((resolve) => waiting.current.push(resolve));
    running.current += 1;
    patch(item.id, {
      state: "uploading",
      progress: 0,
      message: undefined,
      duplicates: undefined,
    });
    try {
      await upload.mutateAsync({
        file: item.file,
        collectionId: chosen,
        allowDuplicate,
        classification: classification || undefined,
        onProgress: (progress) => patch(item.id, { progress }),
      });
      patch(item.id, { state: "done", progress: 1 });
    } catch (error) {
      if (error instanceof ApiProblemError && error.type === "duplicate-document") {
        patch(item.id, {
          state: "duplicate",
          message: error.detail,
          duplicates: error.duplicates,
        });
      } else {
        patch(item.id, { state: "error", message: errorMessage(error) });
      }
    } finally {
      running.current -= 1;
      waiting.current.shift()?.();
    }
  };

  const add = (files: FileList | File[]) => {
    const added = Array.from(files).map<Item>((file) => ({
      id: nextId++,
      file,
      state: "uploading",
      progress: 0,
    }));
    // No target collection yet (still loading): never send a request the API must refuse.
    if (added.length === 0 || !chosen) return;
    setItems((current) => [...added, ...current]);
    for (const item of added) void send(item, false);
  };

  if (!collections.isPending && writable.length === 0) {
    return (
      <Alert tone="info" data-testid="no-writable-collection">
        You cannot add documents yet. Ask a collection manager to give you contribute access
        {org.isAdmin ? ", or create a collection from Collections." : "."}
      </Alert>
    );
  }

  return (
    <section aria-label="Upload documents" className="flex flex-col gap-3 rounded-lg border bg-surface p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
        <label className="flex flex-1 flex-col gap-1.5 text-sm font-medium">
          Collection
          <Select value={chosen} onChange={(e) => setCollectionId(e.target.value)} aria-label="Upload to collection">
            {writable.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium sm:w-48">
          Classification
          <Select
            value={classification}
            onChange={(e) => setClassification(e.target.value as Classification | "")}
            aria-label="Classification for new documents"
          >
            <option value="">Collection default</option>
            {CLASSIFICATIONS.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </Select>
        </label>
      </div>
      <div
        data-testid="dropzone"
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          add(e.dataTransfer.files);
        }}
        className={`flex flex-col items-center gap-2 rounded-lg border-2 border-dashed p-6 text-center text-sm transition-colors ${
          dragging ? "border-primary bg-accent" : "border-border"
        }`}
      >
        <FileUp aria-hidden className="size-6 text-muted-foreground" />
        <p>Drag files here, or</p>
        <Button variant="outline" size="sm" onClick={() => input.current?.click()} disabled={!chosen}>
          Choose files
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          disabled={!chosen}
          aria-label="Files to upload"
          data-testid="file-input"
          accept=".pdf,.docx,.html,.htm,.md,.markdown,.csv"
          onChange={(e) => {
            if (e.target.files) add(e.target.files);
            e.target.value = "";
          }}
        />
        <p className="text-xs text-muted-foreground">
          PDF, DOCX, HTML, Markdown or CSV. Macro-enabled and legacy Office files are rejected.
        </p>
      </div>
      {items.length > 0 ? (
        <ul className="flex flex-col gap-2" data-testid="upload-list">
          {items.map((item) => (
            <li key={item.id} className="rounded-md border p-3 text-sm" data-testid={`upload-${item.file.name}`}>
              <div className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate font-medium">{item.file.name}</span>
                <span className="text-xs text-muted-foreground">
                  {item.state === "uploading"
                    ? `${Math.round(item.progress * 100)}%`
                    : item.state === "done"
                      ? "Uploaded"
                      : ""}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`Dismiss ${item.file.name}`}
                  onClick={() => setItems((current) => current.filter((i) => i.id !== item.id))}
                >
                  <X aria-hidden />
                </Button>
              </div>
              {item.state === "uploading" ? (
                <progress
                  className="mt-2 h-1.5 w-full"
                  value={item.progress}
                  max={1}
                  aria-label={`Progress for ${item.file.name}`}
                />
              ) : null}
              {item.state === "error" ? (
                <p className="mt-1 text-danger" role="alert">
                  {item.message}
                </p>
              ) : null}
              {item.state === "duplicate" ? (
                <div className="mt-1 flex flex-col gap-2" role="alert">
                  <p className="text-warning">
                    {item.message}
                    {item.duplicates?.length ? ` Existing: ${item.duplicates.map((d) => d.title).join(", ")}.` : ""}
                  </p>
                  <div>
                    <Button size="sm" variant="outline" onClick={() => void send(item, true)}>
                      Upload anyway
                    </Button>
                  </div>
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
