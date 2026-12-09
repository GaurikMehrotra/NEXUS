import type { Metadata } from "next";

import { ProfilePage } from "@/features/orgs/screens/profile";

export const metadata: Metadata = { title: "Profile" };

export default function Page() {
  return <ProfilePage />;
}
