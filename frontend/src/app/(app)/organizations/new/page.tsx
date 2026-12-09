import type { Metadata } from "next";

import { NewOrganizationPage } from "@/features/orgs/screens/new-organization";

export const metadata: Metadata = { title: "New organization" };

export default function Page() {
  return <NewOrganizationPage />;
}
