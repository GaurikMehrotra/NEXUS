"use client";

import { Trash2 } from "lucide-react";
import Link from "next/link";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { errorMessage } from "@/lib/api/client";

import { useCurrentOrg } from "../orgs/org-provider";
import { useBookmarks, useToggleBookmark } from "./api";

export function BookmarksPage() {
  const org = useCurrentOrg();
  const bookmarks = useBookmarks(org.id);
  const toggle = useToggleBookmark(org.id);
  return (
    <>
      <PageHeader
        title="Bookmarks"
        description="Documents you saved. A document you can no longer open disappears from this list."
      />
      {bookmarks.isLoading ? <Skeleton className="h-16" /> : null}
      {bookmarks.error ? <Alert tone="danger">{errorMessage(bookmarks.error)}</Alert> : null}
      {bookmarks.data?.length === 0 ? <p className="text-sm text-muted-foreground">No bookmarks yet.</p> : null}
      <ul className="flex flex-col gap-2" data-testid="bookmarks">
        {bookmarks.data?.map((b) => (
          <li key={b.id} className="flex items-center justify-between rounded-lg border bg-surface p-3">
            <Link href={`/documents/${b.document_id}`} className="font-medium text-primary hover:underline">
              {b.title}
            </Link>
            <Button
              size="icon"
              variant="ghost"
              aria-label={`Remove bookmark ${b.title}`}
              onClick={() => toggle.mutate({ documentId: b.document_id, on: false })}
            >
              <Trash2 />
            </Button>
          </li>
        ))}
      </ul>
    </>
  );
}
