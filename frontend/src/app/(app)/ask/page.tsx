import type { Metadata } from "next";

import { AskPage } from "@/features/answering/ask";

export const metadata: Metadata = { title: "Ask" };

export default function Page() {
  return <AskPage />;
}
