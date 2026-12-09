import type { Metadata } from "next";

import { MembersPage } from "@/features/orgs/screens/members";

export const metadata: Metadata = { title: "Members" };

export default function Page() {
  return <MembersPage />;
}
