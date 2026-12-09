"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useBrowserValue } from "@/lib/use-browser-value";

import { AuthCard } from "../auth-card";
import { useAuth } from "../auth-provider";
import { AuthError } from "../types";

/** Errors from an email link arrive in the query string or the fragment. */
export function linkError(location: Pick<Location, "search" | "hash">): string | null {
  const params = new URLSearchParams(location.search);
  const fragment = new URLSearchParams(location.hash.replace(/^#/, ""));
  const description = params.get("error_description") ?? fragment.get("error_description");
  const code = params.get("error_code") ?? fragment.get("error_code");
  if (!description && !code) return null;
  if (code === "otp_expired") return "This link has expired. Request a new one below.";
  return "This link is invalid or has already been used. Request a new one below.";
}

export function ResendVerification({ initialEmail = "" }: { initialEmail?: string }) {
  const { client } = useAuth();
  const [email, setEmail] = useState(initialEmail);
  const [status, setStatus] = useState<"idle" | "pending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!client) return;
    setStatus("pending");
    setError(null);
    try {
      await client.resendVerification(email);
      setStatus("sent");
    } catch (cause) {
      setError(cause instanceof AuthError ? cause.message : "Could not send the email. Try again.");
      setStatus("idle");
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3" aria-label="Resend confirmation email">
      <Field label="Email" htmlFor="resend-email">
        <Input
          id="resend-email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </Field>
      {status === "sent" ? (
        <Alert tone="success">If that address has an unconfirmed account, a new link is on its way.</Alert>
      ) : null}
      {error ? <Alert tone="danger">{error}</Alert> : null}
      <Button type="submit" variant="outline" disabled={status === "pending" || !client}>
        {status === "pending" ? "Sending…" : "Send a new confirmation link"}
      </Button>
    </form>
  );
}

/**
 * The landing page of the confirmation email. The auth client exchanges the
 * link's one-time code for a session as the page loads.
 */
export function VerifyEmailPage() {
  const { state, features } = useAuth();
  const problem = useBrowserValue(() => linkError(window.location), null);

  if (!features.emailVerification) {
    return (
      <AuthCard title="Email verification" description="Development sign-in treats every address as verified.">
        <Button asChild>
          <Link href="/sign-in">Sign in</Link>
        </Button>
      </AuthCard>
    );
  }
  if (state.status === "loading") {
    return (
      <AuthCard title="Confirming your email…">
        <Skeleton className="h-9 w-full" />
      </AuthCard>
    );
  }
  if (state.status === "signed-in" && !problem) {
    return (
      <AuthCard title="Email confirmed" description={`You are signed in as ${state.session.email}.`}>
        <Button asChild>
          <Link href="/">Continue to NEXUS</Link>
        </Button>
      </AuthCard>
    );
  }
  return (
    <AuthCard
      title="Confirm your email"
      description="Follow the link in the email we sent you. Didn't get it? Request another one."
    >
      {problem ? <Alert tone="danger">{problem}</Alert> : null}
      <ResendVerification />
    </AuthCard>
  );
}
