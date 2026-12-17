"""Chunk vectors in PostgreSQL with pgvector (ADR-012); Qdrant is no longer used.

Requires the ``vector`` extension in the ``extensions`` schema, created beforehand by a
privileged role (``infrastructure/postgres/enable-pgvector.sql``): the migration role is not a
superuser and pgvector is not a trusted extension.

Vectors previously stored in Qdrant are not copied. Their ``version_embeddings`` records are
removed, so dense and hybrid retrieval report ``index_incomplete`` and fall back to keyword
search until an administrator runs the embedding reindex."""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        DO $$
        DECLARE found_schema name;
        BEGIN
          SELECT n.nspname INTO found_schema
            FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
           WHERE e.extname = 'vector';
          IF found_schema IS NULL THEN
            RAISE EXCEPTION 'pgvector is not installed in this database. As a privileged role '
              'run infrastructure/postgres/enable-pgvector.sql, then migrate again.';
          ELSIF found_schema <> 'extensions' THEN
            RAISE EXCEPTION 'pgvector is installed in schema %, NEXUS expects "extensions". '
              'As a privileged role run: ALTER EXTENSION vector SET SCHEMA extensions;',
              found_schema;
          END IF;
        END $$
    """)
    op.execute("""
        CREATE TABLE nexus.chunk_embeddings (
          org_id uuid NOT NULL,
          chunk_id uuid NOT NULL,
          document_id uuid NOT NULL,
          version_id uuid NOT NULL,
          embedding_key text NOT NULL CHECK (length(embedding_key) BETWEEN 1 AND 300),
          dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 4096),
          embedding extensions.vector NOT NULL,
          PRIMARY KEY (chunk_id, embedding_key),
          CONSTRAINT chunk_embeddings_dimensions_match
            CHECK (extensions.vector_dims(embedding) = dimensions),
          CONSTRAINT chunk_embeddings_chunk_fkey FOREIGN KEY (org_id, chunk_id)
            REFERENCES nexus.chunks (org_id, id) ON DELETE CASCADE,
          CONSTRAINT chunk_embeddings_version_fkey FOREIGN KEY (org_id, version_id)
            REFERENCES nexus.document_versions (org_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX chunk_embeddings_search_idx "
        "ON nexus.chunk_embeddings (org_id, embedding_key, version_id)"
    )
    op.execute("CREATE INDEX chunk_embeddings_version_idx ON nexus.chunk_embeddings (version_id)")
    op.execute("CREATE INDEX chunk_embeddings_document_idx ON nexus.chunk_embeddings (document_id)")
    op.execute("ALTER TABLE nexus.chunk_embeddings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE nexus.chunk_embeddings FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY chunk_embeddings_tenant ON nexus.chunk_embeddings "
        "USING (org_id = nexus.current_org_id()) WITH CHECK (org_id = nexus.current_org_id())"
    )
    # The recorded vectors lived in Qdrant and are not here: re-embedding is required.
    op.execute("DELETE FROM nexus.version_embeddings")


def downgrade() -> None:
    op.execute("DROP TABLE nexus.chunk_embeddings")
    op.execute("DELETE FROM nexus.version_embeddings")
