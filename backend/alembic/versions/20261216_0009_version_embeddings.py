"""Per-version embedding records (ADR-011).

One row per (document version, embedding model identity): written only after the version's
vectors were stored in that model's Qdrant collection and counted. Dense retrieval uses a
model only for versions that have its row, so a model switch never mixes vectors."""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE nexus.version_embeddings (
          org_id uuid NOT NULL,
          version_id uuid NOT NULL,
          embedding_key text NOT NULL CHECK (length(embedding_key) BETWEEN 1 AND 300),
          provider text NOT NULL,
          model text NOT NULL,
          model_revision text NOT NULL,
          dimensions integer NOT NULL CHECK (dimensions > 0),
          format_version integer NOT NULL CHECK (format_version > 0),
          chunk_count integer NOT NULL CHECK (chunk_count >= 0),
          embedded_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (version_id, embedding_key),
          CONSTRAINT version_embeddings_version_fkey FOREIGN KEY (org_id, version_id)
            REFERENCES nexus.document_versions (org_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX version_embeddings_org_key_idx "
        "ON nexus.version_embeddings (org_id, embedding_key)"
    )
    op.execute("ALTER TABLE nexus.version_embeddings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE nexus.version_embeddings FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY version_embeddings_tenant ON nexus.version_embeddings "
        "USING (org_id = nexus.current_org_id()) WITH CHECK (org_id = nexus.current_org_id())"
    )


def downgrade() -> None:
    op.execute("DROP TABLE nexus.version_embeddings")
