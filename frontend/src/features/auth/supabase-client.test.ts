import type { SupabaseClient } from "@supabase/supabase-js";

import { createSupabaseAuthClient } from "./supabase-client";

const fail = (code: string) => ({ error: { code, message: "internal detail from supabase", status: 400 } });

function fakeSupabase(auth: Record<string, unknown>) {
  return { auth } as unknown as SupabaseClient;
}

const make = (auth: Record<string, unknown>) =>
  createSupabaseAuthClient("https://p.supabase.co", "key", "https://nexus.example", fakeSupabase(auth));

describe("supabase auth client", () => {
  it("maps a session to the access token and email", async () => {
    const client = make({
      getSession: async () => ({ data: { session: { access_token: "jwt", expires_at: 2000, user: { email: "Bob@Example.com" } } }, error: null }),
    });
    expect(await client.getSession()).toEqual({ accessToken: "jwt", email: "bob@example.com", expiresAt: 2_000_000 });
  });

  it("treats a session without an email as signed out", async () => {
    const client = make({ getSession: async () => ({ data: { session: { access_token: "jwt", user: {} } }, error: null }) });
    expect(await client.getSession()).toBeNull();
  });

  it("shows friendly messages, never Supabase's internals", async () => {
    const client = make({ signInWithPassword: async () => fail("invalid_credentials") });
    await expect(client.signIn({ email: "a@b.c", password: "x" })).rejects.toThrow("The email or password is incorrect.");
    const unconfirmed = make({ signInWithPassword: async () => fail("email_not_confirmed") });
    await expect(unconfirmed.signIn({ email: "a@b.c", password: "x" })).rejects.toThrow(/Confirm your email/);
    const unknown = make({ signInWithPassword: async () => fail("something_new") });
    await expect(unknown.signIn({ email: "a@b.c", password: "x" })).rejects.toThrow("Authentication failed. Try again.");
  });

  it("signs up with PKCE redirect to /verify-email and reports whether verification is pending", async () => {
    const signUp = vi.fn(async () => ({ data: { session: null }, error: null }));
    const client = make({ signUp });
    expect(await client.signUp({ email: "a@b.c", password: "long-enough-pw", displayName: "Ann" })).toEqual({ verificationSent: true });
    expect(signUp).toHaveBeenCalledWith({
      email: "a@b.c",
      password: "long-enough-pw",
      options: { emailRedirectTo: "https://nexus.example/verify-email", data: { full_name: "Ann" } },
    });
    const immediate = make({ signUp: async () => ({ data: { session: { access_token: "x" } }, error: null }) });
    expect((await immediate.signUp({ email: "a@b.c", password: "long-enough-pw" })).verificationSent).toBe(false);
  });

  it("requests password resets without revealing whether the account exists", async () => {
    const resetPasswordForEmail = vi.fn(async () => fail("user_not_found"));
    const client = make({ resetPasswordForEmail });
    await expect(client.requestPasswordReset("nobody@example.com")).resolves.toBeUndefined();
    expect(resetPasswordForEmail).toHaveBeenCalledWith("nobody@example.com", { redirectTo: "https://nexus.example/update-password" });
    const limited = make({ resetPasswordForEmail: async () => fail("over_email_send_rate_limit") });
    await expect(limited.requestPasswordReset("a@b.c")).rejects.toThrow(/Too many attempts/);
  });

  it("signs out locally and resends confirmation links", async () => {
    const signOut = vi.fn(async () => ({ error: null }));
    const resend = vi.fn(async () => ({ error: null }));
    const client = make({ signOut, resend });
    await client.signOut();
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    await client.resendVerification("a@b.c");
    expect(resend).toHaveBeenCalledWith({ type: "signup", email: "a@b.c", options: { emailRedirectTo: "https://nexus.example/verify-email" } });
  });
});
