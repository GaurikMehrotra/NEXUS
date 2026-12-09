"use client";

import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";

import {
  useCreateGroup,
  useDeleteGroup,
  useGroupMembers,
  useGroups,
  useMembers,
  useSetGroupMember,
  type Group,
} from "../api";
import { useCurrentOrg } from "../org-provider";
import { RequireAdmin } from "../require-org";
import { ListState } from "./shared";

function GroupDetail({ orgId, group, onDeleted }: { orgId: string; group: Group; onDeleted: () => void }) {
  const members = useGroupMembers(orgId, group.id);
  const everyone = useMembers(orgId);
  const setMember = useSetGroupMember(orgId);
  const remove = useDeleteGroup(orgId);
  const [toAdd, setToAdd] = useState("");
  const inGroup = new Set(members.items.map((m) => m.membership_id));
  const candidates = everyone.items.filter((m) => m.status === "active" && !inGroup.has(m.membership_id));
  const error = setMember.error ?? remove.error;

  return (
    <Card data-testid="group-detail">
      <CardHeader>
        <CardTitle>{group.name}</CardTitle>
        <CardDescription>{group.description || "No description."}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ListState query={members} empty="No members in this group yet.">
          <ul className="divide-y rounded-lg border">
            {members.items.map((m) => (
              <li key={m.membership_id} className="flex items-center justify-between px-3 py-2 text-sm">
                <span>{m.display_name}</span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={setMember.isPending}
                  aria-label={`Remove ${m.display_name} from ${group.name}`}
                  onClick={() => setMember.mutate({ groupId: group.id, membershipId: m.membership_id, member: false })}
                >
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        </ListState>
        <form
          className="flex gap-2"
          aria-label="Add member to group"
          onSubmit={(e) => {
            e.preventDefault();
            if (!toAdd) return;
            setMember.mutate({ groupId: group.id, membershipId: toAdd, member: true }, { onSuccess: () => setToAdd("") });
          }}
        >
          <Select aria-label="Member to add" value={toAdd} onChange={(e) => setToAdd(e.target.value)}>
            <option value="">Choose a member…</option>
            {candidates.map((m) => (
              <option key={m.membership_id} value={m.membership_id}>
                {m.display_name} {m.email ? `(${m.email})` : ""}
              </option>
            ))}
          </Select>
          <Button type="submit" disabled={!toAdd || setMember.isPending}>
            Add
          </Button>
        </form>
        {error ? <Alert tone="danger">{errorMessage(error)}</Alert> : null}
        <Button
          variant="outline"
          className="self-start"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(`Delete the group ${group.name}? Access granted through it will be removed.`)) {
              remove.mutate(group.id, { onSuccess: onDeleted });
            }
          }}
        >
          Delete group
        </Button>
      </CardContent>
    </Card>
  );
}

export function GroupsPage() {
  const org = useCurrentOrg();
  const groups = useGroups(org.id);
  const create = useCreateGroup(org.id);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = groups.items.find((g) => g.id === selectedId) ?? null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    const created = await create.mutateAsync({ name: name.trim(), description: description.trim() }).catch(() => null);
    if (created) {
      setName("");
      setDescription("");
      setSelectedId(created.id);
    }
  }

  return (
    <RequireAdmin>
      <PageHeader title="Groups" description="Groups give several members the same access at once." />
      <div className="grid gap-6 lg:grid-cols-[20rem_1fr]">
        <div className="flex flex-col gap-4">
          <Card>
            <CardContent>
              <form onSubmit={submit} className="flex flex-col gap-3" aria-label="New group">
                <Field label="Group name" htmlFor="group-name">
                  <Input id="group-name" value={name} maxLength={80} required onChange={(e) => setName(e.target.value)} />
                </Field>
                <Field label="Description" htmlFor="group-description">
                  <Input id="group-description" value={description} maxLength={500} onChange={(e) => setDescription(e.target.value)} />
                </Field>
                {create.error ? <Alert tone="danger">{errorMessage(create.error)}</Alert> : null}
                <Button type="submit" disabled={create.isPending || !name.trim()}>
                  Create group
                </Button>
              </form>
            </CardContent>
          </Card>
          <ListState query={groups} empty="No groups yet.">
            <Card>
              <ul data-testid="groups-list">
                {groups.items.map((g) => (
                  <li key={g.id} className="border-b last:border-0">
                    <button
                      type="button"
                      onClick={() => setSelectedId(g.id)}
                      aria-pressed={g.id === selectedId}
                      className="flex w-full items-center justify-between px-4 py-3 text-left text-sm hover:bg-surface-muted aria-pressed:bg-accent"
                    >
                      <span className="font-medium">{g.name}</span>
                      <span className="text-xs text-muted-foreground">
                        {g.member_count} {g.member_count === 1 ? "member" : "members"}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          </ListState>
        </div>
        {selected ? (
          <GroupDetail key={selected.id} orgId={org.id} group={selected} onDeleted={() => setSelectedId(null)} />
        ) : (
          <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">Select a group to manage its members.</p>
        )}
      </div>
    </RequireAdmin>
  );
}
