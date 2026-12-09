import type { Metadata } from "next";

import { CollectionsPage } from "@/features/documents/screens/collections";

export const metadata: Metadata = { title: "Collections" };

export default function Page() {
  return <CollectionsPage />;
}
