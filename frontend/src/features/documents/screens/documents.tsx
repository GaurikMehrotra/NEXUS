"use client";

import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  useReactTable,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useMemo, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Input, Select } from "@/components/ui/input";
import { ListState, formatDate } from "@/features/orgs/screens/shared";

import { useCurrentOrg } from "../../orgs/org-provider";
import {
  CLASSIFICATIONS,
  DEFAULT_FILTERS,
  useCollections,
  useDocuments,
  type DocumentFilters,
  type DocumentItem,
  type ProcessingStatus,
} from "../api";
import { ClassificationBadge, LifecycleBadge, ManagedNotReadable, StatusBadge } from "../badges";
import { UploadPanel } from "../upload-panel";

const STATUSES: ProcessingStatus[] = ["queued", "completed", "failed", "partially_processed"];
const SORTABLE = {
  title: "title",
  updated: "updated_at",
  created: "created_at",
} as const;

const column = createColumnHelper<DocumentItem>();

type Meta = { className?: string };

const columns = [
  column.accessor("title", {
    id: "title",
    header: "Title",
    cell: ({ row }) => {
      const d = row.original;
      return (
        <div className="flex min-w-0 flex-col gap-1">
          <Link href={`/documents/${d.id}`} className="truncate font-medium hover:underline">
            {d.title}
          </Link>
          <div className="flex flex-wrap items-center gap-1.5">
            {!d.access.readable && d.access.manageable ? <ManagedNotReadable /> : null}
            <LifecycleBadge value={d.lifecycle_status} />
            {d.tags.map((tag) => (
              <Badge key={tag}>{tag}</Badge>
            ))}
          </div>
        </div>
      );
    },
  }),
  column.accessor("collection_name", {
    id: "collection",
    header: "Collection",
    enableSorting: false,
    cell: (info) => info.getValue(),
    meta: { className: "hidden md:table-cell" } satisfies Meta,
  }),
  column.accessor("classification", {
    id: "classification",
    header: "Classification",
    enableSorting: false,
    cell: (info) => <ClassificationBadge value={info.getValue()} />,
    meta: { className: "hidden lg:table-cell" } satisfies Meta,
  }),
  column.display({
    id: "status",
    header: "Status",
    cell: ({ row }) => <StatusBadge version={row.original.latest_version} />,
  }),
  column.accessor("owner_name", {
    id: "owner",
    header: "Owner",
    enableSorting: false,
    cell: (info) => info.getValue(),
    meta: { className: "hidden xl:table-cell" } satisfies Meta,
  }),
  column.accessor("updated_at", {
    id: "updated",
    header: "Updated",
    cell: (info) => <span className="whitespace-nowrap">{formatDate(info.getValue())}</span>,
    meta: { className: "hidden sm:table-cell" } satisfies Meta,
  }),
];

