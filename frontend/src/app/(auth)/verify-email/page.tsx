import type { Metadata } from "next";

import { VerifyEmailPage } from "@/features/auth/pages/verify-email";

export const metadata: Metadata = { title: "Confirm your email" };

export default function Page() {
  return <VerifyEmailPage />;
}
