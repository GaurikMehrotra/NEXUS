"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { errorMessage } from "@/lib/api/client";
import { formatDate } from "@/features/orgs/screens/shared";

import { useCurrentOrg } from "../../orgs/org-provider";
import { ElevationRow } from "../access-panels";
import { useAccessReview, useElevations, useRevokeElevation } from "../api";

/** Elevations (exceptional, audited read access) and what has changed about *your* access. */
export function AccessPage() {
  const org = useCurrentOrg();
  const active = useElevations(org.id, "active");
  const all = useElevations(org.id, "all");
  const review = useAccessReview(org.id, true);
  const revoke = useRevokeElevation(org.id);
  const history = (all.data ?? []).filter((e) => e.state !== "active");

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Access"
        description="Owners and administrators do not read documents by default. Exceptional access is an elevation: explicit, reasoned, expiring and audited."
      />
      {active.error ? <Alert tone="danger">{errorMessage(active.error)}</Alert> : null}
      <section className="flex flex-col gap-2" aria-label="Active elevations">
        <h2 className="text-lg font-semibold">Active elevations</h2>
        {active.isPending ? <Skeleton className="h-12 w-full" /> : null}
        {active.data?.length === 0 ? (
          <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
            No active elevations.
          </p>
        ) : (
          <ul className="divide-y rounded-lg border bg-surface" data-testid="active-elevations">
            {(active.data ?? []).map((e) => (
              <ElevationRow
                key={e.id}
                elevation={e}
                busy={revoke.isPending}
                onRevoke={() => void revoke.mutateAsync(e.id)}
              />
            ))}
          </ul>
        )}
      </section>
      {history.length ? (
        <section className="flex flex-col gap-2" aria-label="Elevation history">
          <h2 className="text-lg font-semibold">History</h2>
          <ul className="divide-y rounded-lg border bg-surface" data-testid="elevation-history">
            {history.map((e) => (
              <ElevationRow key={e.id} elevation={e} />
            ))}
          </ul>
        </section>
      ) : null}
      <section className="flex flex-col gap-2" aria-label="Access review">
        <h2 className="text-lg font-semibold">Changes affecting you</h2>
        {review.error ? <Alert tone="danger">{errorMessage(review.error)}</Alert> : null}
        {review.data?.changes_affecting_you.length === 0 ? (
          <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
            Nothing has changed your access recently.
          </p>
        ) : (
          <ul className="divide-y rounded-lg border bg-surface" data-testid="access-review">
            {(review.data?.changes_affecting_you ?? []).map((e) => (
              <li key={e.id} className="flex flex-wrap justify-between gap-2 p-3 text-sm">
                <span className="font-medium">{e.action}</span>
                <span className="text-muted-foreground">{formatDate(e.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
