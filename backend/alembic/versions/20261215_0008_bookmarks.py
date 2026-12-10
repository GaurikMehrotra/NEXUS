"""Bookmarks (Phase 9)."""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE nexus.bookmarks (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL,
          user_id uuid NOT NULL REFERENCES nexus.users (id) ON DELETE CASCADE,
          document_id uuid NOT NULL,
          note text CHECK (length(note) <= 500),
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT bookmarks_document_fkey FOREIGN KEY (org_id, document_id)
            REFERENCES nexus.documents (org_id, id) ON DELETE CASCADE,
          CONSTRAINT bookmarks_user_document_key UNIQUE (user_id, document_id)
        )
    """)
    op.execute(
        "CREATE INDEX bookmarks_user_idx ON nexus.bookmarks (org_id, user_id, created_at DESC)"
    )
    op.execute("ALTER TABLE nexus.bookmarks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE nexus.bookmarks FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY bookmarks_tenant ON nexus.bookmarks "
        "USING (org_id = nexus.current_org_id()) WITH CHECK (org_id = nexus.current_org_id())"
    )


def downgrade() -> None:
    op.execute("DROP TABLE nexus.bookmarks")
