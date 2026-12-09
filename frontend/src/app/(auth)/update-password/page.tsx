import type { Metadata } from "next";

import { UpdatePasswordPage } from "@/features/auth/pages/password";

export const metadata: Metadata = { title: "New password" };

export default function Page() {
  return <UpdatePasswordPage />;
}
