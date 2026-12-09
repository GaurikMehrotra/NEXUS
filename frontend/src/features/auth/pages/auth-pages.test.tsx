import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { routerMock } from "@/test/setup";
import { fakeAuthClient, renderPublic } from "@/test/app";
import { AUTH_FEATURES, AuthError } from "../types";

import { ResetPasswordPage, UpdatePasswordPage } from "./password";
import { SignInPage } from "./sign-in";
import { SignUpPage } from "./sign-up";
import { VerifyEmailPage, linkError } from "./verify-email";

const signedOut = (overrides = {}) => fakeAuthClient(overrides, null);

describe("SignInPage", () => {
  it("signs in with email and password", async () => {
    const signIn = vi.fn(async () => {});
    renderPublic(<SignInPage />, signedOut({ signIn }));
    await userEvent.type(await screen.findByLabelText("Email"), "a@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(signIn).toHaveBeenCalledWith({ email: "a@example.com", password: "correct horse" });
  });

  it("shows the provider's friendly error", async () => {
    const signIn = vi.fn(async () => {
      throw new AuthError("The email or password is incorrect.");
    });
    renderPublic(<SignInPage />, signedOut({ signIn }));
    await userEvent.type(await screen.findByLabelText("Email"), "a@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "nope");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The email or password is incorrect.");
  });

  it("in dev mode has no password field and says so", async () => {
    renderPublic(<SignInPage />, signedOut({ mode: "dev", features: AUTH_FEATURES.dev }));
    expect(await screen.findByTestId("dev-auth-notice")).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.queryByText("Forgot your password?")).not.toBeInTheDocument();
  });

  it("continues to a safe ?next= destination once signed in, never an external one", async () => {
    window.history.replaceState(null, "", "/sign-in?next=%2Fmembers");
    renderPublic(<SignInPage />, fakeAuthClient());
    await waitFor(() => expect(routerMock.replace).toHaveBeenCalledWith("/members"));
    routerMock.replace.mockClear();
    window.history.replaceState(null, "", "/sign-in?next=https%3A%2F%2Fevil.example");
    renderPublic(<SignInPage />, fakeAuthClient());
    await waitFor(() => expect(routerMock.replace).toHaveBeenCalledWith("/"));
    window.history.replaceState(null, "", "/");
  });
});

describe("SignUpPage", () => {
  it("validates the password before calling the provider, then asks the user to check email", async () => {
    const signUp = vi.fn(async () => ({ verificationSent: true }));
    renderPublic(<SignUpPage />, signedOut({ signUp }));
    await userEvent.type(await screen.findByLabelText("Email"), "new@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "short");
    expect(await screen.findByText(/at least 10 characters/i, { selector: "p.text-danger" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create account" })).toBeDisabled();
    await userEvent.clear(screen.getByLabelText("Password"));
    await userEvent.type(screen.getByLabelText("Password"), "long enough password");
    await userEvent.type(screen.getByLabelText("Confirm password"), "different password!");
    expect(await screen.findByText("The passwords do not match.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Confirm password"));
    await userEvent.type(screen.getByLabelText("Confirm password"), "long enough password");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(signUp).toHaveBeenCalledWith({ email: "new@example.com", password: "long enough password", displayName: undefined });
    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    // Does not reveal whether the address was already registered.
    expect(screen.getByText(/If/)).toHaveTextContent(/can be registered/);
  });
});

describe("email verification and password reset", () => {
  it("interprets error parameters from email links", () => {
    expect(linkError({ search: "", hash: "" })).toBeNull();
    expect(linkError({ search: "", hash: "#error_code=otp_expired&error_description=x" })).toMatch(/expired/);
    expect(linkError({ search: "?error_description=bad", hash: "" })).toMatch(/invalid or has already been used/);
  });

  it("asks a signed-out visitor to confirm their email and offers a resend", async () => {
    const resendVerification = vi.fn(async () => {});
    renderPublic(<VerifyEmailPage />, signedOut({ resendVerification }));
    await userEvent.type(await screen.findByLabelText("Email"), "a@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send a new confirmation link" }));
    expect(resendVerification).toHaveBeenCalledWith("a@example.com");
    expect(await screen.findByText(/a new link is on its way/)).toBeInTheDocument();
  });

  it("confirms once the link has produced a session", async () => {
    renderPublic(<VerifyEmailPage />, fakeAuthClient());
    expect(await screen.findByRole("heading", { name: "Email confirmed" })).toBeInTheDocument();
  });

  it("requests a reset with a neutral confirmation", async () => {
    const requestPasswordReset = vi.fn(async () => {});
    renderPublic(<ResetPasswordPage />, signedOut({ requestPasswordReset }));
    await userEvent.type(await screen.findByLabelText("Email"), "ghost@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByTestId("reset-sent")).toHaveTextContent("If an account exists");
  });

  it("only lets a recovery session set a new password", async () => {
    renderPublic(<UpdatePasswordPage />, signedOut());
    expect(await screen.findByRole("heading", { name: "Link expired" })).toBeInTheDocument();
  });

  it("sets a new password and returns to the app", async () => {
    const updatePassword = vi.fn(async () => {});
    renderPublic(<UpdatePasswordPage />, fakeAuthClient({ updatePassword }));
    await userEvent.type(await screen.findByLabelText("New password", { selector: "input" }), "a brand new password");
    await userEvent.type(screen.getByLabelText("Confirm new password"), "a brand new password");
    await userEvent.click(screen.getByRole("button", { name: "Save password" }));
    expect(updatePassword).toHaveBeenCalledWith("a brand new password");
    await waitFor(() => expect(routerMock.replace).toHaveBeenCalledWith("/"));
  });
});
