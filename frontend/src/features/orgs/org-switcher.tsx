"use client";

import { Building2, ChevronsUpDown, Plus } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

import { ROLE_LABELS } from "./api";
import { useOrgs } from "./org-provider";

export function OrgSwitcher() {
  const { organizations, current, select } = useOrgs();
  const active = organizations.filter((o) => o.status === "active");
  if (!current) return null;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          className="max-w-64 justify-between gap-2 px-2.5"
          data-testid="org-switcher"
          aria-label={`Organization: ${current.name}. Switch organization`}
        >
          <Building2 aria-hidden="true" className="text-muted-foreground" />
          <span className="truncate">{current.name}</span>
          <ChevronsUpDown aria-hidden="true" className="text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64">
        <DropdownMenuLabel>Organizations</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={current.id} onValueChange={select}>
          {active.map((org) => (
            <DropdownMenuRadioItem key={org.id} value={org.id} data-testid={`org-option-${org.slug}`}>
              <span className="flex-1 truncate">{org.name}</span>
              <span className="text-xs text-muted-foreground">{ROLE_LABELS[org.role]}</span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link href="/organizations/new">
            <Plus aria-hidden="true" />
            New organization
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
