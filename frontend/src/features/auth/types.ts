/**
 * The browser side of authentication (ADR-006). An identity provider issues the
 * access token; the NEXUS API verifies it on every request and trusts only its
 * subject and email. Roles and organizations always come from the API.
 */
export interface AuthSession {
  accessToken: string;
  email: string;
  /** Epoch milliseconds, when known. */
  expiresAt: number | null;
}

export interface SignUpResult {
  /** The provider sent a confirmation email; the user must follow it before signing in. */
  verificationSent: boolean;
}

export type AuthMode = "dev" | "supabase";

/** What a provider supports. Pages for unsupported flows explain that instead of pretending. */
export interface AuthFeatures {
  passwords: boolean;
  emailVerification: boolean;
  passwordReset: boolean;
}

export const AUTH_FEATURES: Record<AuthMode, AuthFeatures> = {
  dev: { passwords: false, emailVerification: false, passwordReset: false },
  supabase: { passwords: true, emailVerification: true, passwordReset: true },
};

export interface AuthClient {
  readonly mode: AuthMode;
  readonly features: AuthFeatures;
  getSession(): Promise<AuthSession | null>;
  /** Called whenever the session changes (sign-in, sign-out, refresh). Returns an unsubscribe. */
  subscribe(listener: (session: AuthSession | null) => void): () => void;
  signIn(input: { email: string; password: string }): Promise<void>;
  signUp(input: { email: string; password: string; displayName?: string }): Promise<SignUpResult>;
  signOut(): Promise<void>;
  resendVerification(email: string): Promise<void>;
  /** Always resolves the same way whether or not the account exists (no enumeration). */
  requestPasswordReset(email: string): Promise<void>;
  /** Sets a new password for the signed-in (or password-recovery) session. */
  updatePassword(password: string): Promise<void>;
}

/** A failure the user can act on; `message` is safe to show. */
export class AuthError extends Error {
  constructor(
    message: string,
    readonly code: string = "auth_error",
  ) {
    super(message);
    this.name = "AuthError";
  }
}

export const MIN_PASSWORD_LENGTH = 10;
