import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";

import { TooltipProvider } from "@/components/ui/tooltip";
import { AuthProvider } from "@/features/auth/auth-provider";
import { RequireAuth } from "@/features/auth/require-auth";
import { AUTH_FEATURES, type AuthClient, type AuthSession } from "@/features/auth/types";
import type { MyOrganization } from "@/features/orgs/api";
import { OrgProvider } from "@/features/orgs/org-provider";
import { RequireOrg } from "@/features/orgs/require-org";
import { createQueryClient } from "@/lib/query-client";

import { jsonResponse } from "./fetch-mock";

export const SESSION: AuthSession = { accessToken: "test-token", email: "alice@example.com", expiresAt: null };

export function fakeAuthClient(overrides: Partial<AuthClient> = {}, session: AuthSession | null = SESSION): AuthClient {
  return {
    mode: "supabase",
    features: AUTH_FEATURES.supabase,
    getSession: async () => session,
    subscribe: () => () => {},
    signIn: async () => {},
    signUp: async () => ({ verificationSent: true }),
    signOut: async () => {},
    resendVerification: async () => {},
    requestPasswordReset: async () => {},
    updatePassword: async () => {},
    ...overrides,
  };
}

export const ORG: MyOrganization = {
  id: "11111111-1111-4111-8111-111111111111",
  membership_id: "22222222-2222-4222-8222-222222222222",
  name: "Acme",
  slug: "acme",
  role: "owner",
  status: "active",
};

export const myOrganizations = (...orgs: MyOrganization[]) => () => jsonResponse(orgs);

/** Renders inside the real providers, signed in, with the given organization active. */
export function renderApp(ui: ReactElement, client: AuthClient = fakeAuthClient()) {
  const queryClient = createQueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider client={client}>
        <TooltipProvider delayDuration={0}>
          <RequireAuth>
            <OrgProvider>
              <RequireOrg>{ui}</RequireOrg>
            </OrgProvider>
          </RequireAuth>
        </TooltipProvider>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

/** Renders only inside the auth provider (public pages). */
export function renderPublic(ui: ReactElement, client: AuthClient = fakeAuthClient({}, null)) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider client={client}>{ui}</AuthProvider>
    </QueryClientProvider>,
  );
}
