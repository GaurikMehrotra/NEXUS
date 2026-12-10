"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryKey,
} from "@tanstack/react-query";

import { api, call, currentAccessToken, type Schemas } from "@/lib/api/client";
import { env } from "@/lib/env";

export type OrgRole = Schemas["OrgRole"];
export type MyOrganization = Schemas["MyOrganization"];
export type Organization = Schemas["OrganizationOut"];
export type Member = Schemas["MemberOut"];
export type Invitation = Schemas["InvitationOut"];
export type CreatedInvitation = Schemas["CreatedInvitation"];
export type Department = Schemas["DepartmentOut"];
export type Group = Schemas["GroupOut"];
export type AuditEvent = Schemas["AuditEventOut"];
export type Profile = Schemas["Profile"];

export const ROLES: OrgRole[] = ["owner", "admin", "manager", "member", "viewer"];
/** Roles an invitation may grant; ownership is only ever granted to existing members. */
export const INVITABLE_ROLES: Exclude<OrgRole, "owner">[] = ["admin", "manager", "member", "viewer"];
export const ROLE_LABELS: Record<OrgRole, string> = {
  owner: "Owner",
  admin: "Admin",
  manager: "Manager",
  member: "Member",
  viewer: "Viewer",
};

const PAGE_SIZE = 50;

export const keys = {
  profile: ["me"] as const,
  myOrganizations: ["me", "organizations"] as const,
  org: (orgId: string) => ["org", orgId] as const,
  members: (orgId: string) => ["org", orgId, "members"] as const,
  invitations: (orgId: string, includeClosed: boolean) =>
    ["org", orgId, "invitations", { includeClosed }] as const,
  departments: (orgId: string) => ["org", orgId, "departments"] as const,
  groups: (orgId: string) => ["org", orgId, "groups"] as const,
  groupMembers: (orgId: string, groupId: string) => ["org", orgId, "groups", groupId, "members"] as const,
  audit: (orgId: string, filters: AuditFilters) => ["org", orgId, "audit", filters] as const,
};

interface Page<T> {
  items: T[];
  next_cursor?: string | null;
}

/** A cursor-paginated list ("Load more"). */
export function usePaged<T>(key: QueryKey, fetchPage: (cursor: string | undefined) => Promise<Page<T>>, enabled = true) {
  const query = useInfiniteQuery({
    queryKey: key,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled,
  });
  return { ...query, items: query.data?.pages.flatMap((p) => p.items) ?? [] };
}

/* --- profile and organizations ---------------------------------------------------- */

export function useProfile() {
  return useQuery({
    queryKey: keys.profile,
    queryFn: async () => (await call(api.GET("/api/v1/me"))).data,
  });
}

export function useUpdateProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: Schemas["ProfileUpdate"]) =>
      (await call(api.PATCH("/api/v1/me", { body }))).data,
    onSuccess: (profile) => queryClient.setQueryData(keys.profile, profile),
  });
}

export function useMyOrganizations() {
  return useQuery({
    queryKey: keys.myOrganizations,
    queryFn: async () => (await call(api.GET("/api/v1/me/organizations"))).data,
  });
}

export function useCreateOrganization() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: Schemas["OrganizationCreate"]) =>
      (await call(api.POST("/api/v1/orgs", { body }))).data,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.myOrganizations }),
  });
}

export function useOrganization(orgId: string) {
  return useQuery({
    queryKey: keys.org(orgId),
    queryFn: async () => {
      const { data, response } = await call(
        api.GET("/api/v1/orgs/{org_id}", { params: { path: { org_id: orgId } } }),
      );
      return { organization: data, etag: response.headers.get("etag") };
    },
  });
}

export function useRenameOrganization(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ name, etag }: { name: string; etag: string | null }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}", {
            params: { path: { org_id: orgId }, header: etag ? { "If-Match": etag } : {} },
            body: { name },
          }),
        )
      ).data,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.org(orgId), exact: true }),
        queryClient.invalidateQueries({ queryKey: keys.myOrganizations }),
      ]),
  });
}

