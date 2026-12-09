"use client";

import { Archive, RotateCcw, Trash2 } from "lucide-react";
import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Select, Textarea } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";
import { ListState } from "@/features/orgs/screens/shared";

import { useCurrentOrg } from "../../orgs/org-provider";
import { AclEditor } from "../acl-editor";
import {
  CLASSIFICATIONS,
  useCollections,
  useCreateCollection,
  useDeleteCollection,
  useSetCollectionArchived,
  useUpdateCollection,
  type Classification,
  type Collection,
} from "../api";

function CollectionCard({ orgId, collection }: { orgId: string; collection: Collection }) {
  const archive = useSetCollectionArchived(orgId);
  const update = useUpdateCollection(orgId);
  const remove = useDeleteCollection(orgId);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(collection.name);
  const [notice, setNotice] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setNotice(null);
    try {
      await fn();
    } catch (error) {
      setNotice(errorMessage(error));
    }
  };

  return (
    <li className="flex flex-col gap-3 p-4" data-testid={`collection-${collection.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 font-medium">
            {collection.name}
            {collection.archived ? <Badge>Archived</Badge> : null}
          </div>
          <div className="text-xs text-muted-foreground">
            {collection.document_count} document
            {collection.document_count === 1 ? "" : "s"} · default {collection.default_classification}
            {collection.description ? ` · ${collection.description}` : ""}
          </div>
        </div>
        {collection.can_manage ? (
          <>
            <Button variant="outline" size="sm" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
              {open ? "Close" : "Manage"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={archive.isPending}
              onClick={() =>
                void run(() =>
                  archive.mutateAsync({
                    id: collection.id,
                    archive: !collection.archived,
                  }),
                )
              }
            >
              {collection.archived ? <RotateCcw aria-hidden /> : <Archive aria-hidden />}{" "}
              {collection.archived ? "Restore" : "Archive"}
            </Button>
          </>
        ) : null}
      </div>
      {notice ? <Alert tone="danger">{notice}</Alert> : null}
      {open ? (
        <div className="flex flex-col gap-4 border-t pt-3">
          <form
            className="flex flex-wrap gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run(() =>
                update.mutateAsync({
                  collection,
                  changes: { name: name.trim() },
                }),
              );
            }}
          >
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              aria-label="Collection name"
              className="max-w-sm"
            />
            <Button
              type="submit"
              variant="outline"
              disabled={update.isPending || !name.trim() || name.trim() === collection.name}
            >
              Rename
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={remove.isPending}
              onClick={() => void run(() => remove.mutateAsync(collection.id))}
              title="Only an empty collection can be deleted"
            >
              <Trash2 aria-hidden /> Delete
            </Button>
          </form>
          <AclEditor orgId={orgId} scope={{ kind: "collection", id: collection.id }} />
        </div>
      ) : null}
    </li>
  );
}

export function CollectionsPage() {
  const org = useCurrentOrg();
  const [archived, setArchived] = useState(false);
  const collections = useCollections(org.id, archived);
  const create = useCreateCollection(org.id);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [classification, setClassification] = useState<Classification>("internal");
  const [error, setError] = useState<string | null>(null);
  const canCreate = org.role !== "viewer";

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Collections"
        description="Folders that group documents and share an access list. You only see collections you can use."
        actions={
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived
          </label>
        }
      />
      {canCreate ? (
        <form
          className="grid gap-3 rounded-lg border bg-surface p-4 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_10rem_auto] lg:items-end"
          aria-label="New collection"
          onSubmit={(e) => {
            e.preventDefault();
            setError(null);
            void create
              .mutateAsync({
                name: name.trim(),
                description: description.trim(),
                default_classification: classification,
              })
              .then(() => {
                setName("");
                setDescription("");
              })
              .catch((err: unknown) => setError(errorMessage(err)));
          }}
        >
          <label className="flex flex-col gap-1.5 text-sm font-medium">
            Name
            <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
          </label>
          <label className="flex flex-col gap-1.5 text-sm font-medium">
            Description
            <Textarea rows={1} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} />
          </label>
          <label className="flex flex-col gap-1.5 text-sm font-medium">
            Default classification
            <Select value={classification} onChange={(e) => setClassification(e.target.value as Classification)}>
              {CLASSIFICATIONS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </Select>
          </label>
          <Button type="submit" disabled={create.isPending || !name.trim()}>
            Create collection
          </Button>
          {error ? (
            <Alert tone="danger" className="sm:col-span-2 lg:col-span-4">
              {error}
            </Alert>
          ) : null}
        </form>
      ) : null}
      <ListState query={collections} empty="No collections yet.">
        <ul className="divide-y rounded-lg border bg-surface" data-testid="collections">
          {collections.items.map((c) => (
            <CollectionCard key={c.id} orgId={org.id} collection={c} />
          ))}
        </ul>
      </ListState>
    </div>
  );
}
