"""Documents, versions, collections, access grants, elevations and the access
engine (Phase 3).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10

The access engine lives in SQL (docs/security/authorization.md §4-5):

* ``nexus.document_decision(user, document, permission)`` returns the verdict, the
  numbered step that decided it, a short reason and whether an elevation was used.
  It backs the permission preview as well as every check.
* ``nexus.can_read`` / ``can_contribute`` / ``can_manage`` wrap it.
* ``nexus.collection_decision`` covers collection-level contribute / manage.
* ``nexus.readable_documents`` and ``nexus.authorized_versions`` are the sets the
  retrieval phases filter by.

``acl_epoch`` is bumped by triggers in the same transaction as the change, so a
code path cannot forget it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLES = "nexus_app, nexus_worker"
ORG = "nexus.current_org_id()"

TENANT_TABLES = (
    "collections",
    "documents",
    "document_versions",
    "access_grants",
    "access_elevations",
)


def upgrade() -> None:
    op.execute(
        "CREATE TYPE nexus.classification AS ENUM "
        "('public', 'internal', 'confidential', 'restricted')"
    )
    op.execute(
        "CREATE TYPE nexus.document_lifecycle AS ENUM ('active', 'archived', 'deleting', 'deleted')"
    )
    op.execute("CREATE TYPE nexus.doc_format AS ENUM ('pdf', 'docx', 'html', 'markdown', 'csv')")
    op.execute("""
        CREATE TYPE nexus.processing_status AS ENUM (
          'uploaded', 'queued', 'extracting', 'chunking', 'embedding', 'indexing',
          'verifying', 'completed', 'partially_processed', 'failed'
        )
    """)
    op.execute("CREATE TYPE nexus.principal_type AS ENUM ('user', 'group', 'department', 'role')")
    op.execute("CREATE TYPE nexus.permission AS ENUM ('read', 'contribute', 'manage')")
    op.execute("CREATE TYPE nexus.grant_effect AS ENUM ('allow', 'deny')")
    op.execute(
        "CREATE TYPE nexus.job_status AS ENUM ('queued', 'running', 'succeeded', 'failed', 'dead')"
    )

    op.execute("""
        CREATE TABLE nexus.collections (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          name text NOT NULL
            CONSTRAINT collections_name_length CHECK (length(btrim(name)) BETWEEN 1 AND 120),
          description text NOT NULL DEFAULT ''
            CONSTRAINT collections_description_length CHECK (length(description) <= 2000),
          default_classification nexus.classification NOT NULL DEFAULT 'internal',
          created_by uuid NOT NULL REFERENCES nexus.users (id),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          archived_at timestamptz,
          CONSTRAINT collections_org_id_id_key UNIQUE (org_id, id)
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX collections_org_name_key ON nexus.collections (org_id, lower(name)) "
        "WHERE archived_at IS NULL"
    )

    op.execute("""
        CREATE TABLE nexus.documents (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          collection_id uuid NOT NULL,
          owner_user_id uuid NOT NULL REFERENCES nexus.users (id),
          title text NOT NULL
            CONSTRAINT documents_title_length CHECK (length(btrim(title)) BETWEEN 1 AND 300),
          classification nexus.classification NOT NULL,
          inherit_collection_acl boolean NOT NULL DEFAULT true,
          tags text[] NOT NULL DEFAULT '{}'
            CONSTRAINT documents_tags_count CHECK (cardinality(tags) <= 20),
          lifecycle_status nexus.document_lifecycle NOT NULL DEFAULT 'active',
          current_version_id uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          archived_at timestamptz,
          deleted_at timestamptz,
          CONSTRAINT documents_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT documents_collection_fkey FOREIGN KEY (org_id, collection_id)
            REFERENCES nexus.collections (org_id, id)
        )
    """)
    op.execute(
        "CREATE INDEX documents_org_collection_idx ON nexus.documents (org_id, collection_id)"
    )
    op.execute(
        "CREATE INDEX documents_org_lifecycle_idx ON nexus.documents (org_id, lifecycle_status)"
    )
    op.execute("CREATE INDEX documents_tags_idx ON nexus.documents USING gin (tags)")

    op.execute("""
        CREATE TABLE nexus.document_versions (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          document_id uuid NOT NULL,
          version_no integer NOT NULL
            CONSTRAINT document_versions_version_no_positive CHECK (version_no > 0),
          storage_key text NOT NULL,
          original_filename text NOT NULL
            CONSTRAINT document_versions_filename_length
            CHECK (length(original_filename) BETWEEN 1 AND 255),
          detected_format nexus.doc_format NOT NULL,
          detected_mime text NOT NULL,
          size_bytes bigint NOT NULL
            CONSTRAINT document_versions_size_positive CHECK (size_bytes > 0),
          sha256 bytea NOT NULL
            CONSTRAINT document_versions_sha256_length CHECK (octet_length(sha256) = 32),
          processing_status nexus.processing_status NOT NULL DEFAULT 'uploaded',
          error_code text,
          page_count integer,
          extraction_meta jsonb NOT NULL DEFAULT '{}',
          chunking_config jsonb NOT NULL DEFAULT '{}',
          embedding_model text,
          uploaded_by uuid NOT NULL REFERENCES nexus.users (id),
          created_at timestamptz NOT NULL DEFAULT now(),
          completed_at timestamptz,
          CONSTRAINT document_versions_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT document_versions_id_document_key UNIQUE (id, document_id),
          CONSTRAINT document_versions_document_no_key UNIQUE (document_id, version_no),
          CONSTRAINT document_versions_document_fkey FOREIGN KEY (org_id, document_id)
            REFERENCES nexus.documents (org_id, id) DEFERRABLE INITIALLY DEFERRED
        )
    """)
    op.execute(
        "CREATE INDEX document_versions_org_sha256_idx ON nexus.document_versions (org_id, sha256)"
    )

    # current_version_id must name a version of the same document and organization.
    op.execute("""
        ALTER TABLE nexus.documents
          ADD CONSTRAINT documents_current_version_org_fkey
            FOREIGN KEY (org_id, current_version_id)
            REFERENCES nexus.document_versions (org_id, id) DEFERRABLE INITIALLY DEFERRED,
          ADD CONSTRAINT documents_current_version_same_document_fkey
            FOREIGN KEY (current_version_id, id)
            REFERENCES nexus.document_versions (id, document_id) DEFERRABLE INITIALLY DEFERRED
    """)

    op.execute("""
        CREATE TABLE nexus.access_grants (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          collection_id uuid,
          document_id uuid,
          principal_type nexus.principal_type NOT NULL,
          principal_id uuid,
          principal_role nexus.org_role,
          permission nexus.permission NOT NULL,
          effect nexus.grant_effect NOT NULL,
          created_by uuid NOT NULL REFERENCES nexus.users (id),
          created_at timestamptz NOT NULL DEFAULT now(),
          revoked_at timestamptz,
          revoked_by uuid REFERENCES nexus.users (id),
          CONSTRAINT access_grants_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT access_grants_collection_fkey FOREIGN KEY (org_id, collection_id)
            REFERENCES nexus.collections (org_id, id),
          CONSTRAINT access_grants_document_fkey FOREIGN KEY (org_id, document_id)
            REFERENCES nexus.documents (org_id, id),
          CONSTRAINT access_grants_one_resource
            CHECK ((collection_id IS NULL) <> (document_id IS NULL)),
          CONSTRAINT access_grants_principal_shape CHECK (
            (principal_type = 'role' AND principal_role IS NOT NULL AND principal_id IS NULL)
            OR (principal_type <> 'role' AND principal_role IS NULL AND principal_id IS NOT NULL)
          ),
          CONSTRAINT access_grants_revocation_pair
            CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
        )
    """)
    # One active grant per (resource, principal, permission, effect). Role principals
    # carry principal_role, every other principal carries principal_id, so two
    # partial unique indexes cover both shapes with immutable expressions.
    op.execute("""
        CREATE UNIQUE INDEX access_grants_active_principal_key ON nexus.access_grants (
          org_id, COALESCE(collection_id, document_id), principal_type, principal_id,
          permission, effect
        ) WHERE revoked_at IS NULL AND principal_type <> 'role'
    """)
    op.execute("""
        CREATE UNIQUE INDEX access_grants_active_role_key ON nexus.access_grants (
          org_id, COALESCE(collection_id, document_id), principal_role, permission, effect
        ) WHERE revoked_at IS NULL AND principal_type = 'role'
    """)
    op.execute(
        "CREATE INDEX access_grants_document_idx ON nexus.access_grants (org_id, document_id) "
        "WHERE revoked_at IS NULL"
    )
    op.execute(
        "CREATE INDEX access_grants_collection_idx ON nexus.access_grants (org_id, collection_id) "
        "WHERE revoked_at IS NULL"
    )
    op.execute(
        "CREATE INDEX access_grants_principal_idx "
        "ON nexus.access_grants (org_id, principal_type, principal_id)"
    )

    op.execute("""
        CREATE TABLE nexus.access_elevations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES nexus.users (id),
          collection_id uuid,
          document_id uuid,
          reason text NOT NULL
            CONSTRAINT access_elevations_reason_length
            CHECK (length(btrim(reason)) BETWEEN 10 AND 500),
          granted_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          revoked_at timestamptz,
          revoked_by uuid REFERENCES nexus.users (id),
          expiry_recorded boolean NOT NULL DEFAULT false,
          CONSTRAINT access_elevations_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT access_elevations_collection_fkey FOREIGN KEY (org_id, collection_id)
            REFERENCES nexus.collections (org_id, id),
          CONSTRAINT access_elevations_document_fkey FOREIGN KEY (org_id, document_id)
            REFERENCES nexus.documents (org_id, id),
          CONSTRAINT access_elevations_one_resource
            CHECK ((collection_id IS NULL) <> (document_id IS NULL)),
          CONSTRAINT access_elevations_duration
            CHECK (expires_at > granted_at AND expires_at <= granted_at + interval '24 hours'),
          CONSTRAINT access_elevations_revocation_pair
            CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
        )
    """)
    op.execute(
        "CREATE INDEX access_elevations_user_idx ON nexus.access_elevations (org_id, user_id) "
        "WHERE revoked_at IS NULL"
    )

    op.execute("""
        CREATE TABLE nexus.jobs (
          id uuid PRIMARY KEY,
          org_id uuid REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          kind text NOT NULL CONSTRAINT jobs_kind_length CHECK (length(kind) BETWEEN 1 AND 64),
          payload jsonb NOT NULL DEFAULT '{}',
          status nexus.job_status NOT NULL DEFAULT 'queued',
          priority smallint NOT NULL DEFAULT 100,
          attempts integer NOT NULL DEFAULT 0,
          max_attempts integer NOT NULL DEFAULT 5,
          run_after timestamptz NOT NULL DEFAULT now(),
          lease_owner text,
          lease_expires_at timestamptz,
          idempotency_key text,
          last_error text,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz,
          CONSTRAINT jobs_idempotency_key_key UNIQUE (idempotency_key)
        )
    """)
    op.execute(
        "CREATE INDEX jobs_claim_idx ON nexus.jobs (priority, run_after) WHERE status = 'queued'"
    )
    op.execute(
        "CREATE INDEX jobs_lease_idx ON nexus.jobs (lease_expires_at) WHERE status = 'running'"
    )

    # --- Row Level Security -------------------------------------------------------
    for table in (*TENANT_TABLES, "jobs"):
        op.execute(f"ALTER TABLE nexus.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE nexus.{table} FORCE ROW LEVEL SECURITY")
    for table in TENANT_TABLES:
        op.execute(
            f"CREATE POLICY {table}_tenant ON nexus.{table} "
            f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
        )
    # The API role sees only its organization's jobs. The worker role claims across
    # organizations and then sets app.org_id per job before touching tenant data (ADR-007).
    op.execute(
        f"CREATE POLICY jobs_app ON nexus.jobs TO nexus_app "
        f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
    )
    op.execute(
        "CREATE POLICY jobs_worker ON nexus.jobs TO nexus_worker USING (true) WITH CHECK (true)"
    )

    # --- Access engine --------------------------------------------------------------
    op.execute("""
        CREATE FUNCTION nexus.grant_matches(g nexus.access_grants, m nexus.memberships)
        RETURNS boolean
        LANGUAGE sql STABLE
        SET search_path = pg_catalog
        AS $$
          SELECT CASE g.principal_type
            WHEN 'user' THEN g.principal_id = m.user_id
            WHEN 'department' THEN g.principal_id = m.department_id
            WHEN 'role' THEN g.principal_role = m.role
            WHEN 'group' THEN EXISTS (
              SELECT 1 FROM nexus.group_members gm
              WHERE gm.org_id = m.org_id AND gm.group_id = g.principal_id
                AND gm.membership_id = m.id
            )
          END
        $$
    """)

    op.execute("""
        CREATE FUNCTION nexus.document_decision(
          p_user uuid, p_document uuid, p_permission nexus.permission
        )
        RETURNS TABLE (allowed boolean, step integer, reason text, via_elevation boolean)
        LANGUAGE plpgsql STABLE
        SET search_path = pg_catalog
        AS $$
        DECLARE
          d nexus.documents%ROWTYPE;
          m nexus.memberships%ROWTYPE;
        BEGIN
          SELECT * INTO d FROM nexus.documents WHERE id = p_document;
          IF NOT FOUND THEN
            RETURN QUERY SELECT false, 0, 'The document does not exist.', false;
            RETURN;
          END IF;

          -- 1. active membership in the document's organization
          SELECT * INTO m FROM nexus.memberships
            WHERE org_id = d.org_id AND user_id = p_user AND status = 'active';
          IF NOT FOUND THEN
            RETURN QUERY SELECT false, 1, 'The user has no active membership.', false;
            RETURN;
          END IF;

          -- 2. lifecycle: only active content is readable or contributable; archived
          --    documents stay manageable (restore); deleting/deleted are not.
          IF p_permission = 'manage' THEN
            IF d.lifecycle_status IN ('deleting', 'deleted') THEN
              RETURN QUERY SELECT false, 2, 'The document is being deleted or deleted.', false;
              RETURN;
            END IF;
          ELSIF d.lifecycle_status <> 'active' THEN
            RETURN QUERY SELECT false, 2,
              'The document is ' || d.lifecycle_status || '.', false;
            RETURN;
          END IF;

          -- viewers can never hold contribute or manage
          IF p_permission <> 'read' AND m.role = 'viewer' THEN
            RETURN QUERY SELECT false, 2, 'Viewers cannot contribute to or manage content.', false;
            RETURN;
          END IF;

          -- administrators manage every document. This precedes deny so that a
          -- stray deny cannot lock the organization out of fixing its own ACLs.
          IF p_permission = 'manage' AND m.role IN ('owner', 'admin') THEN
            RETURN QUERY SELECT true, 2, 'Owners and admins manage all documents.', false;
            RETURN;
          END IF;

          -- 3. explicit deny on the document, or on its collection when inherited
          IF EXISTS (
            SELECT 1 FROM nexus.access_grants g
            WHERE g.org_id = d.org_id AND g.revoked_at IS NULL
              AND g.effect = 'deny' AND g.permission = p_permission
              AND (g.document_id = d.id
                   OR (d.inherit_collection_acl AND g.collection_id = d.collection_id))
              AND nexus.grant_matches(g, m)
          ) THEN
            RETURN QUERY SELECT false, 3, 'An explicit deny applies.', false;
            RETURN;
          END IF;

          -- 4. elevation (read only; owner or admin at the time of the check)
          IF p_permission = 'read' AND m.role IN ('owner', 'admin') AND EXISTS (
            SELECT 1 FROM nexus.access_elevations e
            WHERE e.org_id = d.org_id AND e.user_id = p_user
              AND e.revoked_at IS NULL AND e.expires_at > now()
              AND (e.document_id = d.id OR e.collection_id = d.collection_id)
          ) THEN
            RETURN QUERY SELECT true, 4, 'An active elevation applies.', true;
            RETURN;
          END IF;

          -- 5. document owner
          IF d.owner_user_id = p_user THEN
            RETURN QUERY SELECT true, 5, 'The user owns the document.', false;
            RETURN;
          END IF;

          -- 6. allow grant on the document
          IF EXISTS (
            SELECT 1 FROM nexus.access_grants g
            WHERE g.org_id = d.org_id AND g.revoked_at IS NULL
              AND g.effect = 'allow' AND g.permission = p_permission
              AND g.document_id = d.id AND nexus.grant_matches(g, m)
          ) THEN
            RETURN QUERY SELECT true, 6, 'An allow grant on the document applies.', false;
            RETURN;
          END IF;

          -- 7. allow grant on the collection (inherited, never for restricted)
          IF d.inherit_collection_acl AND d.classification <> 'restricted' AND EXISTS (
            SELECT 1 FROM nexus.access_grants g
            WHERE g.org_id = d.org_id AND g.revoked_at IS NULL
              AND g.effect = 'allow' AND g.permission = p_permission
              AND g.collection_id = d.collection_id AND nexus.grant_matches(g, m)
          ) THEN
            RETURN QUERY SELECT true, 7, 'An allow grant on the collection applies.', false;
            RETURN;
          END IF;

          -- 8. classification default (read only)
          IF p_permission = 'read' AND d.classification IN ('public', 'internal') THEN
            RETURN QUERY SELECT true, 8,
              'Every active member can read ' || d.classification || ' documents.', false;
            RETURN;
          END IF;

          -- 9. default deny
          RETURN QUERY SELECT false, 9, 'No rule grants this permission.', false;
        END $$
    """)

    for permission in ("read", "contribute", "manage"):
        op.execute(f"""
            CREATE FUNCTION nexus.can_{permission}(p_user uuid, p_document uuid)
            RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path = pg_catalog
            AS $$
              SELECT COALESCE(
                (SELECT allowed FROM nexus.document_decision(p_user, p_document, '{permission}')),
                false)
            $$
        """)

    op.execute("""
        CREATE FUNCTION nexus.collection_decision(
          p_user uuid, p_collection uuid, p_permission nexus.permission
        )
        RETURNS TABLE (allowed boolean, step integer, reason text)
        LANGUAGE plpgsql STABLE
        SET search_path = pg_catalog
        AS $$
        DECLARE
          c nexus.collections%ROWTYPE;
          m nexus.memberships%ROWTYPE;
        BEGIN
          SELECT * INTO c FROM nexus.collections WHERE id = p_collection;
          IF NOT FOUND THEN
            RETURN QUERY SELECT false, 0, 'The collection does not exist.';
            RETURN;
          END IF;
          SELECT * INTO m FROM nexus.memberships
            WHERE org_id = c.org_id AND user_id = p_user AND status = 'active';
          IF NOT FOUND THEN
            RETURN QUERY SELECT false, 1, 'The user has no active membership.';
            RETURN;
          END IF;
          IF p_permission = 'read' THEN
            RETURN QUERY SELECT false, 2, 'Collections hold no content to read.';
            RETURN;
          END IF;
          IF m.role = 'viewer' THEN
            RETURN QUERY SELECT false, 2, 'Viewers cannot contribute to or manage content.';
            RETURN;
          END IF;
          IF p_permission = 'manage' AND m.role IN ('owner', 'admin') THEN
            RETURN QUERY SELECT true, 2, 'Owners and admins manage all collections.';
            RETURN;
          END IF;
          IF p_permission = 'contribute' AND c.archived_at IS NOT NULL THEN
            RETURN QUERY SELECT false, 2, 'The collection is archived.';
            RETURN;
          END IF;
          IF EXISTS (
            SELECT 1 FROM nexus.access_grants g
            WHERE g.org_id = c.org_id AND g.revoked_at IS NULL AND g.collection_id = c.id
              AND g.effect = 'deny' AND g.permission = p_permission AND nexus.grant_matches(g, m)
          ) THEN
            RETURN QUERY SELECT false, 3, 'An explicit deny applies.';
            RETURN;
          END IF;
          IF EXISTS (
            SELECT 1 FROM nexus.access_grants g
            WHERE g.org_id = c.org_id AND g.revoked_at IS NULL AND g.collection_id = c.id
              AND g.effect = 'allow' AND g.permission = p_permission AND nexus.grant_matches(g, m)
          ) THEN
            RETURN QUERY SELECT true, 6, 'An allow grant on the collection applies.';
            RETURN;
          END IF;
          RETURN QUERY SELECT false, 9, 'No rule grants this permission.';
        END $$
    """)
    for permission in ("contribute", "manage"):
        op.execute(f"""
            CREATE FUNCTION nexus.can_{permission}_collection(p_user uuid, p_collection uuid)
            RETURNS boolean
            LANGUAGE sql STABLE
            SET search_path = pg_catalog
            AS $$
              SELECT COALESCE(
                (SELECT allowed
                 FROM nexus.collection_decision(p_user, p_collection, '{permission}')),
                false)
            $$
        """)

    op.execute("""
        CREATE FUNCTION nexus.readable_documents(p_user uuid, p_org uuid)
        RETURNS TABLE (document_id uuid)
        LANGUAGE sql STABLE
        SET search_path = pg_catalog
        AS $$
          SELECT d.id FROM nexus.documents d
          WHERE d.org_id = p_org AND nexus.can_read(p_user, d.id)
        $$
    """)
    op.execute("""
        CREATE FUNCTION nexus.authorized_versions(p_user uuid, p_org uuid)
        RETURNS TABLE (version_id uuid)
        LANGUAGE sql STABLE
        SET search_path = pg_catalog
        AS $$
          SELECT d.current_version_id
          FROM nexus.documents d
          JOIN nexus.document_versions v
            ON v.org_id = d.org_id AND v.id = d.current_version_id
          WHERE d.org_id = p_org
            AND v.processing_status = 'completed'
            AND nexus.can_read(p_user, d.id)
        $$
    """)

    # --- acl_epoch: bumped in the same transaction as any access-affecting change ---
    op.execute("""
        CREATE FUNCTION nexus.bump_acl_epoch() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
          UPDATE nexus.organizations
            SET acl_epoch = acl_epoch + 1
            WHERE id = COALESCE(CASE WHEN TG_OP = 'DELETE' THEN OLD.org_id ELSE NEW.org_id END);
          RETURN NULL;
        END $$
    """)
    triggers = {
        "access_grants": "INSERT OR UPDATE OR DELETE",
        "access_elevations": "INSERT OR UPDATE OR DELETE",
        "group_members": "INSERT OR DELETE",
        "memberships": "INSERT OR DELETE OR UPDATE OF role, status, department_id",
        "documents": (
            "INSERT OR DELETE OR UPDATE OF lifecycle_status, classification, "
            "inherit_collection_acl, collection_id, owner_user_id, current_version_id"
        ),
        "document_versions": "UPDATE OF processing_status",
    }
    for table, events in triggers.items():
        op.execute(
            f"CREATE TRIGGER {table}_bump_acl_epoch AFTER {events} ON nexus.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION nexus.bump_acl_epoch()"
        )


