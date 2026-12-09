import type { Metadata } from "next";

import { DocumentRoute } from "@/features/documents/screens/document-route";

export const metadata: Metadata = { title: "Document" };

export default function Page() {
  return <DocumentRoute />;
}