export function DocumentsPage() {
  const org = useCurrentOrg();
  const [filters, setFilters] = useState<DocumentFilters>(DEFAULT_FILTERS);
  const deferredQuery = useDeferredValue(filters.q);
  const effective = useMemo(() => ({ ...filters, q: deferredQuery.trim() }), [filters, deferredQuery]);
  const documents = useDocuments(org.id, effective);
  const collections = useCollections(org.id, true);
  const set = (changes: Partial<DocumentFilters>) => setFilters((current) => ({ ...current, ...changes }));

  const sorting: SortingState = [
    {
      id: filters.sort === "title" ? "title" : filters.sort === "created_at" ? "created" : "updated",
      desc: filters.direction === "desc",
    },
  ];

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const data = useMemo(() => documents.items, [documents.data]);
  // TanStack Table returns unmemoizable functions; the compiler skips this component, which is fine.
  // eslint-disable-next-line react-hooks/incompatible-library
  const table = useReactTable({
    data,
    columns,
    state: { sorting },
    manualSorting: true,
    // Paging is server-side. Without this, a new `data` array each render makes the table reset
    // the page index (a state update), which re-renders, which resets again: an endless loop.
    autoResetPageIndex: false,
    enableSortingRemoval: false,
    onSortingChange: (updater) => {
      const next = typeof updater === "function" ? updater(sorting) : updater;
      const first = next[0];
      if (!first) return;
      const field =
        first.id === "title" ? SORTABLE.title : first.id === "created" ? SORTABLE.created : SORTABLE.updated;
      set({ sort: field, direction: first.desc ? "desc" : "asc" });
    },
    getCoreRowModel: getCoreRowModel(),
    getRowId: (row) => row.id,
  });

  return (
    <>
      <PageHeader
        title="Documents"
        description={`Documents in ${org.name} that you can read or manage. Content you cannot read is never listed.`}
      />
      <UploadPanel defaultCollectionId={filters.collectionId || undefined} />

      <section aria-label="Filters" className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
        <Input
          className="sm:col-span-2"
          type="search"
          placeholder="Search titles"
          aria-label="Search titles"
          value={filters.q}
          onChange={(e) => set({ q: e.target.value })}
        />
        <Select
          aria-label="Filter by collection"
          value={filters.collectionId}
          onChange={(e) => set({ collectionId: e.target.value })}
        >
          <option value="">All collections</option>
          {collections.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
              {c.archived ? " (archived)" : ""}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by classification"
          value={filters.classification}
          onChange={(e) =>
            set({
              classification: e.target.value as DocumentFilters["classification"],
            })
          }
        >
          <option value="">Any classification</option>
          {CLASSIFICATIONS.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by status"
          value={filters.status}
          onChange={(e) => set({ status: e.target.value as DocumentFilters["status"] })}
        >
          <option value="">Any status</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {s.replace("_", " ")}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Show"
          value={filters.lifecycle}
          onChange={(e) => set({ lifecycle: e.target.value as DocumentFilters["lifecycle"] })}
        >
          <option value="active">Active documents</option>
          <option value="archived">Archived documents</option>
        </Select>
      </section>

      <div className="mt-4">
        <ListState
          query={documents}
          empty={
            filters.q || filters.collectionId || filters.classification || filters.status
              ? "No documents match these filters."
              : filters.lifecycle === "archived"
                ? "No archived documents."
                : "No documents yet. Upload your first file above."
          }
        >
          <div className="overflow-x-auto rounded-lg border bg-surface" data-testid="documents-table">
            <table className="w-full text-left text-sm">
              <thead className="border-b bg-surface-muted">
                {table.getHeaderGroups().map((group) => (
                  <tr key={group.id}>
                    {group.headers.map((header) => {
                      const sortable = header.column.getCanSort();
                      const sorted = header.column.getIsSorted();
                      const meta = (header.column.columnDef.meta ?? {}) as Meta;
                      return (
                        <th
                          key={header.id}
                          scope="col"
                          aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}
                          className={`px-3 py-2 text-xs font-medium tracking-wide text-muted-foreground uppercase ${meta.className ?? ""}`}
                        >
                          {sortable ? (
                            <button
                              type="button"
                              className="inline-flex items-center gap-1 uppercase"
                              onClick={header.column.getToggleSortingHandler()}
                            >
                              {flexRender(header.column.columnDef.header, header.getContext())}
                              {sorted === "asc" ? (
                                <ArrowUp aria-hidden className="size-3" />
                              ) : sorted === "desc" ? (
                                <ArrowDown aria-hidden className="size-3" />
                              ) : (
                                <ArrowUpDown aria-hidden className="size-3 opacity-50" />
                              )}
                            </button>
                          ) : (
                            flexRender(header.column.columnDef.header, header.getContext())
                          )}
                        </th>
                      );
                    })}
                  </tr>
                ))}
              </thead>
              <tbody className="divide-y">
                {table.getRowModel().rows.map((row) => (
                  <tr key={row.id} data-testid={`document-${row.original.id}`}>
                    {row.getVisibleCells().map((cell) => {
                      const meta = (cell.column.columnDef.meta ?? {}) as Meta;
                      return (
                        <td key={cell.id} className={`px-3 py-2.5 align-middle ${meta.className ?? ""}`}>
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </ListState>
      </div>
    </>
  );
}
