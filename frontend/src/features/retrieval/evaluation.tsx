"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { errorMessage } from "@/lib/api/client";

import { useCurrentOrg } from "../orgs/org-provider";
import { RequireAdmin } from "../orgs/require-org";
import { formatDate, tableClass, tdClass, thClass } from "../orgs/screens/shared";
import { useEvaluationRuns, useRunEvaluation, type EvaluationRun } from "./api";

type StrategyResult = Record<string, unknown> & { status: string; reason?: string };

function metric(result: StrategyResult, prefix: string): string {
  const key = Object.keys(result).find((k) => k === prefix || k.startsWith(`${prefix}@`));
  const value = key ? result[key] : undefined;
  return typeof value === "number" ? value.toFixed(3) : "–";
}

function RunTable({ run }: { run: EvaluationRun }) {
  const strategies = (run.results.strategies ?? {}) as Record<string, StrategyResult>;
  return (
    <Card className="overflow-x-auto">
      <p className="px-4 pt-3 text-sm text-muted-foreground">
        {run.dataset} · k={run.k} · {formatDate(run.created_at)}
      </p>
      <table className={tableClass} data-testid="evaluation-table">
        <thead>
          <tr>
            {["Strategy", "Recall", "Precision", "MRR", "nDCG", "Leaks", "p50 ms"].map((h) => (
              <th key={h} className={thClass}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Object.entries(strategies).map(([name, r]) => (
            <tr key={name}>
              <td className={tdClass}>{name}</td>
              {r.status === "ok" ? (
                <>
                  <td className={tdClass}>{metric(r, "recall")}</td>
                  <td className={tdClass}>{metric(r, "precision")}</td>
                  <td className={tdClass}>{metric(r, "mrr")}</td>
                  <td className={tdClass}>{metric(r, "ndcg")}</td>
                  <td className={tdClass}>{String(r.restricted_leaks)}</td>
                  <td className={tdClass}>{String(r.latency_ms_p50)}</td>
                </>
              ) : (
                <td className={tdClass} colSpan={6}>
                  Unavailable: {r.reason}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

export function EvaluationPage() {
  const org = useCurrentOrg();
  const runs = useEvaluationRuns(org.id);
  const run = useRunEvaluation(org.id);
  const error = runs.error ?? run.error;
  return (
    <RequireAdmin>
      <PageHeader
        title="Evaluation"
        description="Compares retrieval strategies on the golden question set, as you. Upload the Acme corpus (evaluation/acme) first; run as a user who may not read the restricted document."
        actions={
          <Button onClick={() => run.mutate()} disabled={run.isPending}>
            Run evaluation
          </Button>
        }
      />
      {error ? <Alert tone="danger">{errorMessage(error)}</Alert> : null}
      <div className="flex flex-col gap-4">
        {(runs.data ?? []).slice(0, 5).map((r) => (
          <RunTable key={r.id} run={r} />
        ))}
        {runs.data?.length === 0 ? <p>No runs yet.</p> : null}
      </div>
    </RequireAdmin>
  );
}
