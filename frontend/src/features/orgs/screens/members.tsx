"use client";

import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { ApiProblemError, errorMessage } from "@/lib/api/client";

import {
  ROLE_LABELS,
  ROLES,
  useDepartments,
  useMembers,
  useProfile,
  useRemoveMember,
  useUpdateMember,
  type Member,
  type OrgRole,
} from "../api";
import { useCurrentOrg } from "../org-provider";
import { ListState, formatDate } from "./shared";

function describeFailure(error: unknown): string {
  if (error instanceof ApiProblemError) {
    if (error.type === "last-owner") return "An organization must keep at least one active owner.";
    if (error.status === 412) return "This member changed since you loaded the list. The list was refreshed; try again.";
  }
  return errorMessage(error);
}

export function MembersPage() {
  const org = useCurrentOrg();
  const profile = useProfile();
  const members = useMembers(org.id);
  const departments = useDepartments(org.id);
  const update = useUpdateMember(org.id);
  const remove = useRemoveMember(org.id);
  const [notice, setNotice] = useState<{ tone: "danger" | "success"; text: string } | null>(null);
  const departmentName = new Map(departments.items.map((d) => [d.id, d.name]));

  const run = (action: Promise<unknown>, success: string) =>
    action
      .then(() => setNotice({ tone: "success", text: success }))
      .catch((error: unknown) => setNotice({ tone: "danger", text: describeFailure(error) }));

  const canEdit = (m: Member) => org.isAdmin && (org.isOwner || m.role !== "owner");

  return (
    <>
      <PageHeader
        title="Members"
        description={`People in ${org.name}. ${org.isAdmin ? "Role changes take effect immediately." : ""}`}
      />
      {notice ? (
        <Alert tone={notice.tone} className="mb-4">
          {notice.text}
        </Alert>
      ) : null}
      <ListState query={members} empty="No members yet.">
        <Card>
          <ul className="divide-y" data-testid="members-list">
            {members.items.map((m) => {
              const isSelf = profile.data !== undefined && m.user_id === profile.data.id;
              const editable = canEdit(m) && !isSelf;
              return (
                <li
                  key={m.membership_id}
                  className="flex flex-col gap-3 p-4 lg:flex-row lg:items-center"
                  data-testid={`member-${m.membership_id}`}
                >
                  <div className="min-w-0 lg:flex-1">
                    <div className="truncate font-medium">
                      {m.display_name}
                      {isSelf ? <span className="ml-2 text-xs font-normal text-muted-foreground">(you)</span> : null}
                    </div>
                    {m.email ? <div className="truncate text-xs text-muted-foreground">{m.email}</div> : null}
                    {m.joined_at ? (
                      <div className="text-xs text-muted-foreground">Joined {formatDate(m.joined_at)}</div>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {editable ? (
                      <Select
                        aria-label={`Role for ${m.display_name}`}
                        className="w-32"
                        value={m.role}
                        disabled={update.isPending}
                        onChange={(e) =>
                          void run(
                            update.mutateAsync({ member: m, changes: { role: e.target.value as OrgRole } }),
                            `${m.display_name} is now ${ROLE_LABELS[e.target.value as OrgRole]}.`,
                          )
                        }
                      >
                        {ROLES.filter((r) => org.isOwner || r !== "owner").map((r) => (
                          <option key={r} value={r}>
                            {ROLE_LABELS[r]}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      <Badge tone="accent">{ROLE_LABELS[m.role]}</Badge>
                    )}
                    {org.isAdmin ? (
                      canEdit(m) ? (
                        <Select
                          aria-label={`Department for ${m.display_name}`}
                          className="w-44"
                          value={m.department_id ?? ""}
                          onChange={(e) =>
                            void run(
                              update.mutateAsync({ member: m, changes: { department_id: e.target.value || null } }),
                              `Department updated for ${m.display_name}.`,
                            )
                          }
                        >
                          <option value="">No department</option>
                          {departments.items.map((d) => (
                            <option key={d.id} value={d.id}>
                              {d.name}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <span className="text-sm text-muted-foreground">
                          {(m.department_id && departmentName.get(m.department_id)) || "No department"}
                        </span>
                      )
                    ) : null}
                    {org.isAdmin && m.status ? (
                      <Badge tone={m.status === "active" ? "success" : "warning"}>{m.status}</Badge>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-2 lg:justify-end">
                    {editable ? (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          void run(
                            update.mutateAsync({
                              member: m,
                              changes: { status: m.status === "active" ? "suspended" : "active" },
                            }),
                            m.status === "active"
                              ? `${m.display_name} was suspended and can no longer access the organization.`
                              : `${m.display_name} was reactivated.`,
                          )
                        }
                      >
                        {m.status === "active" ? "Suspend" : "Reactivate"}
                      </Button>
                    ) : null}
                    {editable ? (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          if (window.confirm(`Remove ${m.display_name} from ${org.name}?`)) {
                            void run(remove.mutateAsync(m.membership_id), `${m.display_name} was removed.`);
                          }
                        }}
                      >
                        Remove
                      </Button>
                    ) : null}
                    {isSelf ? (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          if (window.confirm(`Leave ${org.name}? You will lose access immediately.`)) {
                            void run(remove.mutateAsync(m.membership_id), `You left ${org.name}.`);
                          }
                        }}
                      >
                        Leave
                      </Button>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
        </Card>
      </ListState>
    </>
  );
}
