import type { ReactNode } from "react";

import { Card, CardContent } from "@/components/ui/card";

/** The frame shared by sign-in, sign-up and the other account pages. */
export function AuthCard({
  title,
  description,
  children,
  footer,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1.5 text-center">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
      </div>
      <Card>
        <CardContent className="flex flex-col gap-4">{children}</CardContent>
      </Card>
      {footer ? <div className="text-center text-sm text-muted-foreground">{footer}</div> : null}
    </div>
  );
}

export function DevModeNotice() {
  return (
    <p className="rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground" data-testid="dev-auth-notice">
      Development sign-in: any email address works and there is no password. The API only offers
      this outside production.
    </p>
  );
}
