# ADR-007: Private schema, database roles and Row Level Security

- Status: **Accepted** (Phase 0)
- Phase: 1 (roles, schema), 2 (policies)

## Context

Application-layer checks are the primary authorization mechanism, but a single missing `WHERE org_id = …` must not leak another tenant's data. Supabase also exposes the `public` schema through its auto-generated Data API, reachable with the public anon key.

## Decision

- All tables live in schema **`nexus`**, which is not added to Supabase's exposed schemas. Migrations `REVOKE ALL` on it from `anon`, `authenticated` and `PUBLIC`, and a test asserts this.
- Roles:
  - `nexus_migrator` — owns the schema, runs Alembic, never used by the running app.
  - `nexus_app` — used by the API; no `BYPASSRLS`, not table owner; `INSERT, SELECT` only on `audit_events`.
  - `nexus_worker` — used by background jobs; may claim jobs across organizations, then sets `app.org_id` per job before touching tenant data.
- Every request/job transaction runs `SET LOCAL app.user_id = …` and `SET LOCAL app.org_id = …` (via `set_config(..., true)`); helper functions `nexus.current_org_id()` / `nexus.current_user_id()` read them.
- RLS **enabled and forced** on all tenant tables: `USING (org_id = nexus.current_org_id()) WITH CHECK (org_id = nexus.current_org_id())`. `memberships` additionally allows `user_id = nexus.current_user_id()` (so a user can list their organizations before an org is selected).
- If `app.org_id` is unset, `current_org_id()` returns NULL and tenant tables return zero rows (fail closed).

## Consequences

- Defense in depth: AZ-20 runs queries with the application filter deliberately removed and expects zero cross-tenant rows.
- Identical behaviour on local PostgreSQL and Supabase.
- Supabase's own `auth.uid()` RLS is not used, because the browser never queries NEXUS tables directly.
- Connection pooling must preserve transaction-scoped settings: `SET LOCAL` works with Supabase's transaction-mode pooler; session-level `SET` is never used.
