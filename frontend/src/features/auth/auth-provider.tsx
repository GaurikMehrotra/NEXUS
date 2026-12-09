"use client";

import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { configureApiAuth } from "@/lib/api/client";
import { env } from "@/lib/env";
import { useBrowserValue } from "@/lib/use-browser-value";

import { getAuthClient } from "./client";
import { AUTH_FEATURES, type AuthClient, type AuthFeatures, type AuthSession } from "./types";

export type AuthState =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "signed-in"; session: AuthSession };

interface AuthContextValue {
  state: AuthState;
  /** Null until the provider has mounted in the browser. */
  client: AuthClient | null;
  features: AuthFeatures;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children, client: injected }: { children: ReactNode; client?: AuthClient }) {
  // Created in the browser only: the providers touch storage, and pages are prerendered.
  const browserClient = useBrowserValue<AuthClient | null>(getAuthClient, null);
  const client = injected ?? browserClient;
  const [state, setState] = useState<AuthState>({ status: "loading" });
  const queryClient = useQueryClient();
  const currentEmail = useRef<string | null>(null);

  useEffect(() => {
    if (!client) return;
    let active = true;
    const apply = (session: AuthSession | null) => {
      if (!active) return;
      const email = session?.email ?? null;
      // Never show one user's cached data to another (or to nobody).
      if (currentEmail.current !== null && currentEmail.current !== email) queryClient.clear();
      currentEmail.current = email;
      setState(session ? { status: "signed-in", session } : { status: "signed-out" });
    };
    configureApiAuth(
      async () => (await client.getSession())?.accessToken ?? null,
      () => {
        // The API rejected the token (expired or revoked): end the local session.
        void client.signOut().finally(() => apply(null));
      },
    );
    const unsubscribe = client.subscribe(apply);
    void client.getSession().then(apply, () => apply(null));
    return () => {
      active = false;
      unsubscribe();
    };
  }, [client, queryClient]);

  const value = useMemo(
    () => ({
      state,
      client,
      features: client?.features ?? AUTH_FEATURES[env.NEXT_PUBLIC_AUTH_MODE],
    }),
    [state, client],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}

/** The signed-in session. Only for components rendered inside <RequireAuth>. */
export function useSession(): AuthSession {
  const { state } = useAuth();
  if (state.status !== "signed-in") throw new Error("useSession requires a signed-in user");
  return state.session;
}
