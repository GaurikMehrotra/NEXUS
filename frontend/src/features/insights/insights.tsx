"use client";

import { useState, type ReactNode } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { errorMessage } from "@/lib/api/client";

import { useCurrentOrg } from "../orgs/org-provider";
import { RequireAdmin } from "../orgs/require-org";
import { useConflicts, useFeedbackAnalytics, useFreshness, useGaps } from "./api";

function Section({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <Card className="mb-4 p-4">
      <h2 className="text-sm font-medium">{title}</h2>
      <p className="mb-3 text-xs text-muted-foreground">{hint}</p>
      {children}
    </Card>
  );
}

function State({
  query,
  empty,
  isEmpty,
  children,
}: {
  query: { isLoading: boolean; error: unknown };
  empty: string;
  isEmpty: boolean;
  children: ReactNode;
}) {
  if (query.isLoading) return <Skeleton className="h-16" />;
  if (query.error) return <Alert tone="danger">{errorMessage(query.error)}</Alert>;
  if (isEmpty) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return <>{children}</>;
}

export function InsightsPage() {
  const org = useCurrentOrg();
  const [days, setDays] = useState(30);
  const gaps = useGaps(org.id, days);
  const feedback = useFeedbackAnalytics(org.id, days);
  const conflicts = useConflicts(org.id);
  const freshness = useFreshness(org.id);
  return (
    <RequireAdmin>
      <PageHeader
        title="Insights"
        description="What people could not find, how answers were rated, conflicts that answers reported, and documents that may be out of date."
        actions={
          <Select aria-label="Time window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 30, 90].map((d) => (
              <option key={d} value={d}>
                Last {d} days
              </option>
            ))}
          </Select>
        }
      />
      <Section title="Knowledge gaps" hint={gaps.data?.note ?? "Questions that repeatedly went unanswered."}>
        <State query={gaps} isEmpty={gaps.data?.gaps.length === 0} empty="No repeated unanswered questions.">
          <ul className="flex flex-col gap-1 text-sm" data-testid="gaps">
            {gaps.data?.gaps.map((g) => (
              <li key={g.question}>
                “{g.question}” — asked {g.times}× by {g.users} people
              </li>
            ))}
          </ul>
        </State>
      </Section>
      <Section title="Answer feedback" hint="Counts only. Written comments are never aggregated here.">
        <State query={feedback} isEmpty={feedback.data?.rows.length === 0} empty="No feedback yet.">
          <p className="mb-2 text-sm" data-testid="feedback-totals">
            {feedback.data?.helpful} helpful · {feedback.data?.not_helpful} not helpful
          </p>
          <ul className="flex flex-col gap-1 text-sm">
            {feedback.data?.rows.map((r) => (
              <li key={`${r.rating}-${r.category}-${r.answer_mode}`}>
                {r.count}× {r.rating === "up" ? "helpful" : "not helpful"} ({r.category.replaceAll("_", " ")},{" "}
                {r.answer_mode.replaceAll("_", " ")})
              </li>
            ))}
          </ul>
        </State>
      </Section>
      <Section
        title="Conflicts reported in answers"
        hint="Labelled “detected”: a model flagged disagreement between sources; it is not proven. Shown only when you can read every source it cites."
      >
        <State query={conflicts} isEmpty={conflicts.data?.conflicts.length === 0} empty="No conflicts to show.">
          <ul className="flex flex-col gap-2 text-sm" data-testid="conflicts">
            {conflicts.data?.conflicts.map((c, i) => (
              <li key={i}>
                <Badge tone="warning">Conflict {c.label}</Badge> {c.summary}{" "}
                <span className="text-muted-foreground">({c.documents.join(", ")})</span>
              </li>
            ))}
          </ul>
          {conflicts.data && conflicts.data.hidden > 0 ? (
            <p className="mt-2 text-xs text-muted-foreground">
              {conflicts.data.hidden} more cite documents you cannot read, so they are not shown.
            </p>
          ) : null}
        </State>
      </Section>
      <Section title="Freshness" hint="Documents that are old, failed processing, or need reindexing.">
        <State query={freshness} isEmpty={freshness.data?.length === 0} empty="Everything looks current.">
          <ul className="flex flex-col gap-1 text-sm" data-testid="freshness">
            {freshness.data?.map((f) => (
              <li key={f.document_id}>
                {f.title} — {f.reason} (v{f.version_no})
              </li>
            ))}
          </ul>
        </State>
      </Section>
    </RequireAdmin>
  );
}
