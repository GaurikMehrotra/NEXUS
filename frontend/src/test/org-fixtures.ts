import type { Member } from "@/features/orgs/api";

export const member = (over: Partial<Member> = {}): Member => ({
  membership_id: "m-1",
  user_id: "u-1",
  display_name: "Alice Owner",
  email: "alice@example.com",
  avatar_url: null,
  role: "owner",
  status: "active",
  department_id: null,
  joined_at: "2026-01-02T10:00:00Z",
  etag: '"e1"',
  ...over,
});

export const profile = { id: "u-1", email: "alice@example.com", display_name: "Alice Owner", avatar_url: null, email_verified: true };
