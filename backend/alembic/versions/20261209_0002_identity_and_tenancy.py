"""Identity and tenancy: users, organizations, memberships, departments, groups,
invitations, audit events, login sessions and idempotency records (Phase 2).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09

Row Level Security is enabled and FORCED on every table (ADR-007). Policies read
the transaction-local context set by ``app.db.session.scoped_transaction``:

* tenant tables: ``org_id = nexus.current_org_id()``;
* ``memberships`` and ``organizations`` are also visible to the member themself,
  so a user can list their organizations before selecting one;
* ``users`` rows are visible to the user and to members of the selected organization;
* ``invitations`` are also visible by knowledge of the token (its SHA-256 hash in
  ``app.invitation_token_hash``), which is how an invitee accepts one;
* ``audit_events`` is append-only for the application roles.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLES = "nexus_app, nexus_worker"
ORG = "nexus.current_org_id()"
USER = "nexus.current_user_id()"

TENANT_TABLES = ("departments", "groups", "group_members")


def _force_rls(table: str) -> None:
    op.execute(f"ALTER TABLE nexus.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE nexus.{table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(
        "CREATE TYPE nexus.org_role AS ENUM ('owner', 'admin', 'manager', 'member', 'viewer')"
    )
    op.execute("CREATE TYPE nexus.membership_status AS ENUM ('active', 'suspended')")
    op.execute("CREATE TYPE nexus.audit_decision AS ENUM ('allow', 'deny', 'not_applicable')")

    op.execute("""
        CREATE TABLE nexus.users (
          id uuid PRIMARY KEY,
          email text NOT NULL
            CONSTRAINT users_email_normalized
            CHECK (email = lower(email) AND length(email) BETWEEN 3 AND 320),
          display_name text NOT NULL
            CONSTRAINT users_display_name_length CHECK (length(display_name) BETWEEN 1 AND 120),
          avatar_url text
            CONSTRAINT users_avatar_url_https
            CHECK (avatar_url IS NULL OR (avatar_url ~ '^https://' AND length(avatar_url) <= 2048)),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          last_seen_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT users_email_key UNIQUE (email)
        )
    """)

    op.execute("""
        CREATE TABLE nexus.organizations (
          id uuid PRIMARY KEY,
          slug text NOT NULL
            CONSTRAINT organizations_slug_format CHECK (slug ~ '^[a-z0-9](-?[a-z0-9]){2,39}$'),
          name text NOT NULL
            CONSTRAINT organizations_name_length CHECK (length(btrim(name)) BETWEEN 1 AND 120),
          acl_epoch bigint NOT NULL DEFAULT 0,
          settings jsonb NOT NULL DEFAULT '{}'
            CONSTRAINT organizations_settings_object CHECK (jsonb_typeof(settings) = 'object'),
          created_by uuid NOT NULL REFERENCES nexus.users (id),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT organizations_slug_key UNIQUE (slug)
        )
    """)

    op.execute("""
        CREATE TABLE nexus.departments (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          name text NOT NULL
            CONSTRAINT departments_name_length CHECK (length(btrim(name)) BETWEEN 1 AND 80),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT departments_org_id_id_key UNIQUE (org_id, id)
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX departments_org_name_key ON nexus.departments (org_id, lower(name))"
    )

    op.execute("""
        CREATE TABLE nexus.memberships (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES nexus.users (id) ON DELETE CASCADE,
          role nexus.org_role NOT NULL,
          department_id uuid,
          status nexus.membership_status NOT NULL DEFAULT 'active',
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT memberships_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT memberships_org_id_user_id_key UNIQUE (org_id, user_id),
          CONSTRAINT memberships_department_fkey FOREIGN KEY (org_id, department_id)
            REFERENCES nexus.departments (org_id, id) ON DELETE SET NULL (department_id)
        )
    """)
    op.execute("CREATE INDEX memberships_user_id_idx ON nexus.memberships (user_id)")

    op.execute("""
        CREATE TABLE nexus.groups (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          name text NOT NULL
            CONSTRAINT groups_name_length CHECK (length(btrim(name)) BETWEEN 1 AND 80),
          description text NOT NULL DEFAULT ''
            CONSTRAINT groups_description_length CHECK (length(description) <= 500),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT groups_org_id_id_key UNIQUE (org_id, id)
        )
    """)
    op.execute("CREATE UNIQUE INDEX groups_org_name_key ON nexus.groups (org_id, lower(name))")

    op.execute("""
        CREATE TABLE nexus.group_members (
          org_id uuid NOT NULL,
          group_id uuid NOT NULL,
          membership_id uuid NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (group_id, membership_id),
          CONSTRAINT group_members_group_fkey FOREIGN KEY (org_id, group_id)
            REFERENCES nexus.groups (org_id, id) ON DELETE CASCADE,
          CONSTRAINT group_members_membership_fkey FOREIGN KEY (org_id, membership_id)
            REFERENCES nexus.memberships (org_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX group_members_org_membership_idx "
        "ON nexus.group_members (org_id, membership_id)"
    )

    op.execute("""
        CREATE TABLE nexus.invitations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          email text NOT NULL
            CONSTRAINT invitations_email_normalized
            CHECK (email = lower(email) AND length(email) BETWEEN 3 AND 320),
          role nexus.org_role NOT NULL
            CONSTRAINT invitations_role_not_owner CHECK (role <> 'owner'),
          department_id uuid,
          token_hash bytea NOT NULL
            CONSTRAINT invitations_token_hash_sha256 CHECK (octet_length(token_hash) = 32),
          invited_by uuid NOT NULL REFERENCES nexus.users (id),
          created_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          accepted_at timestamptz,
          accepted_by uuid REFERENCES nexus.users (id),
          revoked_at timestamptz,
          revoked_by uuid REFERENCES nexus.users (id),
          CONSTRAINT invitations_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT invitations_token_hash_key UNIQUE (token_hash),
          CONSTRAINT invitations_expiry_window
            CHECK (expires_at > created_at AND expires_at <= created_at + interval '7 days'),
          CONSTRAINT invitations_single_outcome
            CHECK (accepted_at IS NULL OR revoked_at IS NULL),
          CONSTRAINT invitations_department_fkey FOREIGN KEY (org_id, department_id)
            REFERENCES nexus.departments (org_id, id) ON DELETE SET NULL (department_id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX invitations_pending_email_key ON nexus.invitations (org_id, email)
        WHERE accepted_at IS NULL AND revoked_at IS NULL
    """)

    op.execute("""
        CREATE TABLE nexus.audit_events (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          org_id uuid REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          actor_user_id uuid REFERENCES nexus.users (id) ON DELETE SET NULL,
          action text NOT NULL
            CONSTRAINT audit_events_action_format CHECK (action ~ '^[a-z_]+(\\.[a-z_]+)+$'),
          target_type text,
          target_id uuid,
          decision nexus.audit_decision NOT NULL DEFAULT 'not_applicable',
          via_elevation boolean NOT NULL DEFAULT false,
          request_id text
            CONSTRAINT audit_events_request_id_length CHECK (length(request_id) <= 64),
          metadata jsonb NOT NULL DEFAULT '{}'
            CONSTRAINT audit_events_metadata_object CHECK (jsonb_typeof(metadata) = 'object'),
          created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX audit_events_org_id_idx ON nexus.audit_events (org_id, id DESC)")

    op.execute("""
        CREATE TABLE nexus.auth_sessions (
          user_id uuid NOT NULL REFERENCES nexus.users (id) ON DELETE CASCADE,
          session_hash bytea NOT NULL
            CONSTRAINT auth_sessions_hash_sha256 CHECK (octet_length(session_hash) = 32),
          first_seen_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (user_id, session_hash)
        )
    """)

    op.execute("""
        CREATE TABLE nexus.idempotency_keys (
          user_id uuid NOT NULL REFERENCES nexus.users (id) ON DELETE CASCADE,
          key text NOT NULL
            CONSTRAINT idempotency_keys_key_length CHECK (length(key) BETWEEN 1 AND 128),
          request_hash bytea NOT NULL,
          status_code integer,
          response jsonb,
          created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (user_id, key)
        )
    """)

    # --- Row Level Security -------------------------------------------------------
    op.execute("""
        CREATE FUNCTION nexus.current_invitation_token_hash() RETURNS bytea
        LANGUAGE sql STABLE PARALLEL SAFE
        SET search_path = pg_catalog
        AS $$
          SELECT decode(NULLIF(current_setting('app.invitation_token_hash', true), ''), 'hex')
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION nexus.current_invitation_token_hash() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION nexus.current_invitation_token_hash() TO {APP_ROLES}")

    for table in (
        "users",
        "organizations",
        "memberships",
        "invitations",
        "audit_events",
        "auth_sessions",
        "idempotency_keys",
        *TENANT_TABLES,
    ):
        _force_rls(table)

    op.execute(f"""
        CREATE POLICY users_select ON nexus.users FOR SELECT USING (
          id = {USER}
          OR EXISTS (
            SELECT 1 FROM nexus.memberships m
            WHERE m.user_id = users.id AND m.org_id = {ORG}
          )
        )
    """)
    op.execute(f"CREATE POLICY users_insert ON nexus.users FOR INSERT WITH CHECK (id = {USER})")
    op.execute(
        f"CREATE POLICY users_update ON nexus.users FOR UPDATE "
        f"USING (id = {USER}) WITH CHECK (id = {USER})"
    )

    op.execute(f"""
        CREATE POLICY organizations_select ON nexus.organizations FOR SELECT USING (
          id = {ORG}
          OR EXISTS (
            SELECT 1 FROM nexus.memberships m
            WHERE m.org_id = organizations.id AND m.user_id = {USER}
          )
        )
    """)
    op.execute(f"""
        CREATE POLICY organizations_insert ON nexus.organizations FOR INSERT
        WITH CHECK (id = {ORG} AND created_by = {USER})
    """)
    op.execute(
        f"CREATE POLICY organizations_update ON nexus.organizations FOR UPDATE "
        f"USING (id = {ORG}) WITH CHECK (id = {ORG})"
    )

    op.execute(f"""
        CREATE POLICY memberships_select ON nexus.memberships FOR SELECT
        USING (org_id = {ORG} OR user_id = {USER})
    """)
    for command in ("INSERT", "UPDATE", "DELETE"):
        clause = {
            "INSERT": f"WITH CHECK (org_id = {ORG})",
            "UPDATE": f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})",
            "DELETE": f"USING (org_id = {ORG})",
        }[command]
        op.execute(
            f"CREATE POLICY memberships_{command.lower()} ON nexus.memberships "
            f"FOR {command} {clause}"
        )

    for table in TENANT_TABLES:
        op.execute(
            f"CREATE POLICY {table}_tenant ON nexus.{table} "
            f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
        )

    op.execute(f"""
        CREATE POLICY invitations_select ON nexus.invitations FOR SELECT
        USING (org_id = {ORG} OR token_hash = nexus.current_invitation_token_hash())
    """)
    for command in ("INSERT", "UPDATE", "DELETE"):
        clause = {
            "INSERT": f"WITH CHECK (org_id = {ORG})",
            "UPDATE": f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})",
            "DELETE": f"USING (org_id = {ORG})",
        }[command]
        op.execute(
            f"CREATE POLICY invitations_{command.lower()} ON nexus.invitations "
            f"FOR {command} {clause}"
        )

    op.execute(
        f"CREATE POLICY audit_events_select ON nexus.audit_events FOR SELECT USING (org_id = {ORG})"
    )
    # The actor is always the user in context; events without an organization
    # (sign-ins, profile changes) are only possible for that user.
    op.execute(f"""
        CREATE POLICY audit_events_insert ON nexus.audit_events FOR INSERT WITH CHECK (
          actor_user_id IS NOT DISTINCT FROM {USER}
          AND (org_id = {ORG} OR (org_id IS NULL AND actor_user_id IS NOT NULL))
        )
    """)

    for table in ("auth_sessions", "idempotency_keys"):
        op.execute(
            f"CREATE POLICY {table}_own ON nexus.{table} "
            f"USING (user_id = {USER}) WITH CHECK (user_id = {USER})"
        )

    # --- Privileges beyond the schema defaults -----------------------------------
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON nexus.audit_events FROM {APP_ROLES}")
    op.execute(f"REVOKE DELETE, TRUNCATE ON nexus.users FROM {APP_ROLES}")
    op.execute(f"REVOKE DELETE, TRUNCATE ON nexus.organizations FROM {APP_ROLES}")
    op.execute(f"REVOKE TRUNCATE ON ALL TABLES IN SCHEMA nexus FROM {APP_ROLES}")

    # --- Invariant: every organization keeps at least one active owner ------------
    op.execute("""
        CREATE FUNCTION nexus.enforce_active_owner() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        DECLARE
          target uuid;
        BEGIN
          IF TG_TABLE_NAME = 'organizations' THEN
            target := NEW.id;
          ELSE
            target := OLD.org_id;  -- memberships: UPDATE or DELETE
          END IF;
          -- Organization removed in the same transaction (cascade): nothing to keep.
          IF NOT EXISTS (SELECT 1 FROM nexus.organizations WHERE id = target) THEN
            RETURN NULL;
          END IF;
          IF NOT EXISTS (
            SELECT 1 FROM nexus.memberships
            WHERE org_id = target AND role = 'owner' AND status = 'active'
          ) THEN
            RAISE EXCEPTION 'organization must keep at least one active owner'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'memberships_active_owner';
          END IF;
          RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER memberships_active_owner
        AFTER UPDATE OR DELETE ON nexus.memberships
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION nexus.enforce_active_owner()
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER organizations_active_owner
        AFTER INSERT ON nexus.organizations
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION nexus.enforce_active_owner()
    """)


def downgrade() -> None:
    # These policies reference memberships; drop them before the tables.
    op.execute("DROP POLICY users_select ON nexus.users")
    op.execute("DROP POLICY organizations_select ON nexus.organizations")
    for table in (
        "idempotency_keys",
        "auth_sessions",
        "audit_events",
        "invitations",
        "group_members",
        "groups",
        "memberships",
        "departments",
        "organizations",
        "users",
    ):
        op.execute(f"DROP TABLE nexus.{table}")
    op.execute("DROP FUNCTION nexus.enforce_active_owner()")
    op.execute("DROP FUNCTION nexus.current_invitation_token_hash()")
    op.execute("DROP TYPE nexus.audit_decision")
    op.execute("DROP TYPE nexus.membership_status")
    op.execute("DROP TYPE nexus.org_role")
