"use client";

import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiProblemError, errorMessage } from "@/lib/api/client";

import { ROLE_LABELS, useOrganization, useRenameOrganization } from "../api";
import { useCurrentOrg } from "../org-provider";

function RenameForm({ orgId, name, etag }: { orgId: string; name: string; etag: string | null }) {
  const rename = useRenameOrganization(orgId);
  const [value, setValue] = useState(name);
  const [saved, setSaved] = useState(false);
  const stale = rename.error instanceof ApiProblemError && rename.error.status === 412;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaved(false);
    const result = await rename.mutateAsync({ name: value.trim(), etag }).catch(() => null);
    if (result) setSaved(true);
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Rename organization">
      <Field label="Organization name" htmlFor="org-rename">
        <Input id="org-rename" value={value} maxLength={120} required onChange={(e) => setValue(e.target.value)} />
      </Field>
      {stale ? (
        <Alert tone="warning">Someone else changed this organization. It was reloaded; review and save again.</Alert>
      ) : rename.error ? (
        <Alert tone="danger">{errorMessage(rename.error)}</Alert>
      ) : null}
      {saved ? <Alert tone="success">Saved.</Alert> : null}
      <Button type="submit" className="self-start" disabled={rename.isPending || !value.trim() || value.trim() === name}>
        {rename.isPending ? "Saving…" : "Save"}
      </Button>
    </form>
  );
}

export function OrganizationPage() {
  const current = useCurrentOrg();
  const org = useOrganization(current.id);
  return (
    <>
      <PageHeader title="Organization" description="Details of the organization you are working in." />
      <Card className="max-w-xl">
        <CardContent className="flex flex-col gap-4">
          <dl className="grid grid-cols-[8rem_1fr] gap-y-2 text-sm">
            <dt className="text-muted-foreground">URL name</dt>
            <dd className="font-mono">{current.slug}</dd>
            <dt className="text-muted-foreground">Your role</dt>
            <dd>{ROLE_LABELS[current.role]}</dd>
          </dl>
          {current.isAdmin ? (
            org.isPending ? (
              <Skeleton className="h-20 w-full" />
            ) : org.error ? (
              <Alert tone="danger">{errorMessage(org.error)}</Alert>
            ) : (
              <RenameForm
                orgId={current.id}
                name={org.data.organization.name}
                etag={org.data.etag}
              />
            )
          ) : (
            <p className="text-sm">
              <span className="text-muted-foreground">Name: </span>
              {current.name}
            </p>
          )}
        </CardContent>
      </Card>
    </>
  );
}
