"use client";

import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { errorMessage } from "@/lib/api/client";

import { useProfile, useUpdateProfile } from "../api";

function ProfileForm({ displayName, email }: { displayName: string; email: string }) {
  const update = useUpdateProfile();
  const [name, setName] = useState(displayName);
  const [saved, setSaved] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaved(false);
    const result = await update.mutateAsync({ display_name: name.trim() }).catch(() => null);
    if (result) setSaved(true);
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Profile">
      <Field label="Email" htmlFor="profile-email" hint="Your email is managed by your sign-in provider.">
        <Input id="profile-email" value={email} readOnly aria-describedby="profile-email-hint" />
      </Field>
      <Field label="Display name" htmlFor="profile-name">
        <Input id="profile-name" value={name} maxLength={120} required onChange={(e) => setName(e.target.value)} />
      </Field>
      {update.error ? <Alert tone="danger">{errorMessage(update.error)}</Alert> : null}
      {saved ? <Alert tone="success">Saved.</Alert> : null}
      <Button type="submit" className="self-start" disabled={update.isPending || !name.trim() || name.trim() === displayName}>
        {update.isPending ? "Saving…" : "Save"}
      </Button>
    </form>
  );
}

export function ProfilePage() {
  const profile = useProfile();
  return (
    <>
      <PageHeader title="Profile" />
      <Card className="max-w-xl">
        <CardContent>
          {profile.isPending ? (
            <Skeleton className="h-32 w-full" />
          ) : profile.error ? (
            <Alert tone="danger">{errorMessage(profile.error)}</Alert>
          ) : (
            <ProfileForm
              displayName={profile.data.display_name}
              email={profile.data.email}
            />
          )}
        </CardContent>
      </Card>
    </>
  );
}
