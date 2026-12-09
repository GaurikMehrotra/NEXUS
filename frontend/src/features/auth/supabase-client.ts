import { createClient, type Session, type SupabaseClient } from "@supabase/supabase-js";

import { AUTH_FEATURES, AuthError, type AuthClient, type AuthSession } from "./types";

function toSession(session: Session | null): AuthSession | null {
  if (!session?.access_token || !session.user.email) return null;
  return {
    accessToken: session.access_token,
    email: session.user.email.toLowerCase(),
    expiresAt: session.expires_at ? session.expires_at * 1000 : null,
  };
}

/** Supabase error codes mapped to messages that are safe and useful to show. */
function friendly(error: { code?: string; message: string; status?: number }): AuthError {
  switch (error.code) {
    case "invalid_credentials":
      return new AuthError("The email or password is incorrect.", error.code);
    case "email_not_confirmed":
      return new AuthError(
        "Confirm your email address first: follow the link we sent you, or request a new one.",
        error.code,
      );
    case "weak_password":
      return new AuthError("Choose a stronger password.", error.code);
    case "same_password":
      return new AuthError("The new password must differ from the current one.", error.code);
    case "over_email_send_rate_limit":
    case "over_request_rate_limit":
      return new AuthError("Too many attempts. Wait a minute and try again.", error.code);
    case "signup_disabled":
      return new AuthError("New sign-ups are disabled for this workspace.", error.code);
    case "session_not_found":
    case "refresh_token_not_found":
      return new AuthError("Your session has ended. Sign in again.", error.code);
    default:
      return new AuthError("Authentication failed. Try again.", error.code ?? "auth_error");
  }
}

/**
 * Supabase Auth (email and password) with the PKCE flow: links in verification and
 * password-reset emails carry a one-time code that this client exchanges for a
 * session when the page loads (`detectSessionInUrl`).
 */
export function createSupabaseAuthClient(
  url: string,
  publishableKey: string,
  origin: string = window.location.origin,
  client: SupabaseClient = createClient(url, publishableKey, {
    auth: {
      flowType: "pkce",
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: true,
    },
  }),
): AuthClient {
  const auth = client.auth;

  return {
    mode: "supabase",
    features: AUTH_FEATURES.supabase,
    async getSession() {
      const { data, error } = await auth.getSession();
      if (error) return null;
      return toSession(data.session);
    },
    subscribe(listener) {
      const { data } = auth.onAuthStateChange((_event, session) => listener(toSession(session)));
      return () => data.subscription.unsubscribe();
    },
    async signIn({ email, password }) {
      const { error } = await auth.signInWithPassword({ email: email.trim(), password });
      if (error) throw friendly(error);
    },
    async signUp({ email, password, displayName }) {
      const { data, error } = await auth.signUp({
        email: email.trim(),
        password,
        options: {
          emailRedirectTo: `${origin}/verify-email`,
          data: displayName ? { full_name: displayName } : undefined,
        },
      });
      if (error) throw friendly(error);
      return { verificationSent: data.session === null };
    },
    async signOut() {
      const { error } = await auth.signOut({ scope: "local" });
      if (error) throw friendly(error);
    },
    async resendVerification(email) {
      const { error } = await auth.resend({
        type: "signup",
        email: email.trim(),
        options: { emailRedirectTo: `${origin}/verify-email` },
      });
      if (error) throw friendly(error);
    },
    async requestPasswordReset(email) {
      const { error } = await auth.resetPasswordForEmail(email.trim(), {
        redirectTo: `${origin}/update-password`,
      });
      // Only rate limiting is reported; anything else would reveal whether the account exists.
      if (error && error.code?.startsWith("over_")) throw friendly(error);
    },
    async updatePassword(password) {
      const { error } = await auth.updateUser({ password });
      if (error) throw friendly(error);
    },
  };
}
