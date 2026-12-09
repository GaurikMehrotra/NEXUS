import type { Metadata } from "next";

import { OrganizationPage } from "@/features/orgs/screens/organization";

export const metadata: Metadata = { title: "Organization" };

export default function Page() {
  return <OrganizationPage />;
}
