import type { ReactNode } from "react";

import { AppShell } from "@/components/layout/app-shell";
import { RequireAuth } from "@/features/auth/require-auth";
import { OrgProvider } from "@/features/orgs/org-provider";
import { RequireOrg } from "@/features/orgs/require-org";

/** Every page in this group requires a signed-in user with an active organization. */
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <RequireAuth>
      <OrgProvider>
        <AppShell>
          <RequireOrg>{children}</RequireOrg>
        </AppShell>
      </OrgProvider>
    </RequireAuth>
  );
}
