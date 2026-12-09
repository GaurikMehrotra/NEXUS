"use client";

import { Trash2 } from "lucide-react";
import { useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";

import { ROLE_LABELS, ROLES, useDepartments, useGroups, useMembers, type OrgRole } from "../orgs/api";
import { formatDate } from "../orgs/screens/shared";
import {
  useAcl,
  useAddGrant,
  useRevokeGrant,
  type AclScope,
  type Grant,
  type GrantCreate,
  type PermissionName,
} from "./api";

const PERMISSIONS: PermissionName[] = ["read", "contribute", "manage"];
const PERMISSION_HELP: Record<PermissionName, string> = {
  read: "See the content (chunks, previews, downloads, citations)",
  contribute: "Upload documents or new versions",
  manage: "Edit metadata and ACLs, archive or delete. Does not include reading.",
};

type PrincipalKind = GrantCreate["principal_type"];

function describePrincipal(grant: Grant): string {
  const kind =
    grant.principal_type === "role" ? "Role" : grant.principal_type[0]!.toUpperCase() + grant.principal_type.slice(1);
  return `${kind}: ${grant.principal_name ?? "(removed)"}`;
}

function GrantRow({ grant, onRevoke, busy }: { grant: Grant; onRevoke?: () => void; busy?: boolean }) {
  return (
    <li className="flex flex-wrap items-center gap-2 p-3 text-sm" data-testid={`grant-${grant.id}`}>
      <span className="min-w-0 flex-1 truncate font-medium">{describePrincipal(grant)}</span>
      <Badge tone={grant.effect === "deny" ? "danger" : "success"}>{grant.effect === "deny" ? "Deny" : "Allow"}</Badge>
      <Badge>{grant.permission}</Badge>
      {grant.scope === "collection" ? <Badge tone="accent">via collection</Badge> : null}
      {grant.revoked_at ? (
        <span className="text-xs text-muted-foreground">Revoked {formatDate(grant.revoked_at)}</span>
      ) : onRevoke ? (
        <Button
          variant="outline"
          size="sm"
          onClick={onRevoke}
          disabled={busy}
          aria-label={`Revoke ${describePrincipal(grant)} ${grant.permission}`}
        >
          <Trash2 aria-hidden /> Revoke
        </Button>
      ) : null}
    </li>
  );
}

/**
 * The access control list of one document or collection: who is allowed or denied what.
 * Deny always wins. The API refuses changes that would give *you* read access you do not
 * have (use an elevation for that) and permissions for viewers beyond read.
 */
export function AclEditor({ orgId, scope }: { orgId: string; scope: AclScope }) {
  const acl = useAcl(orgId, scope);
  const add = useAddGrant(orgId, scope);
  const revoke = useRevokeGrant(orgId, scope);
  const members = useMembers(orgId);
  const groups = useGroups(orgId);
  const departments = useDepartments(orgId);
  const [kind, setKind] = useState<PrincipalKind>("user");
  const [principal, setPrincipal] = useState("");
  const [permission, setPermission] = useState<PermissionName>("read");
  const [effect, setEffect] = useState<"allow" | "deny">("allow");
  const [notice, setNotice] = useState<{
    tone: "danger" | "success";
    text: string;
  } | null>(null);

  const options: Array<{ value: string; label: string }> =
    kind === "user"
      ? members.items.filter((m) => m.status === "active").map((m) => ({ value: m.user_id, label: m.display_name }))
      : kind === "group"
        ? groups.items.map((g) => ({ value: g.id, label: g.name }))
        : kind === "department"
          ? departments.items.map((d) => ({ value: d.id, label: d.name }))
          : ROLES.map((r) => ({ value: r, label: ROLE_LABELS[r] }));
  const selected = principal || options[0]?.value || "";

  const submit = async () => {
    if (!selected) return;
    const body: GrantCreate =
      kind === "role"
        ? {
            principal_type: "role",
            principal_role: selected as OrgRole,
            permission,
            effect,
          }
        : { principal_type: kind, principal_id: selected, permission, effect };
    try {
      await add.mutateAsync(body);
      setNotice({ tone: "success", text: "Access updated." });
    } catch (error) {
      setNotice({ tone: "danger", text: errorMessage(error) });
    }
  };

  const doRevoke = async (grant: Grant) => {
    try {
      await revoke.mutateAsync(grant.id);
      setNotice({ tone: "success", text: "Grant revoked." });
    } catch (error) {
      setNotice({ tone: "danger", text: errorMessage(error) });
    }
  };

  const active = (acl.data ?? []).filter((g) => !g.revoked_at);
  const history = (acl.data ?? []).filter((g) => g.revoked_at);

  return (
    <section aria-label="Access control list" className="flex flex-col gap-4" data-testid="acl-editor">
      {notice ? <Alert tone={notice.tone}>{notice.text}</Alert> : null}
      {acl.error ? <Alert tone="danger">{errorMessage(acl.error)}</Alert> : null}
      {acl.isPending ? null : active.length === 0 ? (
        <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
          No grants. Access follows the classification and the owner.
        </p>
      ) : (
        <ul className="divide-y rounded-lg border bg-surface" data-testid="acl-active">
          {active.map((g) => (
            <GrantRow key={g.id} grant={g} onRevoke={() => void doRevoke(g)} busy={revoke.isPending} />
          ))}
        </ul>
      )}

      <form
        className="grid gap-3 rounded-lg border bg-surface p-4 sm:grid-cols-2 lg:grid-cols-5"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
        aria-label="Add a grant"
      >
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Who
          <Select
            value={kind}
            onChange={(e) => {
              setKind(e.target.value as PrincipalKind);
              setPrincipal("");
            }}
            aria-label="Principal type"
          >
            <option value="user">A person</option>
            <option value="group">A group</option>
            <option value="department">A department</option>
            <option value="role">Everyone with a role</option>
          </Select>
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Name
          <Select value={selected} onChange={(e) => setPrincipal(e.target.value)} aria-label="Principal">
            {options.length === 0 ? <option value="">None available</option> : null}
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Permission
          <Select
            value={permission}
            onChange={(e) => setPermission(e.target.value as PermissionName)}
            aria-label="Permission"
            title={PERMISSION_HELP[permission]}
          >
            {PERMISSIONS.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Effect
          <Select value={effect} onChange={(e) => setEffect(e.target.value as "allow" | "deny")} aria-label="Effect">
            <option value="allow">Allow</option>
            <option value="deny">Deny (overrides allows)</option>
          </Select>
        </label>
        <div className="flex items-end">
          <Button type="submit" disabled={add.isPending || !selected} className="w-full">
            Add grant
          </Button>
        </div>
        <p className="text-xs text-muted-foreground sm:col-span-2 lg:col-span-5">{PERMISSION_HELP[permission]}.</p>
      </form>

      {history.length > 0 ? (
        <details className="rounded-lg border bg-surface">
          <summary className="cursor-pointer px-4 py-2 text-sm font-medium">
            Revocation history ({history.length})
          </summary>
          <ul className="divide-y border-t" data-testid="acl-history">
            {history.map((g) => (
              <GrantRow key={g.id} grant={g} />
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
