"use client";

import { Lock } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { navigation, type NavItem } from "./navigation";

const itemClass =
  "group flex h-9 items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors [&_svg]:size-4 [&_svg]:shrink-0";

function UnavailableItem({ item }: { item: NavItem }) {
  const Icon = item.icon;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        {/* Focusable so keyboard users can discover why it is unavailable. */}
        <span
          role="link"
          aria-disabled="true"
          tabIndex={0}
          data-testid={`nav-unavailable-${item.label}`}
          className={cn(itemClass, "cursor-not-allowed text-muted-foreground/70")}
        >
          <Icon aria-hidden="true" />
          <span className="flex-1">{item.label}</span>
          <span className="inline-flex items-center gap-1 rounded-full border px-1.5 text-[10px] leading-4 font-medium">
            <Lock aria-hidden="true" className="!size-2.5" />
            Phase {item.availableInPhase}
          </span>
          <span className="sr-only">(not available yet)</span>
        </span>
      </TooltipTrigger>
      <TooltipContent side="right">Not available yet. Planned for roadmap phase {item.availableInPhase}.</TooltipContent>
    </Tooltip>
  );
}

export function SidebarNav({ onNavigate, isAdmin = false }: { onNavigate?: () => void; isAdmin?: boolean }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Main" className="flex flex-col gap-6">
      {navigation.map((section) => (
        <div key={section.label} className="flex flex-col gap-1">
          <h2 className="px-2.5 pb-1 text-[11px] font-medium tracking-wider text-muted-foreground uppercase">
            {section.label}
          </h2>
          <ul className="flex flex-col gap-0.5">
            {section.items
              .filter((item) => isAdmin || !item.adminOnly)
              .map((item) => {
              if (item.availableInPhase !== null) {
                return (
                  <li key={item.label}>
                    <UnavailableItem item={item} />
                  </li>
                );
              }
              const active = pathname === item.href;
              const Icon = item.icon;
              return (
                <li key={item.label}>
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      itemClass,
                      active
                        ? "bg-accent font-medium text-accent-foreground"
                        : "text-foreground/80 hover:bg-surface-muted hover:text-foreground",
                    )}
                  >
                    <Icon aria-hidden="true" />
                    {item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}
