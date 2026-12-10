import type { Metadata } from "next";

import { BookmarksPage } from "@/features/insights/bookmarks";

export const metadata: Metadata = { title: "Bookmarks" };

export default function Page() {
  return <BookmarksPage />;
}
