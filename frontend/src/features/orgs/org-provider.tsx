"use client";

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import { useSession } from "@/features/auth/auth-provider";
import { useBrowserValue } from "@/lib/use-browser-value";

import { useMyOrganizations, type MyOrganization } from "./api";

const STORAGE_PREFIX = "nexus.current-org:";

/** Makes `orgId` the user's current organization the next time the app shell loads. */
export function rememberOrganization(email: string, orgId: string) {
  window.localStorage.setItem(`${STORAGE_PREFIX}${email}`, orgId);
}

interface OrgContextValue {
  /** Every organization the user belongs to, including suspended memberships. */
  organizations: MyOrganization[];
  /** The organization the UI is working in, or null when the user has no active membership. */
  current: MyOrganization | null;
  select: (orgId: string) => void;
  isAdmin: boolean;
  isOwner: boolean;
  isLoading: boolean;
  error: unknown;
  refetch: () => void;
}

const OrgContext = createContext<OrgContextValue | null>(null);

/** Chooses the remembered organization if it is still an active membership, else the first one. */
export function pickCurrent(organizations: MyOrganization[], remembered: string | null): MyOrganization | null {
  const active = organizations.filter((o) => o.status === "active");
  return active.find((o) => o.id === remembered) ?? active[0] ?? null;
}

export function OrgProvider({ children }: { children: ReactNode }) {
  const session = useSession();
  const storageKey = `${STORAGE_PREFIX}${session.email}`;
  const query = useMyOrganizations();
  const stored = useBrowserValue(() => window.localStorage.getItem(storageKey), null);
  const [chosen, setChosen] = useState<string | null>(null);
  const remembered = chosen ?? stored;

  const select = useCallback(
    (orgId: string) => {
      window.localStorage.setItem(storageKey, orgId);
      setChosen(orgId);
    },
    [storageKey],
  );

  const value = useMemo<OrgContextValue>(() => {
    const organizations = query.data ?? [];
    const current = pickCurrent(organizations, remembered);
    return {
      organizations,
      current,
      select,
      isAdmin: current?.role === "owner" || current?.role === "admin",
      isOwner: current?.role === "owner",
      isLoading: query.isPending,
      error: query.error,
      refetch: () => void query.refetch(),
    };
  }, [query, remembered, select]);

  return <OrgContext.Provider value={value}>{children}</OrgContext.Provider>;
}

export function useOrgs(): OrgContextValue {
  const value = useContext(OrgContext);
  if (!value) throw new Error("useOrgs must be used inside <OrgProvider>");
  return value;
}

/** The current organization. Only for pages rendered inside <RequireOrg>. */
export function useCurrentOrg(): MyOrganization & { isAdmin: boolean; isOwner: boolean } {
  const { current, isAdmin, isOwner } = useOrgs();
  if (!current) throw new Error("useCurrentOrg requires an active organization");
  return { ...current, isAdmin, isOwner };
}
