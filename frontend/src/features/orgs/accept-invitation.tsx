"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useReducer } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AuthCard } from "@/features/auth/auth-card";
import { useAuth } from "@/features/auth/auth-provider";
import { signInUrl } from "@/features/auth/require-auth";
import { ApiProblemError, errorMessage } from "@/lib/api/client";
import { useBrowserValue } from "@/lib/use-browser-value";

import { ROLE_LABELS, useAcceptInvitation } from "./api";
import { rememberOrganization } from "./org-provider";

const PENDING_KEY = "nexus.pending-invitation";
const TOKEN_PATTERN = /^[A-Za-z0-9_-]{43}$/;

/**
 * The token arrives in the URL fragment (never sent to any server by the browser).
 * It is moved to sessionStorage and removed from the address bar at once, so it does
 * not linger in history, and survives a detour through sign-in in this tab.
 */
export function takeInvitationToken(): string | null {
  const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const fromUrl = fragment.get("token");
  if (fromUrl) {
    window.history.replaceState(null, "", window.location.pathname);
    if (TOKEN_PATTERN.test(fromUrl)) window.sessionStorage.setItem(PENDING_KEY, fromUrl);
    else window.sessionStorage.removeItem(PENDING_KEY);
  }
  return window.sessionStorage.getItem(PENDING_KEY);
}

const FAILURES: Record<string, { title: string; body: string }> = {
  "invitation-not-found": {
    title: "Invitation not found",
    body: "This invitation link is not valid. Check that you copied all of it, or ask for a new one.",
  },
  "invitation-expired": {
    title: "Invitation expired",
    body: "Invitations are valid for a limited time. Ask an administrator to send a new one.",
  },
  "invitation-revoked": {
    title: "Invitation revoked",
    body: "An administrator withdrew this invitation.",
  },
  "invitation-used": {
    title: "Invitation already used",
    body: "Each invitation can be accepted once.",
  },
  "already-member": {
    title: "Already a member",
    body: "You already belong to this organization.",
  },
  "email-not-verified": {
    title: "Confirm your email first",
    body: "Invitations can only be accepted from an account with a confirmed email address.",
  },
};

const FINAL_FAILURES = new Set([
  "invitation-not-found",
  "invitation-expired",
  "invitation-revoked",
  "invitation-used",
  "already-member",
]);

export function AcceptInvitationPage() {
  const { state } = useAuth();
  const router = useRouter();
  const accept = useAcceptInvitation();
  // undefined while prerendering/hydrating; takeInvitationToken is idempotent.
  const token = useBrowserValue<string | null | undefined>(takeInvitationToken, undefined);
  const { reset } = accept;
  const [, refresh] = useReducer((n: number) => n + 1, 0);

  // Opening another invitation link in this same tab only changes the fragment, so the page
  // is not reloaded: pick the new token up and forget the previous attempt's result.
  useEffect(() => {
    const onHashChange = () => {
      if (!window.location.hash.includes("token=")) return;
      takeInvitationToken();
      reset();
      refresh();
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [reset]);

  useEffect(() => {
    if (state.status === "signed-out" && token) router.replace(signInUrl("/invitations/accept"));
  }, [state.status, token, router]);

  if (token === undefined || state.status === "loading" || (state.status === "signed-out" && token)) {
    return (
      <AuthCard title="Invitation">
        <Skeleton className="h-9 w-full" />
      </AuthCard>
    );
  }
  if (state.status !== "signed-in") return null;
  const email = state.session.email;

  if (accept.isSuccess) {
    const org = accept.data.organization;
    return (
      <AuthCard title={`Welcome to ${org.name}`} description={`You joined as ${ROLE_LABELS[org.role]}.`}>
        <Button
          onClick={() => {
            rememberOrganization(email, org.id);
            router.push("/members");
          }}
          data-testid="go-to-organization"
        >
          Open {org.name}
        </Button>
      </AuthCard>
    );
  }

  const error = accept.error;
  if (error instanceof ApiProblemError && error.type === "invitation-email-mismatch") {
    return (
      <AuthCard title="Wrong account" description="This invitation was sent to a different email address.">
        <Alert tone="warning">
          You are signed in as <span className="font-medium">{email}</span>. Sign out, then open the
          invitation link again while signed in with the invited address.
        </Alert>
        <Button asChild variant="outline">
          <Link href="/sign-out">Sign out</Link>
        </Button>
      </AuthCard>
    );
  }
  const failure = error instanceof ApiProblemError ? FAILURES[error.type] : undefined;
  if (failure) {
    return (
      <AuthCard title={failure.title} description={failure.body}>
        <Button asChild variant="outline">
          <Link href="/">Go to NEXUS</Link>
        </Button>
      </AuthCard>
    );
  }

  // Results above are shown even though the token was forgotten after use; only a visit
  // that never had a token lands here.
  if (!token) {
    return (
      <AuthCard title="No invitation" description="Open the invitation link you received to join an organization.">
        <Button asChild variant="outline">
          <Link href="/">Go to NEXUS</Link>
        </Button>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Join an organization"
      description={
        <>
          You were invited to an organization on NEXUS. You will join as{" "}
          <span className="font-medium text-foreground">{email}</span>.
        </>
      }
    >
      {error ? <Alert tone="danger">{errorMessage(error)}</Alert> : null}
      <Button
        onClick={() =>
          accept.mutate(token, {
            onSuccess: () => window.sessionStorage.removeItem(PENDING_KEY),
            onError: (e) => {
              // A token that can never succeed is forgotten; others may be retried.
              if (e instanceof ApiProblemError && FINAL_FAILURES.has(e.type)) {
                window.sessionStorage.removeItem(PENDING_KEY);
              }
            },
          })
        }
        disabled={accept.isPending}
        data-testid="accept-invitation"
      >
        {accept.isPending ? "Joining…" : "Accept invitation"}
      </Button>
    </AuthCard>
  );
}
