import type { Metadata } from "next";

import { ResetPasswordPage } from "@/features/auth/pages/password";

export const metadata: Metadata = { title: "Reset password" };

export default function Page() {
  return <ResetPasswordPage />;
}
