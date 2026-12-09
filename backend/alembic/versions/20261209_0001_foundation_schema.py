"""Foundation: nexus schema, role privileges and RLS context functions (ADR-007).

Revision ID: 0001
Revises:
Create Date: 2026-12-09

Requires the roles from infrastructure/postgres/provision-roles.sql. Roles are
cluster-wide and shared, so this migration never creates or drops them.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLES = "nexus_app, nexus_worker"


def upgrade() -> None:
    op.execute("""
        DO $$
        DECLARE missing text;
        BEGIN
          SELECT string_agg(r, ', ') INTO missing
          FROM unnest(ARRAY['nexus_app', 'nexus_worker']) AS r
          WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r);
          IF missing IS NOT NULL THEN
            RAISE EXCEPTION 'missing database roles: %. Run %', missing,
              'infrastructure/postgres/provision-roles.sql first.';
          END IF;
        END $$;
    """)

    op.execute("CREATE SCHEMA nexus")
    op.execute("REVOKE ALL ON SCHEMA nexus FROM PUBLIC")
    # Supabase's Data API roles must never reach NEXUS tables (threat T-05).
    op.execute("""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('REVOKE ALL ON SCHEMA nexus FROM %I', r);
              EXECUTE format('REVOKE ALL ON SCHEMA nexus_meta FROM %I', r);
            END IF;
          END LOOP;
        END $$;
    """)
    op.execute(f"GRANT USAGE ON SCHEMA nexus TO {APP_ROLES}")

    # Objects created later by the migrator get these privileges automatically.
    # Append-only tables (audit) revoke UPDATE/DELETE explicitly in their migration.
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA nexus "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLES}"
    )
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA nexus GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLES}"
    )
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA nexus REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA nexus GRANT EXECUTE ON FUNCTIONS TO {APP_ROLES}"
    )

    # RLS context. Unset or empty settings yield NULL, so policies fail closed.
    for name in ("org_id", "user_id"):
        op.execute(f"""
            CREATE FUNCTION nexus.current_{name}() RETURNS uuid
            LANGUAGE sql STABLE PARALLEL SAFE
            SET search_path = pg_catalog
            AS $$ SELECT NULLIF(current_setting('app.{name}', true), '')::uuid $$
        """)
        op.execute(f"REVOKE ALL ON FUNCTION nexus.current_{name}() FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION nexus.current_{name}() TO {APP_ROLES}")

    # Readiness checks compare the deployed schema revision with the build's.
    op.execute(f"GRANT USAGE ON SCHEMA nexus_meta TO {APP_ROLES}")
    op.execute(f"GRANT SELECT ON nexus_meta.alembic_version TO {APP_ROLES}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON nexus_meta.alembic_version FROM {APP_ROLES}")
    op.execute(f"REVOKE USAGE ON SCHEMA nexus_meta FROM {APP_ROLES}")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA nexus "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLES}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA nexus "
        f"REVOKE USAGE, SELECT ON SEQUENCES FROM {APP_ROLES}"
    )
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA nexus REVOKE EXECUTE ON FUNCTIONS FROM {APP_ROLES}"
    )
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA nexus GRANT EXECUTE ON FUNCTIONS TO PUBLIC")
    op.execute("DROP SCHEMA nexus CASCADE")
