"""Ingestion pipeline: chunks, BM25 postings, stage runs (Phase 4).

* ``chunks`` hold the canonical passage text and provenance (ADR-008).
* ``chunk_terms`` are the BM25 postings (ADR-002), cascade-deleted with their chunk.
* ``pipeline_stage_runs`` record each stage's status, timing and safe error code.
* ``authorized_versions`` now also admits ``partially_processed`` versions: they are
  fully keyword-indexed and only lack dense vectors, so keyword retrieval may use them.
  ``failed``, ``queued`` and in-progress versions are never retrievable.

Row level security follows the Phase 3 tables: the worker sets ``app.org_id`` per job.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "nexus.current_org_id()"


def upgrade() -> None:
    op.execute("CREATE TYPE nexus.chunk_kind AS ENUM ('section', 'passage', 'table', 'table_rows')")
    op.execute("""
        CREATE TABLE nexus.chunks (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          document_id uuid NOT NULL,
          version_id uuid NOT NULL,
          parent_chunk_id uuid REFERENCES nexus.chunks (id) ON DELETE SET NULL,
          ordinal integer NOT NULL CHECK (ordinal >= 0),
          kind nexus.chunk_kind NOT NULL,
          text text NOT NULL CHECK (length(text) > 0),
          section_path text[] NOT NULL DEFAULT '{}',
          page_start integer,
          page_end integer,
          char_start integer NOT NULL CHECK (char_start >= 0),
          char_end integer NOT NULL,
          token_count integer NOT NULL CHECK (token_count >= 0),
          content_hash bytea NOT NULL,
          CONSTRAINT chunks_span CHECK (char_end >= char_start),
          CONSTRAINT chunks_pages CHECK (
            (page_start IS NULL AND page_end IS NULL)
            OR (page_start IS NOT NULL AND page_end IS NOT NULL AND page_end >= page_start)
          ),
          CONSTRAINT chunks_version_ordinal_key UNIQUE (version_id, ordinal),
          CONSTRAINT chunks_org_id_id_key UNIQUE (org_id, id),
          CONSTRAINT chunks_version_fkey FOREIGN KEY (org_id, version_id)
            REFERENCES nexus.document_versions (org_id, id) ON DELETE CASCADE,
          CONSTRAINT chunks_document_fkey FOREIGN KEY (version_id, document_id)
            REFERENCES nexus.document_versions (id, document_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX chunks_org_version_idx ON nexus.chunks (org_id, version_id)")

    op.execute("""
        CREATE TABLE nexus.chunk_terms (
          org_id uuid NOT NULL,
          chunk_id uuid NOT NULL REFERENCES nexus.chunks (id) ON DELETE CASCADE,
          version_id uuid NOT NULL,
          term text NOT NULL,
          tf integer NOT NULL CHECK (tf > 0),
          PRIMARY KEY (chunk_id, term),
          CONSTRAINT chunk_terms_chunk_fkey FOREIGN KEY (org_id, chunk_id)
            REFERENCES nexus.chunks (org_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX chunk_terms_lookup_idx ON nexus.chunk_terms (org_id, term, version_id) "
        "INCLUDE (chunk_id, tf)"
    )
    op.execute("CREATE INDEX chunk_terms_version_idx ON nexus.chunk_terms (org_id, version_id)")

    op.execute("""
        CREATE TABLE nexus.pipeline_stage_runs (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          version_id uuid NOT NULL,
          job_id uuid REFERENCES nexus.jobs (id) ON DELETE SET NULL,
          stage text NOT NULL,
          attempt integer NOT NULL CHECK (attempt >= 1),
          status text NOT NULL CHECK (status IN ('running', 'succeeded', 'failed', 'skipped')),
          started_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz,
          duration_ms integer,
          error_code text,
          metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
          CONSTRAINT stage_runs_version_fkey FOREIGN KEY (org_id, version_id)
            REFERENCES nexus.document_versions (org_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX pipeline_stage_runs_version_idx "
        "ON nexus.pipeline_stage_runs (org_id, version_id, started_at)"
    )

    for table in ("chunks", "chunk_terms", "pipeline_stage_runs"):
        op.execute(f"ALTER TABLE nexus.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE nexus.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_tenant ON nexus.{table} "
            f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
        )

    op.execute("""
        CREATE OR REPLACE FUNCTION nexus.authorized_versions(p_user uuid, p_org uuid)
        RETURNS TABLE (version_id uuid)
        LANGUAGE sql STABLE
        SET search_path = pg_catalog
        AS $$
          SELECT d.current_version_id
          FROM nexus.documents d
          JOIN nexus.document_versions v
            ON v.org_id = d.org_id AND v.id = d.current_version_id
          WHERE d.org_id = p_org
            AND v.processing_status IN ('completed', 'partially_processed')
            AND nexus.can_read(p_user, d.id)
        $$
    """)


    # Stage-by-stage progress updates must not invalidate every cached authorization on each
    # step: only a change in whether a version is retrievable affects who can see what.
    op.execute("DROP TRIGGER document_versions_bump_acl_epoch ON nexus.document_versions")
    op.execute("""
        CREATE TRIGGER document_versions_bump_acl_epoch
          AFTER UPDATE OF processing_status ON nexus.document_versions
          FOR EACH ROW
          WHEN ((OLD.processing_status IN ('completed', 'partially_processed'))
                IS DISTINCT FROM (NEW.processing_status IN ('completed', 'partially_processed')))
          EXECUTE FUNCTION nexus.bump_acl_epoch()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER document_versions_bump_acl_epoch ON nexus.document_versions")
    op.execute("""
        CREATE TRIGGER document_versions_bump_acl_epoch
          AFTER UPDATE OF processing_status ON nexus.document_versions
          FOR EACH ROW EXECUTE FUNCTION nexus.bump_acl_epoch()
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION nexus.authorized_versions(p_user uuid, p_org uuid)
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
    for table in ("pipeline_stage_runs", "chunk_terms", "chunks"):
        op.execute(f"DROP TABLE nexus.{table}")
    op.execute("DROP TYPE nexus.chunk_kind")
