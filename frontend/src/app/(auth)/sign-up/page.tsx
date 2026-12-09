import type { Metadata } from "next";

import { SignUpPage } from "@/features/auth/pages/sign-up";

export const metadata: Metadata = { title: "Create account" };

export default function Page() {
  return <SignUpPage />;
}
