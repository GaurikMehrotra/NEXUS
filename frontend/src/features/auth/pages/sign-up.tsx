"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";

import { AuthCard, DevModeNotice } from "../auth-card";
import { useAuth } from "../auth-provider";
import { AuthError, MIN_PASSWORD_LENGTH } from "../types";
import { ResendVerification } from "./verify-email";

export function SignUpPage() {
  const { state, client, features } = useAuth();
  const router = useRouter();
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);

  useEffect(() => {
    if (state.status === "signed-in") router.replace("/");
  }, [state.status, router]);

  const passwordProblem = !features.passwords
    ? null
    : password.length > 0 && password.length < MIN_PASSWORD_LENGTH
      ? `Use at least ${MIN_PASSWORD_LENGTH} characters.`
      : confirm.length > 0 && confirm !== password
        ? "The passwords do not match."
        : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!client || passwordProblem) return;
    if (features.passwords && password.length < MIN_PASSWORD_LENGTH) return;
    setPending(true);
    setError(null);
    try {
      const result = await client.signUp({ email, password, displayName: displayName.trim() || undefined });
      if (result.verificationSent) setSentTo(email.trim());
    } catch (cause) {
      setError(cause instanceof AuthError ? cause.message : "Could not create the account. Try again.");
    } finally {
      setPending(false);
    }
  }

  if (sentTo) {
    return (
      <AuthCard
        title="Check your email"
        description={
          <>
            If <span className="font-medium text-foreground">{sentTo}</span> can be registered, we sent
            it a confirmation link. Follow it to finish creating your account.
          </>
        }
      >
        <ResendVerification initialEmail={sentTo} />
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Create your account"
      footer={
        <>
          Already have an account?{" "}
          <Link href="/sign-in" className="font-medium text-foreground underline-offset-4 hover:underline">
            Sign in
          </Link>
        </>
      }
    >
      {features.passwords ? null : <DevModeNotice />}
      <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Create account">
        <Field label="Your name" htmlFor="display-name">
          <Input
            id="display-name"
            autoComplete="name"
            maxLength={120}
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
        </Field>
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
        {features.passwords ? (
          <>
            <Field label="Password" htmlFor="password" hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}>
              <Input
                id="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={MIN_PASSWORD_LENGTH}
                aria-describedby="password-hint"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            <Field label="Confirm password" htmlFor="confirm-password">
              <Input
                id="confirm-password"
                type="password"
                autoComplete="new-password"
                required
                value={confirm}
                aria-invalid={confirm.length > 0 && confirm !== password}
                onChange={(e) => setConfirm(e.target.value)}
              />
            </Field>
          </>
        ) : null}
        {passwordProblem ? <p className="text-sm text-danger">{passwordProblem}</p> : null}
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Button type="submit" disabled={pending || !client || Boolean(passwordProblem)}>
          {pending ? "Creating account…" : "Create account"}
        </Button>
      </form>
    </AuthCard>
  );
}
