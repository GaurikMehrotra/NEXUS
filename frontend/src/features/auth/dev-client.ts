import { api, ApiResponseError, call } from "@/lib/api/client";

import { AUTH_FEATURES, AuthError, type AuthClient, type AuthSession } from "./types";

const STORAGE_KEY = "nexus.dev-session";

/**
 * Development sign-in: the API (only in NEXUS_ENV=development/test with
 * NEXUS_AUTH_MODE=dev) signs a short-lived token for any email address. There are
 * no passwords, verification emails or resets in this mode. The session lives in
 * sessionStorage, so it ends with the tab.
 */
export function createDevAuthClient(storage: Storage = window.sessionStorage): AuthClient {
  const listeners = new Set<(session: AuthSession | null) => void>();

  function read(): AuthSession | null {
    const raw = storage.getItem(STORAGE_KEY);
    if (!raw) return null;
    try {
      const session = JSON.parse(raw) as AuthSession;
      if (typeof session.accessToken !== "string" || typeof session.email !== "string") return null;
      if (session.expiresAt !== null && session.expiresAt <= Date.now()) {
        storage.removeItem(STORAGE_KEY);
        return null;
      }
      return session;
    } catch {
      storage.removeItem(STORAGE_KEY);
      return null;
    }
  }

  function write(session: AuthSession | null) {
    if (session) storage.setItem(STORAGE_KEY, JSON.stringify(session));
    else storage.removeItem(STORAGE_KEY);
    for (const listener of listeners) listener(session);
  }

  async function issue(email: string, displayName?: string) {
    const { data } = await call(
      api.POST("/api/v1/auth/dev/token", {
        body: { email: email.trim().toLowerCase(), display_name: displayName || null, email_verified: true },
      }),
    ).catch((error: unknown) => {
      throw new AuthError(
        error instanceof ApiResponseError && error.status === 404
          ? "Development sign-in is not enabled on this API."
          : "Could not sign in. Check the email address and try again.",
      );
    });
    write({
      accessToken: data.access_token,
      email: email.trim().toLowerCase(),
      expiresAt: Date.now() + data.expires_in * 1000,
    });
  }

  return {
    mode: "dev",
    features: AUTH_FEATURES.dev,
    async getSession() {
      return read();
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    async signIn({ email }) {
      await issue(email);
    },
    async signUp({ email, displayName }) {
      await issue(email, displayName);
      return { verificationSent: false };
    },
    async signOut() {
      write(null);
    },
    async resendVerification() {
      throw new AuthError("Development sign-in has no verification emails.", "unsupported");
    },
    async requestPasswordReset() {
      throw new AuthError("Development sign-in has no passwords.", "unsupported");
    },
    async updatePassword() {
      throw new AuthError("Development sign-in has no passwords.", "unsupported");
    },
  };
}
