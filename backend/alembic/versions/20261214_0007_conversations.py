"""Conversations, messages, citations, feedback and usage (Phase 6).

Citations are written only after server-side validation (ADR-009). Messages keep the
validated structured answer; history is re-authorized on every read.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "nexus.current_org_id()"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE nexus.conversations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES nexus.users (id),
          title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          deleted_at timestamptz,
          CONSTRAINT conversations_org_id_id_key UNIQUE (org_id, id)
        )
    """)
    op.execute(
        "CREATE INDEX conversations_user_idx ON nexus.conversations "
        "(org_id, user_id, updated_at DESC) WHERE deleted_at IS NULL"
    )
    op.execute("""
        CREATE TABLE nexus.messages (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL,
          conversation_id uuid NOT NULL,
          role text NOT NULL CHECK (role IN ('user', 'assistant')),
          content text NOT NULL DEFAULT '',
          answer jsonb,
          answer_mode text CHECK (answer_mode IN ('generated', 'evidence_only', 'abstained')),
          abstention_reason text CHECK (abstention_reason IN
            ('no_evidence', 'insufficient_evidence', 'conflicting_evidence',
             'validation_failed', 'provider_unavailable')),
          status text NOT NULL DEFAULT 'complete'
            CHECK (status IN ('streaming', 'complete', 'failed', 'stopped')),
          provider text,
          model text,
          prompt_version text,
          input_tokens integer,
          output_tokens integer,
          cost_usd numeric(12, 6),
          latency_ms integer,
          retrieval_trace_id uuid REFERENCES nexus.retrieval_traces (id) ON DELETE SET NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT messages_conversation_fkey FOREIGN KEY (org_id, conversation_id)
            REFERENCES nexus.conversations (org_id, id) ON DELETE CASCADE,
          CONSTRAINT messages_org_id_id_key UNIQUE (org_id, id)
        )
    """)
    op.execute(
        "CREATE INDEX messages_conversation_idx ON nexus.messages "
        "(org_id, conversation_id, created_at)"
    )
    op.execute("""
        CREATE TABLE nexus.message_citations (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL,
          message_id uuid NOT NULL,
          marker text NOT NULL,
          chunk_id uuid NOT NULL REFERENCES nexus.chunks (id) ON DELETE CASCADE,
          version_id uuid NOT NULL,
          document_id uuid NOT NULL,
          quote_start integer,
          quote_end integer,
          support text NOT NULL CHECK (support IN ('direct', 'inference', 'conflict', 'excerpt')),
          CONSTRAINT citations_message_fkey FOREIGN KEY (org_id, message_id)
            REFERENCES nexus.messages (org_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX message_citations_message_idx ON nexus.message_citations (org_id, message_id)"
    )
    op.execute("""
        CREATE TABLE nexus.feedback (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL,
          message_id uuid NOT NULL,
          user_id uuid NOT NULL REFERENCES nexus.users (id),
          rating text NOT NULL CHECK (rating IN ('up', 'down')),
          category text CHECK (category IN ('incorrect', 'missing_citation', 'irrelevant',
                                            'outdated', 'permission_problem', 'other')),
          comment text CHECK (length(comment) <= 2000),
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT feedback_message_fkey FOREIGN KEY (org_id, message_id)
            REFERENCES nexus.messages (org_id, id) ON DELETE CASCADE,
          CONSTRAINT feedback_message_user_key UNIQUE (message_id, user_id)
        )
    """)
    op.execute("""
        CREATE TABLE nexus.usage_events (
          id uuid PRIMARY KEY,
          org_id uuid NOT NULL REFERENCES nexus.organizations (id) ON DELETE CASCADE,
          user_id uuid NOT NULL REFERENCES nexus.users (id),
          request_id text,
          kind text NOT NULL CHECK (kind IN ('embedding', 'rerank', 'generation')),
          provider text NOT NULL,
          model text NOT NULL,
          input_tokens integer NOT NULL DEFAULT 0,
          output_tokens integer NOT NULL DEFAULT 0,
          cost_usd numeric(12, 6) NOT NULL DEFAULT 0,
          latency_ms integer NOT NULL DEFAULT 0,
          created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX usage_events_org_idx ON nexus.usage_events (org_id, created_at DESC)")
    for table in ("conversations", "messages", "message_citations", "feedback", "usage_events"):
        op.execute(f"ALTER TABLE nexus.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE nexus.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_tenant ON nexus.{table} "
            f"USING (org_id = {ORG}) WITH CHECK (org_id = {ORG})"
        )


def downgrade() -> None:
    for table in ("usage_events", "feedback", "message_citations", "messages", "conversations"):
        op.execute(f"DROP TABLE nexus.{table}")
