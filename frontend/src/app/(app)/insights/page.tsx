import type { Metadata } from "next";

import { InsightsPage } from "@/features/insights/insights";

export const metadata: Metadata = { title: "Insights" };

export default function Page() {
  return <InsightsPage />;
}
