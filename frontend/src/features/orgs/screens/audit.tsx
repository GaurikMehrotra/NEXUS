"use client";

import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/input";

import { useAuditEvents } from "../api";
import { useCurrentOrg } from "../org-provider";
import { RequireAdmin } from "../require-org";
import { ListState, formatDate, tableClass, tdClass, thClass } from "./shared";

const FILTERS = [
  { label: "All events", value: "" },
  { label: "Members", value: "membership." },
  { label: "Invitations", value: "invitation." },
  { label: "Organization", value: "organization." },
  { label: "Departments", value: "department." },
  { label: "Groups", value: "group." },
  { label: "Sign-ins", value: "auth." },
];

export function AuditPage() {
  const org = useCurrentOrg();
  const [action, setAction] = useState("");
  const events = useAuditEvents(org.id, { action });

  return (
    <RequireAdmin>
      <PageHeader
        title="Audit log"
        description="Who did what in this organization, newest first. Entries cannot be changed or deleted."
        actions={
          <Select aria-label="Filter events" value={action} onChange={(e) => setAction(e.target.value)}>
            {FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </Select>
        }
      />
      <ListState query={events} empty="No events match.">
        <Card className="relative overflow-x-auto">
          <table className={tableClass} data-testid="audit-table">
            <thead>
              <tr className="border-b">
                <th className={thClass}>When</th>
                <th className={thClass}>Who</th>
                <th className={thClass}>Event</th>
                <th className={thClass}>Request</th>
              </tr>
            </thead>
            <tbody>
              {events.items.map((e) => (
                <tr key={e.id} className="border-b last:border-0">
                  <td className={tdClass}>{formatDate(e.created_at)}</td>
                  <td className={tdClass}>{e.actor_display_name ?? "System"}</td>
                  <td className={`${tdClass} font-mono text-xs`}>{e.action}</td>
                  <td className={`${tdClass} font-mono text-xs text-muted-foreground`}>{e.request_id ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </ListState>
    </RequireAdmin>
  );
}
