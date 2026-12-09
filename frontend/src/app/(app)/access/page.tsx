import type { Metadata } from "next";

import { AccessPage } from "@/features/documents/screens/access";

export const metadata: Metadata = { title: "Access" };

export default function Page() {
  return <AccessPage />;
}
