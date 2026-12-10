"""Evaluation runs (Phase 5): stored metrics per dataset and strategy, no passage text."""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE nexus.evaluation_runs (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES nexus.users (id),
          dataset text NOT NULL,
          k integer NOT NULL CHECK (k BETWEEN 1 AND 50),
          params jsonb NOT NULL DEFAULT '{}'::jsonb,
          results jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX evaluation_runs_org_idx ON nexus.evaluation_runs (org_id, created_at DESC)"
    )
    op.execute("ALTER TABLE nexus.evaluation_runs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE nexus.evaluation_runs FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY evaluation_runs_tenant ON nexus.evaluation_runs "
        "USING (org_id = nexus.current_org_id()) WITH CHECK (org_id = nexus.current_org_id())"
    )


def downgrade() -> None:
    op.execute("DROP TABLE nexus.evaluation_runs")
