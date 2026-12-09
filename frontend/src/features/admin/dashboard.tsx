"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api, call, errorMessage } from "@/lib/api/client";

import { useCurrentOrg } from "../orgs/org-provider";
import { RequireAdmin } from "../orgs/require-org";

const WINDOWS = [1, 7, 30, 90] as const;

export function formatMetric(value: number | null, unit: string): string {
  if (value === null) return "—";
  if (unit === "bytes") {
    const units = ["B", "KB", "MB", "GB", "TB"];
    let v = value;
    let i = 0;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i += 1;
    }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }
  if (unit === "usd") return `$${value.toFixed(4)}`;
  if (unit === "ms") return `${Math.round(value)} ms`;
  return Math.round(value).toLocaleString();
}

export function DashboardPage() {
  const org = useCurrentOrg();
  const [days, setDays] = useState<(typeof WINDOWS)[number]>(7);
  const dashboard = useQuery({
    queryKey: ["org", org.id, "dashboard", days],
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/dashboard", { params: { path: { org_id: org.id }, query: { days } } }),
        )
      ).data,
  });
  const data = dashboard.data;
  return (
    <RequireAdmin>
      <PageHeader
        title="Dashboard"
        description="Real counts from this organization's own records. Each figure shows the exact query behind it."
        actions={
          <Select
            aria-label="Time window"
            value={days}
            onChange={(e) => setDays(Number(e.target.value) as typeof days)}
          >
            {WINDOWS.map((w) => (
              <option key={w} value={w}>
                Last {w} {w === 1 ? "day" : "days"}
              </option>
            ))}
          </Select>
        }
      />
      {dashboard.isLoading ? <Skeleton className="h-40" /> : null}
      {dashboard.error ? <Alert tone="danger">{errorMessage(dashboard.error)}</Alert> : null}
      {data ? (
        <>
          <section aria-label="Documents by processing status" className="mb-4">
            <Card className="p-4">
              <h2 className="mb-2 text-sm font-medium">Documents by processing status</h2>
              {Object.keys(data.documents_by_status.counts).length === 0 ? (
                <p className="text-sm text-muted-foreground">No documents yet.</p>
              ) : (
                <ul className="flex flex-wrap gap-4" data-testid="documents-by-status">
                  {Object.entries(data.documents_by_status.counts).map(([status, n]) => (
                    <li key={status} className="text-sm">
                      <span className="text-2xl font-semibold">{n}</span> {status.replaceAll("_", " ")}
                    </li>
                  ))}
                </ul>
              )}
              <QueryDetails sql={data.documents_by_status.query} />
            </Card>
          </section>
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" data-testid="metrics">
            {data.metrics.map((m) => (
              <li key={m.key}>
                <Card className="h-full p-4">
                  <p className="text-sm text-muted-foreground">{m.label}</p>
                  <p className="text-2xl font-semibold" data-testid={`metric-${m.key}`}>
                    {formatMetric(m.value, m.unit)}
                  </p>
                  <QueryDetails sql={m.query} />
                </Card>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </RequireAdmin>
  );
}

function QueryDetails({ sql }: { sql: string }) {
  return (
    <details className="mt-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer">How is this counted?</summary>
      <pre className="mt-1 whitespace-pre-wrap font-mono">{sql}</pre>
    </details>
  );
}
