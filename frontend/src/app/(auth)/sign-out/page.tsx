import type { Metadata } from "next";

import { SignOutPage } from "@/features/auth/pages/sign-out";

export const metadata: Metadata = { title: "Sign out" };

export default function Page() {
  return <SignOutPage />;
}
