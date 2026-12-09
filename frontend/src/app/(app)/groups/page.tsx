import type { Metadata } from "next";

import { GroupsPage } from "@/features/orgs/screens/groups";

export const metadata: Metadata = { title: "Groups" };

export default function Page() {
  return <GroupsPage />;
}