export function useAcceptInvitation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (token: string) =>
      (await call(api.POST("/api/v1/invitations/accept", { body: { token } }))).data,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.myOrganizations }),
  });
}

/* --- members ------------------------------------------------------------------------ */

export function useMembers(orgId: string) {
  return usePaged<Member>(keys.members(orgId), async (cursor) =>
    (
      await call(
        api.GET("/api/v1/orgs/{org_id}/members", {
          params: { path: { org_id: orgId }, query: { limit: PAGE_SIZE, cursor } },
        }),
      )
    ).data,
  );
}

export function useUpdateMember(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ member, changes }: { member: Member; changes: Schemas["MemberUpdate"] }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}/members/{membership_id}", {
            params: {
              path: { org_id: orgId, membership_id: member.membership_id },
              header: member.etag ? { "If-Match": member.etag } : {},
            },
            body: changes,
          }),
        )
      ).data,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.members(orgId) }),
        queryClient.invalidateQueries({ queryKey: keys.myOrganizations }),
      ]),
  });
}

export function useRemoveMember(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (membershipId: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/members/{membership_id}", {
          params: { path: { org_id: orgId, membership_id: membershipId } },
        }),
      ),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.members(orgId) }),
        queryClient.invalidateQueries({ queryKey: keys.groups(orgId) }),
        queryClient.invalidateQueries({ queryKey: keys.myOrganizations }),
      ]),
  });
}

/* --- invitations -------------------------------------------------------------------- */

export function useInvitations(orgId: string, includeClosed: boolean) {
  return usePaged<Invitation>(keys.invitations(orgId, includeClosed), async (cursor) =>
    (
      await call(
        api.GET("/api/v1/orgs/{org_id}/invitations", {
          params: {
            path: { org_id: orgId },
            query: { limit: PAGE_SIZE, cursor, include_closed: includeClosed },
          },
        }),
      )
    ).data,
  );
}

export function useCreateInvitation(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      body,
      idempotencyKey,
    }: {
      body: Schemas["InvitationCreate"];
      idempotencyKey: string;
    }) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/invitations", {
            params: { path: { org_id: orgId }, header: { "Idempotency-Key": idempotencyKey } },
            body,
          }),
        )
      ).data,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["org", orgId, "invitations"] }),
  });
}

export function useRevokeInvitation(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (invitationId: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/invitations/{invitation_id}", {
          params: { path: { org_id: orgId, invitation_id: invitationId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["org", orgId, "invitations"] }),
  });
}

/* --- departments -------------------------------------------------------------------- */

export function useDepartments(orgId: string) {
  return usePaged<Department>(keys.departments(orgId), async (cursor) =>
    (
      await call(
        api.GET("/api/v1/orgs/{org_id}/departments", {
          params: { path: { org_id: orgId }, query: { limit: 100, cursor } },
        }),
      )
    ).data,
  );
}

function useInvalidateOrg(orgId: string, ...parts: string[]) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["org", orgId, ...parts] });
}

export function useCreateDepartment(orgId: string) {
  const invalidate = useInvalidateOrg(orgId, "departments");
  return useMutation({
    mutationFn: async (name: string) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/departments", {
            params: { path: { org_id: orgId } },
            body: { name },
          }),
        )
      ).data,
    onSettled: invalidate,
  });
}

export function useRenameDepartment(orgId: string) {
  const invalidate = useInvalidateOrg(orgId, "departments");
  return useMutation({
    mutationFn: async ({ id, name }: { id: string; name: string }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}/departments/{department_id}", {
            params: { path: { org_id: orgId, department_id: id } },
            body: { name },
          }),
        )
      ).data,
    onSettled: invalidate,
  });
}

export function useDeleteDepartment(orgId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/departments/{department_id}", {
          params: { path: { org_id: orgId, department_id: id } },
        }),
      ),
    // Members of the department lose their assignment, so members change too.
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.org(orgId) }),
  });
}

