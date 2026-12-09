import type { Metadata } from "next";

import { InvitationsPage } from "@/features/orgs/screens/invitations";

export const metadata: Metadata = { title: "Invitations" };

export default function Page() {
  return <InvitationsPage />;
}
