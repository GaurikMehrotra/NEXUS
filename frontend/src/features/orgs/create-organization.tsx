"use client";

import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { ApiProblemError, errorMessage } from "@/lib/api/client";

import { useCreateOrganization } from "./api";

/** Mirrors the API's rule: 3-40 lowercase letters and digits, single hyphens between them. */
export const SLUG_PATTERN = /^[a-z0-9](-?[a-z0-9]){2,39}$/;

export function slugify(name: string): string {
  return name
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
}

export function CreateOrganizationForm({ onCreated }: { onCreated: (orgId: string) => void }) {
  const create = useCreateOrganization();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const effectiveSlug = slugEdited ? slug : slugify(name);
  const slugValid = SLUG_PATTERN.test(effectiveSlug);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || !slugValid) return;
    const created = await create.mutateAsync({ name: name.trim(), slug: effectiveSlug }).catch(() => null);
    if (created) onCreated(created.id);
  }

  const slugTaken = create.error instanceof ApiProblemError && create.error.type === "slug-taken";

  return (
    <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
      <Field label="Organization name" htmlFor="org-name">
        <Input
          id="org-name"
          value={name}
          maxLength={120}
          required
          autoComplete="organization"
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <Field
        label="URL name"
        htmlFor="org-slug"
        hint="3–40 lowercase letters, digits and single hyphens. It cannot be changed later."
      >
        <Input
          id="org-slug"
          value={effectiveSlug}
          maxLength={40}
          required
          aria-invalid={(effectiveSlug !== "" && !slugValid) || slugTaken}
          aria-describedby="org-slug-hint"
          onChange={(e) => {
            setSlugEdited(true);
            setSlug(e.target.value.toLowerCase());
          }}
        />
      </Field>
      {create.error ? <Alert tone="danger">{errorMessage(create.error)}</Alert> : null}
      <Button type="submit" disabled={create.isPending || !name.trim() || !slugValid}>
        {create.isPending ? "Creating…" : "Create organization"}
      </Button>
    </form>
  );
}
