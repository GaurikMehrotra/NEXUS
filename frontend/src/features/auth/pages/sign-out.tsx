"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

import { AuthCard } from "../auth-card";
import { useAuth } from "../auth-provider";

export function SignOutPage() {
  const { client } = useAuth();
  const queryClient = useQueryClient();
  const router = useRouter();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!client) return;
    let cancelled = false;
    client
      .signOut()
      .then(() => {
        queryClient.clear();
        if (!cancelled) router.replace("/sign-in");
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [client, queryClient, router]);

  return (
    <AuthCard title={failed ? "Could not sign out" : "Signing out…"}>
      {failed ? (
        <>
          <Alert tone="danger">The sign-out request failed. Check your connection and try again.</Alert>
          <Button onClick={() => window.location.reload()}>Try again</Button>
        </>
      ) : (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          Ending your session.
        </p>
      )}
    </AuthCard>
  );
}