/* --- groups ------------------------------------------------------------------------- */

export function useGroups(orgId: string) {
  return usePaged<Group>(keys.groups(orgId), async (cursor) =>
    (
      await call(
        api.GET("/api/v1/orgs/{org_id}/groups", {
          params: { path: { org_id: orgId }, query: { limit: 100, cursor } },
        }),
      )
    ).data,
  );
}

export function useCreateGroup(orgId: string) {
  const invalidate = useInvalidateOrg(orgId, "groups");
  return useMutation({
    mutationFn: async (body: Schemas["GroupCreate"]) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/groups", { params: { path: { org_id: orgId } }, body }),
        )
      ).data,
    onSettled: invalidate,
  });
}

export function useUpdateGroup(orgId: string) {
  const invalidate = useInvalidateOrg(orgId, "groups");
  return useMutation({
    mutationFn: async ({ id, changes }: { id: string; changes: Schemas["GroupUpdate"] }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}/groups/{group_id}", {
            params: { path: { org_id: orgId, group_id: id } },
            body: changes,
          }),
        )
      ).data,
    onSettled: invalidate,
  });
}

export function useDeleteGroup(orgId: string) {
  const invalidate = useInvalidateOrg(orgId, "groups");
  return useMutation({
    mutationFn: async (id: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/groups/{group_id}", {
          params: { path: { org_id: orgId, group_id: id } },
        }),
      ),
    onSettled: invalidate,
  });
}

export function useGroupMembers(orgId: string, groupId: string | null) {
  return usePaged<Member>(
    keys.groupMembers(orgId, groupId ?? "none"),
    async (cursor) =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/groups/{group_id}/members", {
            params: {
              path: { org_id: orgId, group_id: groupId as string },
              query: { limit: PAGE_SIZE, cursor },
            },
          }),
        )
      ).data,
    groupId !== null,
  );
}

export function useSetGroupMember(orgId: string) {
  const invalidate = useInvalidateOrg(orgId, "groups");
  return useMutation({
    mutationFn: async ({
      groupId,
      membershipId,
      member,
    }: {
      groupId: string;
      membershipId: string;
      member: boolean;
    }) => {
      const params = { path: { org_id: orgId, group_id: groupId, membership_id: membershipId } };
      return member
        ? call(api.PUT("/api/v1/orgs/{org_id}/groups/{group_id}/members/{membership_id}", { params }))
        : call(api.DELETE("/api/v1/orgs/{org_id}/groups/{group_id}/members/{membership_id}", { params }));
    },
    onSettled: invalidate,
  });
}

/* --- audit -------------------------------------------------------------------------- */

export interface AuditFilters {
  action?: string;
  since?: string;
  until?: string;
}

export function useAuditEvents(orgId: string, filters: AuditFilters) {
  return usePaged<AuditEvent>(keys.audit(orgId, filters), async (cursor) =>
    (
      await call(
        api.GET("/api/v1/orgs/{org_id}/audit-events", {
          params: {
            path: { org_id: orgId },
            query: {
              limit: PAGE_SIZE,
              cursor,
              action: filters.action || undefined,
              since: filters.since || undefined,
              until: filters.until || undefined,
            },
          },
        }),
      )
    ).data,
  );
}

/** Download the filtered audit log as CSV (the API neutralizes spreadsheet formulas). */
export async function downloadAuditCsv(orgId: string, filters: AuditFilters): Promise<void> {
  const token = await currentAccessToken();
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(filters)) if (v) params.set(k, v);
  const response = await fetch(`${env.NEXT_PUBLIC_API_BASE_URL}/api/v1/orgs/${orgId}/audit-events/export?${params}`, {
    headers: token ? { authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) throw new Error(`The export failed (HTTP ${response.status}).`);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "audit-events.csv";
  link.click();
  URL.revokeObjectURL(url);
}
