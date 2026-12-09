"use client";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { Skeleton } from "@/components/ui/skeleton";

import { useAuth } from "./auth-provider";

function currentPath() {
  const { pathname, search, hash } = window.location;
  return `${pathname}${search}${hash}`;
}

/** Sends signed-out visitors to sign-in, returning them here afterwards. */
export function signInUrl(next: string = currentPath()) {
  return next === "/" ? "/sign-in" : `/sign-in?next=${encodeURIComponent(next)}`;
}

/**
 * Renders children only for a signed-in user. This is a convenience, not a
 * security boundary: the API authorizes every request on its own.
 */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (state.status === "signed-out") router.replace(signInUrl());
  }, [state.status, router]);

  if (state.status !== "signed-in") {
    return (
      <div className="flex min-h-dvh items-center justify-center" aria-busy="true" data-testid="auth-loading">
        <span className="sr-only">Checking your session…</span>
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }
  return <>{children}</>;
}
