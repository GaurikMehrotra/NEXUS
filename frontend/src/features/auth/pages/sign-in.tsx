"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";

import { AuthCard, DevModeNotice } from "../auth-card";
import { useAuth } from "../auth-provider";
import { safeNextPath } from "../client";
import { AuthError } from "../types";

function nextFromLocation(): string {
  return safeNextPath(new URLSearchParams(window.location.search).get("next"));
}

export function SignInPage() {
  const { state, client, features } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  // Already signed in (or just signed in): continue to where the user was going.
  useEffect(() => {
    if (state.status === "signed-in") router.replace(nextFromLocation());
  }, [state.status, router]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!client) return;
    setPending(true);
    setError(null);
    try {
      await client.signIn({ email, password });
    } catch (cause) {
      setError(cause instanceof AuthError ? cause.message : "Could not sign in. Try again.");
      setPending(false);
    }
  }

  return (
    <AuthCard
      title="Sign in to NEXUS"
      footer={
        <>
          New here?{" "}
          <Link href="/sign-up" className="font-medium text-foreground underline-offset-4 hover:underline">
            Create an account
          </Link>
        </>
      }
    >
      {features.passwords ? null : <DevModeNotice />}
      <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Sign in">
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
          <Field label="Password" htmlFor="password">
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
        ) : null}
        {error ? <Alert tone="danger">{error}</Alert> : null}
        <Button type="submit" disabled={pending || !client || state.status === "loading"}>
          {pending ? "Signing in…" : "Sign in"}
        </Button>
        {features.passwordReset ? (
          <Link
            href="/reset-password"
            className="text-center text-sm text-muted-foreground underline-offset-4 hover:underline"
          >
            Forgot your password?
          </Link>
        ) : null}
      </form>
    </AuthCard>
  );
}
