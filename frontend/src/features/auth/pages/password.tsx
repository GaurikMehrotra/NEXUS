"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useBrowserValue } from "@/lib/use-browser-value";

import { AuthCard } from "../auth-card";
import { useAuth } from "../auth-provider";
import { AuthError, MIN_PASSWORD_LENGTH } from "../types";
import { linkError } from "./verify-email";

function NoPasswords() {
  return (
    <AuthCard title="Passwords" description="Development sign-in has no passwords to reset.">
      <Button asChild>
        <Link href="/sign-in">Sign in</Link>
      </Button>
    </AuthCard>
  );
}

/** Step 1: request a reset link. The response never reveals whether the account exists. */
export function ResetPasswordPage() {
  const { client, features } = useAuth();
  const [email, setEmail] = useState("");
  const [status, setStatus] = useState<"idle" | "pending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  if (!features.passwordReset) return <NoPasswords />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!client) return;
    setStatus("pending");
    setError(null);
    try {
      await client.requestPasswordReset(email);
      setStatus("sent");
    } catch (cause) {
      setError(cause instanceof AuthError ? cause.message : "Could not send the email. Try again.");
      setStatus("idle");
    }
  }

  return (
    <AuthCard
      title="Reset your password"
      description="We'll email you a link to choose a new password."
      footer={
        <Link href="/sign-in" className="font-medium text-foreground underline-offset-4 hover:underline">
          Back to sign in
        </Link>
      }
    >
      {status === "sent" ? (
        <Alert tone="success" data-testid="reset-sent">
          If an account exists for {email.trim()}, a reset link is on its way. It can be used once.
        </Alert>
      ) : (
        <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Reset password">
          <Field label="Email" htmlFor="email">
            <Input
              id="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          {error ? <Alert tone="danger">{error}</Alert> : null}
          <Button type="submit" disabled={status === "pending" || !client}>
            {status === "pending" ? "Sending…" : "Send reset link"}
          </Button>
        </form>
      )}
    </AuthCard>
  );
}

/**
 * Step 2: the reset email's link lands here; the auth client exchanges its code
 * for a short-lived recovery session, which may set a new password.
 */
export function UpdatePasswordPage() {
  const { state, client, features } = useAuth();
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const problem = useBrowserValue(() => linkError(window.location), null);
  const [pending, setPending] = useState(false);

  if (!features.passwords) return <NoPasswords />;
  if (state.status === "loading") {
    return (
      <AuthCard title="Checking your link…">
        <Skeleton className="h-9 w-full" />
      </AuthCard>
    );
  }
  if (state.status === "signed-out" || problem) {
    return (
      <AuthCard title="Link expired" description="This password link is invalid, expired or already used.">
        {problem ? <Alert tone="danger">{problem}</Alert> : null}
        <Button asChild>
          <Link href="/reset-password">Request a new link</Link>
        </Button>
      </AuthCard>
    );
  }

  const mismatch = confirm.length > 0 && confirm !== password;
  const tooShort = password.length > 0 && password.length < MIN_PASSWORD_LENGTH;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!client || mismatch || password.length < MIN_PASSWORD_LENGTH) return;
    setPending(true);
    setError(null);
    try {
      await client.updatePassword(password);
      router.replace("/");
    } catch (cause) {
      setError(cause instanceof AuthError ? cause.message : "Could not update the password. Try again.");
      setPending(false);
    }
  }

  return (
    <AuthCard title="Choose a new password" description={`For ${state.session.email}.`}>
      <form onSubmit={submit} className="flex flex-col gap-4" aria-label="New password">
        <Field label="New password" htmlFor="password" hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}>
          <Input
            id="password"
            type="password"
            autoComplete="new-password"
            required
            minLength={MIN_PASSWORD_LENGTH}
            aria-describedby="password-hint"
            aria-invalid={tooShort}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <Field label="Confirm new password" htmlFor="confirm-password">
          <Input
            id="confirm-password"
            type="password"
            autoComplete="new-password"
            required
            aria-invalid={mismatch}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
          />
        </Field>
        {mismatch ? <p className="text-sm text-danger">The passwords do not match.</p> : null}
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Button type="submit" disabled={pending || mismatch || password.length < MIN_PASSWORD_LENGTH}>
          {pending ? "Saving…" : "Save password"}
        </Button>
      </form>
    </AuthCard>
  );
}
