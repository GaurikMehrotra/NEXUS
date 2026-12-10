"use client";

import { Bookmark } from "lucide-react";

import { Button } from "@/components/ui/button";

import { useBookmarks, useToggleBookmark } from "./api";

export function BookmarkButton({ orgId, documentId }: { orgId: string; documentId: string }) {
  const bookmarks = useBookmarks(orgId);
  const toggle = useToggleBookmark(orgId);
  const on = bookmarks.data?.some((b) => b.document_id === documentId) ?? false;
  return (
    <Button
      size="sm"
      variant="ghost"
      aria-pressed={on}
      disabled={bookmarks.isLoading || toggle.isPending}
      onClick={() => toggle.mutate({ documentId, on: !on })}
    >
      <Bookmark fill={on ? "currentColor" : "none"} aria-hidden /> {on ? "Bookmarked" : "Bookmark"}
    </Button>
  );
}
