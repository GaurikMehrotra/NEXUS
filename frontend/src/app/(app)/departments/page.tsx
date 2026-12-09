import type { Metadata } from "next";

import { DepartmentsPage } from "@/features/orgs/screens/departments";

export const metadata: Metadata = { title: "Departments" };

export default function Page() {
  return <DepartmentsPage />;
}
