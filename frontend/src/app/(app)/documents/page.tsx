import type { Metadata } from "next";

import { DocumentsPage } from "@/features/documents/screens/documents";

export const metadata: Metadata = { title: "Documents" };

export default function Page() {
  return <DocumentsPage />;
}
