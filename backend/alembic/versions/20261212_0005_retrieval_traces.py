"""Retrieval traces (Phase 5).

A trace records how one search was answered: strategy, parameters, corpus statistics and
the ranked candidates as identifiers and scores. It never stores passage text or the
query text (only a hash and the analyzed term count), so a trace cannot leak content;
on read, candidates the reader may no longer see are dropped.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Revalidation of a few retrieved candidates must not re-evaluate every document: this
    # variant applies exactly the authorized_versions rule to a given set of versions only.
    op.execute("""
        CREATE FUNCTION nexus.authorized_versions_among(p_user uuid, p_org uuid, p_versions uuid[])
        RETURNS TABLE (version_id uuid)
        LANGUAGE sql STABLE
        SET search_path = pg_catalog
        AS $$
          SELECT d.current_version_id
          FROM nexus.documents d
          JOIN nexus.document_versions v
            ON v.org_id = d.org_id AND v.id = d.current_version_id
          WHERE d.org_id = p_org
            AND d.current_version_id = ANY (p_versions)
            AND v.processing_status IN ('completed', 'partially_processed')
            AND nexus.can_read(p_user, d.id)
        $$
    """)
    op.execute("""
        CREATE TABLE nexus.retrieval_traces (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES nexus.users (id),
          strategy text NOT NULL
            CHECK (strategy IN ('dense', 'bm25', 'hybrid', 'hybrid_rerank')),
          query_hash bytea NOT NULL,
          params jsonb NOT NULL DEFAULT '{}'::jsonb,
          stats jsonb NOT NULL DEFAULT '{}'::jsonb,
          results jsonb NOT NULL DEFAULT '[]'::jsonb,
          acl_epoch bigint NOT NULL,
          latency_ms integer NOT NULL CHECK (latency_ms >= 0),
          created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX retrieval_traces_user_idx "
        "ON nexus.retrieval_traces (org_id, user_id, created_at DESC)"
    )
    op.execute("ALTER TABLE nexus.retrieval_traces ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE nexus.retrieval_traces FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY retrieval_traces_tenant ON nexus.retrieval_traces "
        "USING (org_id = nexus.current_org_id()) WITH CHECK (org_id = nexus.current_org_id())"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION nexus.authorized_versions_among(uuid, uuid, uuid[])")
    op.execute("DROP TABLE nexus.retrieval_traces")
