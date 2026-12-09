"use client";

import { useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, Textarea } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";

import { ROLE_LABELS, useMembers } from "../orgs/api";
import { formatDate } from "../orgs/screens/shared";
import { useAccessPreview, useCreateElevation, useElevations, useRevokeElevation, type Elevation } from "./api";

/** "Why can / can't this person read it?" explained by the same SQL the checks use. */
export function PermissionPreview({ orgId, documentId }: { orgId: string; documentId: string }) {
  const members = useMembers(orgId);
  const [userId, setUserId] = useState("");
  const preview = useAccessPreview(orgId, documentId, userId);
  const data = preview.data;

  return (
    <section aria-label="Permission preview" className="flex flex-col gap-3" data-testid="permission-preview">
      <label className="flex flex-col gap-1.5 text-sm font-medium sm:max-w-sm">
        Check access for
        <Select value={userId} onChange={(e) => setUserId(e.target.value)} aria-label="Person to check">
          <option value="">Choose a person…</option>
          {members.items.map((m) => (
            <option key={m.user_id} value={m.user_id}>
              {m.display_name}
            </option>
          ))}
        </Select>
      </label>
      {preview.error ? <Alert tone="danger">{errorMessage(preview.error)}</Alert> : null}
      {data ? (
        <div className="flex flex-col gap-3 rounded-lg border bg-surface p-4 text-sm">
          <p>
            <strong>{data.display_name}</strong> · {ROLE_LABELS[data.role]}
            {data.membership_status === "suspended" ? " (suspended)" : ""}
            {data.department ? ` · ${data.department}` : ""}
            {data.groups.length ? ` · Groups: ${data.groups.join(", ")}` : ""}
          </p>
          <ul className="grid gap-2 sm:grid-cols-3">
            {(["read", "contribute", "manage"] as const).map((permission) => {
              const decision = data[permission];
              return (
                <li key={permission} className="rounded-md border p-3" data-testid={`decision-${permission}`}>
                  <div className="flex items-center justify-between">
                    <span className="font-medium capitalize">{permission}</span>
                    <Badge tone={decision.allowed ? "success" : "danger"}>
                      {decision.allowed ? "Allowed" : "Denied"}
                    </Badge>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Step {decision.step}: {decision.reason}
                    {decision.via_elevation ? " (through an elevation)" : ""}
                  </p>
                </li>
              );
            })}
          </ul>
          {data.grants.length ? (
            <div>
              <p className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">
                Grants that exist here
              </p>
              <ul className="flex flex-col gap-1">
                {data.grants.map((g) => (
                  <li key={g.id} className="flex flex-wrap items-center gap-2">
                    <span>
                      {g.principal_type}: {g.principal_name ?? "(removed)"} · {g.permission} · {g.effect}
                      {g.scope === "collection" ? " (collection)" : ""}
                    </span>
                    <Badge tone={g.applies_to_user ? "accent" : "neutral"}>
                      {g.applies_to_user ? "applies to them" : "does not apply"}
                    </Badge>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

const DURATIONS = [
  { minutes: 30, label: "30 minutes" },
  { minutes: 60, label: "1 hour" },
  { minutes: 240, label: "4 hours" },
  { minutes: 480, label: "8 hours" },
  { minutes: 1440, label: "24 hours (maximum)" },
];

function ElevationRow({ elevation, onRevoke, busy }: { elevation: Elevation; onRevoke?: () => void; busy?: boolean }) {
  return (
    <li
      className="flex flex-col gap-1 p-3 text-sm sm:flex-row sm:items-center"
      data-testid={`elevation-${elevation.id}`}
    >
      <div className="min-w-0 sm:flex-1">
        <div className="font-medium">
          {elevation.user_name} → {elevation.target_title ?? "(removed)"}
        </div>
        <div className="text-xs text-muted-foreground">
          “{elevation.reason}” · until {formatDate(elevation.expires_at)}
        </div>
      </div>
      <Badge tone={elevation.state === "active" ? "warning" : "neutral"}>{elevation.state}</Badge>
      {onRevoke && elevation.state === "active" ? (
        <Button variant="outline" size="sm" onClick={onRevoke} disabled={busy}>
          End elevation
        </Button>
      ) : null}
    </li>
  );
}

/**
 * Exceptional read access for owners and admins: explicit, reasoned, expiring and audited.
 * Admins do not read documents by default; this is the only way around that.
 */
export function ElevationRequest({
  orgId,
  target,
}: {
  orgId: string;
  target: { document_id: string } | { collection_id: string };
}) {
  const create = useCreateElevation(orgId);
  const revoke = useRevokeElevation(orgId);
  const elevations = useElevations(orgId, "active");
  const [reason, setReason] = useState("");
  const [minutes, setMinutes] = useState(60);
  const [notice, setNotice] = useState<{
    tone: "danger" | "success";
    text: string;
  } | null>(null);
  const key = "document_id" in target ? target.document_id : target.collection_id;
  const mine = (elevations.data ?? []).filter((e) => e.document_id === key || e.collection_id === key);

  return (
    <section aria-label="Access elevation" className="flex flex-col gap-3" data-testid="elevation-request">
      <p className="text-sm text-muted-foreground">
        Administrators do not read documents by default. To read this one, take an elevation: it needs a reason,
        expires, is visible to the owner and in the audit log, and an explicit deny still wins.
      </p>
      {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}
      {mine.length ? (
        <ul className="divide-y rounded-lg border bg-surface">
          {mine.map((e) => (
            <ElevationRow
              key={e.id}
              elevation={e}
              busy={revoke.isPending}
              onRevoke={() =>
                void revoke
                  .mutateAsync(e.id)
                  .then(() => setNotice({ tone: "success", text: "Elevation ended." }))
                  .catch((error: unknown) => setNotice({ tone: "danger", text: errorMessage(error) }))
              }
            />
          ))}
        </ul>
      ) : null}
      <form
        className="grid gap-3 rounded-lg border bg-surface p-4 sm:grid-cols-[1fr_12rem_auto] sm:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          void create
            .mutateAsync({
              ...target,
              reason: reason.trim(),
              duration_minutes: minutes,
            })
            .then(() => {
              setReason("");
              setNotice({
                tone: "success",
                text: "Elevation granted. Your access is audited until it ends.",
              });
            })
            .catch((error: unknown) => setNotice({ tone: "danger", text: errorMessage(error) }));
        }}
        aria-label="Request an elevation"
      >
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Reason (10–500 characters)
          <Textarea
            rows={2}
            minLength={10}
            maxLength={500}
            required
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            aria-label="Reason for the elevation"
          />
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Duration
          <Select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="Elevation duration">
            {DURATIONS.map((d) => (
              <option key={d.minutes} value={d.minutes}>
                {d.label}
              </option>
            ))}
          </Select>
        </label>
        <Button type="submit" disabled={create.isPending || reason.trim().length < 10}>
          Take elevation
        </Button>
      </form>
    </section>
  );
}

export { ElevationRow };
