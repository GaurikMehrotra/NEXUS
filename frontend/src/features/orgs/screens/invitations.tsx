"use client";

import { useRef, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/input";
import { ApiProblemError, errorMessage } from "@/lib/api/client";

import {
  INVITABLE_ROLES,
  ROLE_LABELS,
  useCreateInvitation,
  useDepartments,
  useInvitations,
  useRevokeInvitation,
  type CreatedInvitation,
} from "../api";
import { useCurrentOrg } from "../org-provider";
import { RequireAdmin } from "../require-org";
import { ListState, formatDate } from "./shared";

function InviteForm({ orgId }: { orgId: string }) {
  const create = useCreateInvitation(orgId);
  const departments = useDepartments(orgId);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<(typeof INVITABLE_ROLES)[number]>("member");
  const [department, setDepartment] = useState("");
  const [created, setCreated] = useState<CreatedInvitation | null>(null);
  const [copied, setCopied] = useState(false);
  // One key per intended invitation: a retry of the same submission cannot create two.
  const key = useRef(crypto.randomUUID());

  async function submit(event: FormEvent) {
    event.preventDefault();
    setCopied(false);
    const result = await create
      .mutateAsync({
        idempotencyKey: key.current,
        body: { email: email.trim(), role, department_id: department || null },
      })
      .catch(() => null);
    if (result) {
      setCreated(result);
      setEmail("");
      key.current = crypto.randomUUID();
    }
  }

  const error = create.error;
  const message =
    error instanceof ApiProblemError && error.status === 429
      ? "Too many invitations were sent recently. Try again later."
      : error
        ? errorMessage(error)
        : null;

  return (
    <Card className="mb-6">
      <CardHeader>
        <CardTitle>Invite someone</CardTitle>
        <CardDescription>
          They receive a single-use link, valid for a limited time, that only works for the address you enter.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-[2fr_1fr_1fr_auto] sm:items-end" aria-label="Invite">
          <Field label="Email" htmlFor="invite-email">
            <Input
              id="invite-email"
              type="email"
              required
              autoComplete="off"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          <Field label="Role" htmlFor="invite-role">
            <Select
              id="invite-role"
              value={role}
              onChange={(e) => setRole(e.target.value as typeof role)}
            >
              {INVITABLE_ROLES.map((r) => (
                <option key={r} value={r}>
                  {ROLE_LABELS[r]}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Department" htmlFor="invite-department">
            <Select id="invite-department" value={department} onChange={(e) => setDepartment(e.target.value)}>
              <option value="">None</option>
              {departments.items.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit" disabled={create.isPending || !email.trim()}>
            {create.isPending ? "Sending…" : "Create invitation"}
          </Button>
        </form>
        {message ? <Alert tone="danger">{message}</Alert> : null}
        {created?.accept_url ? (
          <Alert tone="success" data-testid="invitation-created">
            <p className="font-medium">Invitation created for {created.email}.</p>
            <p className="mt-1">
              Share this link with them. It is shown once and cannot be retrieved later; create a new
              invitation if it is lost.
            </p>
            <div className="mt-2 flex flex-col gap-2 sm:flex-row">
              <Input readOnly value={created.accept_url} aria-label="Invitation link" onFocus={(e) => e.currentTarget.select()} />
              <Button
                variant="outline"
                type="button"
                onClick={() =>
                  void navigator.clipboard.writeText(created.accept_url ?? "").then(() => setCopied(true))
                }
              >
                {copied ? "Copied" : "Copy link"}
              </Button>
            </div>
          </Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

function InvitationList({ orgId }: { orgId: string }) {
  const [showClosed, setShowClosed] = useState(false);
  const invitations = useInvitations(orgId, showClosed);
  const revoke = useRevokeInvitation(orgId);
  const tone = { pending: "accent", expired: "warning", accepted: "success", revoked: "neutral" } as const;

  return (
    <>
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <h2 className="text-sm font-semibold">{showClosed ? "All invitations" : "Pending invitations"}</h2>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
          Show accepted, revoked and expired
        </label>
      </div>
      {revoke.error ? (
        <Alert tone="danger" className="mb-3">
          {errorMessage(revoke.error)}
        </Alert>
      ) : null}
      <ListState query={invitations} empty="No invitations.">
        <Card>
          <ul className="divide-y" data-testid="invitations-list">
            {invitations.items.map((i) => (
              <li key={i.id} className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center">
                <div className="min-w-0 sm:flex-1">
                  <div className="truncate font-medium">{i.email}</div>
                  <div className="text-xs text-muted-foreground">
                    {ROLE_LABELS[i.role]} · expires {formatDate(i.expires_at)}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge tone={tone[i.status]}>{i.status}</Badge>
                  {i.status === "pending" || i.status === "expired" ? (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={revoke.isPending}
                      onClick={() => revoke.mutate(i.id)}
                      aria-label={`Revoke invitation for ${i.email}`}
                    >
                      Revoke
                    </Button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      </ListState>
    </>
  );
}

export function InvitationsPage() {
  const org = useCurrentOrg();
  return (
    <RequireAdmin>
      <PageHeader title="Invitations" description={`Invite people to ${org.name}.`} />
      <InviteForm orgId={org.id} />
      <InvitationList orgId={org.id} />
    </RequireAdmin>
  );
}
