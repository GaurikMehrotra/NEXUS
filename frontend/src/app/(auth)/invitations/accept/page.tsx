import type { Metadata } from "next";

import { AcceptInvitationPage } from "@/features/orgs/accept-invitation";

export const metadata: Metadata = { title: "Accept invitation" };

export default function Page() {
  return <AcceptInvitationPage />;
}
