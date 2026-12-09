"use client";

import { useParams } from "next/navigation";

import { DocumentDetailPage } from "./document-detail";

/** Reads the document id from the URL on the client, so client-side navigation never waits on the server. */
export function DocumentRoute() {
  const params = useParams<{ documentId: string }>();
  return <DocumentDetailPage documentId={params.documentId} />;
}
