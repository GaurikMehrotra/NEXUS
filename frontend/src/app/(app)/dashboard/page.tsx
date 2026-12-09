import type { Metadata } from "next";

import { DashboardPage } from "@/features/admin/dashboard";

export const metadata: Metadata = { title: "Dashboard" };

export default function Page() {
  return <DashboardPage />;
}
