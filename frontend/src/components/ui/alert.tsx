import { CircleAlert, CircleCheck, Info } from "lucide-react";
import type * as React from "react";

import { cn } from "@/lib/utils";

const tones = {
  info: { icon: Info, className: "border-border bg-surface-muted text-foreground" },
  success: { icon: CircleCheck, className: "border-transparent bg-success-soft text-success" },
  danger: { icon: CircleAlert, className: "border-transparent bg-danger-soft text-danger" },
  warning: { icon: CircleAlert, className: "border-transparent bg-warning-soft text-warning" },
} as const;

/** An inline message. Errors are announced to screen readers as they appear. */
export function Alert({
  tone = "info",
  className,
  children,
  ...props
}: React.ComponentProps<"div"> & { tone?: keyof typeof tones }) {
  const { icon: Icon, className: toneClass } = tones[tone];
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className={cn("flex items-start gap-2 rounded-lg border px-3 py-2.5 text-sm", toneClass, className)}
      {...props}
    >
      <Icon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
