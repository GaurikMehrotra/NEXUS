import type { Metadata } from "next";

import { SystemStatus } from "@/features/system-status/system-status";

export const metadata: Metadata = { title: "System status" };

export default function SystemStatusPage() {
  return <SystemStatus />;
}
