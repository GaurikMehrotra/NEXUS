import type { Metadata } from "next";

import { EvaluationPage } from "@/features/retrieval/evaluation";

export const metadata: Metadata = { title: "Evaluation" };

export default function Page() {
  return <EvaluationPage />;
}