def downgrade() -> None:
    for table in (
        "document_versions",
        "documents",
        "memberships",
        "group_members",
        "access_elevations",
        "access_grants",
    ):
        op.execute(f"DROP TRIGGER {table}_bump_acl_epoch ON nexus.{table}")
    op.execute("DROP FUNCTION nexus.bump_acl_epoch()")
    op.execute("DROP FUNCTION nexus.authorized_versions(uuid, uuid)")
    op.execute("DROP FUNCTION nexus.readable_documents(uuid, uuid)")
    op.execute("DROP FUNCTION nexus.can_manage_collection(uuid, uuid)")
    op.execute("DROP FUNCTION nexus.can_contribute_collection(uuid, uuid)")
    op.execute("DROP FUNCTION nexus.collection_decision(uuid, uuid, nexus.permission)")
    for permission in ("manage", "contribute", "read"):
        op.execute(f"DROP FUNCTION nexus.can_{permission}(uuid, uuid)")
    op.execute("DROP FUNCTION nexus.document_decision(uuid, uuid, nexus.permission)")
    op.execute("DROP FUNCTION nexus.grant_matches(nexus.access_grants, nexus.memberships)")
    op.execute(
        "ALTER TABLE nexus.documents DROP CONSTRAINT documents_current_version_same_document_fkey"
    )
    op.execute("ALTER TABLE nexus.documents DROP CONSTRAINT documents_current_version_org_fkey")
    for table in (
        "jobs",
        "access_elevations",
        "access_grants",
        "document_versions",
        "documents",
        "collections",
    ):
        op.execute(f"DROP TABLE nexus.{table}")
    for type_name in (
        "job_status",
        "grant_effect",
        "permission",
        "principal_type",
        "processing_status",
        "doc_format",
        "document_lifecycle",
        "classification",
    ):
        op.execute(f"DROP TYPE nexus.{type_name}")
