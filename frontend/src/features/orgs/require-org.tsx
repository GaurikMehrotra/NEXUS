"use client";

import { ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { errorMessage } from "@/lib/api/client";

import { ROLE_LABELS } from "./api";
import { CreateOrganizationForm } from "./create-organization";
import { useOrgs } from "./org-provider";

/** Renders children only when the user has an active organization; otherwise onboarding. */
export function RequireOrg({ children }: { children: ReactNode }) {
  const { current, organizations, isLoading, error, refetch, select } = useOrgs();

  if (isLoading) {
    return (
      <div className="flex flex-col gap-3" aria-busy="true">
        <Skeleton className="h-8 w-56" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }
  if (error) {
    return (
      <Alert tone="danger">
        <p>{errorMessage(error)}</p>
        <Button variant="outline" size="sm" className="mt-2" onClick={refetch}>
          Try again
        </Button>
      </Alert>
    );
  }
  if (current) return <>{children}</>;

  const suspended = organizations.filter((o) => o.status === "suspended");
  return (
    <div className="mx-auto flex max-w-lg flex-col gap-6" data-testid="no-organization">
      <div className="flex flex-col gap-1">
        <h1 className="text-2xl font-semibold tracking-tight">Create your organization</h1>
        <p className="text-sm text-muted-foreground">
          Everything in NEXUS belongs to an organization. Create one, or ask an administrator to
          invite you to theirs.
        </p>
      </div>
      {suspended.length > 0 ? (
        <Alert tone="warning">
          Your access to {suspended.map((o) => o.name).join(", ")} is suspended. An administrator of
          that organization can restore it.
        </Alert>
      ) : null}
      <Card>
        <CardContent>
          <CreateOrganizationForm onCreated={select} />
        </CardContent>
      </Card>
    </div>
  );
}

/**
 * For administration screens. Hiding a screen is a courtesy: the API refuses
 * non-admins on its own (403).
 */
export function RequireAdmin({ children }: { children: ReactNode }) {
  const { current, isAdmin } = useOrgs();
  if (isAdmin) return <>{children}</>;
  return (
    <Card data-testid="admin-required">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ShieldAlert aria-hidden="true" className="size-4" />
          Administrators only
        </CardTitle>
        <CardDescription>
          Your role in {current?.name ?? "this organization"} is{" "}
          {current ? ROLE_LABELS[current.role] : "unknown"}. Ask an owner or admin if you need this.
        </CardDescription>
      </CardHeader>
      <CardContent />
    </Card>
  );
}
