import type { Metadata } from "next";

import { SearchPage } from "@/features/retrieval/search";

export const metadata: Metadata = { title: "Search" };

export default function Page() {
  return <SearchPage />;
}
