"""SQLAlchemy models mirroring the migrations in ``alembic/versions``.

Migrations are written explicitly (RLS policies, triggers and checks need SQL);
these models are the typed access layer. ``tests/integration/test_schema_drift.py``
compares them with the migrated database so the two cannot silently diverge.
"""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, ENUM, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

SCHEMA = "nexus"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)
    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy reads this class attribute
        UUID: PG_UUID(as_uuid=True),
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        bytes: LargeBinary,
        str: Text,
    }


class OrgRole(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MANAGER = "manager"
    MEMBER = "member"
    VIEWER = "viewer"


class MembershipStatus(enum.StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class AuditDecision(enum.StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    NOT_APPLICABLE = "not_applicable"


class Classification(enum.StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class DocumentLifecycle(enum.StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETING = "deleting"
    DELETED = "deleted"


class DocFormat(enum.StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    HTML = "html"
    MARKDOWN = "markdown"
    CSV = "csv"


class ProcessingStatus(enum.StrEnum):
    UPLOADED = "uploaded"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    PARTIALLY_PROCESSED = "partially_processed"
    FAILED = "failed"


class PrincipalType(enum.StrEnum):
    USER = "user"
    GROUP = "group"
    DEPARTMENT = "department"
    ROLE = "role"


class Permission(enum.StrEnum):
    READ = "read"
    CONTRIBUTE = "contribute"
    MANAGE = "manage"


class GrantEffect(enum.StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class ChunkKind(enum.StrEnum):
    SECTION = "section"
    PASSAGE = "passage"
    TABLE = "table"
    TABLE_ROWS = "table_rows"


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD = "dead"


def _pg_enum(cls: type[enum.StrEnum], name: str) -> ENUM:
    return ENUM(
        cls,
        name=name,
        schema=SCHEMA,
        create_type=False,
        values_callable=lambda members: [m.value for m in members],
    )


ORG_ROLE = _pg_enum(OrgRole, "org_role")
MEMBERSHIP_STATUS = _pg_enum(MembershipStatus, "membership_status")
AUDIT_DECISION = _pg_enum(AuditDecision, "audit_decision")
CLASSIFICATION = _pg_enum(Classification, "classification")
DOCUMENT_LIFECYCLE = _pg_enum(DocumentLifecycle, "document_lifecycle")
DOC_FORMAT = _pg_enum(DocFormat, "doc_format")
PROCESSING_STATUS = _pg_enum(ProcessingStatus, "processing_status")
PRINCIPAL_TYPE = _pg_enum(PrincipalType, "principal_type")
PERMISSION = _pg_enum(Permission, "permission")
GRANT_EFFECT = _pg_enum(GrantEffect, "grant_effect")
CHUNK_KIND = _pg_enum(ChunkKind, "chunk_kind")
JOB_STATUS = _pg_enum(JobStatus, "job_status")


def _created() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    display_name: Mapped[str]
    avatar_url: Mapped[str | None]
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = _created()


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    acl_epoch: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="departments_org_id_id_key"),
        Index("departments_org_name_key", "org_id", func.lower(text("name")), unique=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    name: Mapped[str]
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        Index("memberships_user_id_idx", "user_id"),
        UniqueConstraint("org_id", "id", name="memberships_org_id_id_key"),
        UniqueConstraint("org_id", "user_id", name="memberships_org_id_user_id_key"),
        ForeignKeyConstraint(
            ["org_id", "department_id"],
            ["departments.org_id", "departments.id"],
            name="memberships_department_fkey",
            ondelete="SET NULL (department_id)",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[OrgRole] = mapped_column(ORG_ROLE)
    department_id: Mapped[UUID | None]
    status: Mapped[MembershipStatus] = mapped_column(
        MEMBERSHIP_STATUS, server_default=text("'active'::nexus.membership_status")
    )
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()


class Group(Base):
    __tablename__ = "groups"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="groups_org_id_id_key"),
        Index("groups_org_name_key", "org_id", func.lower(text("name")), unique=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    name: Mapped[str]
    description: Mapped[str] = mapped_column(server_default=text("''"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()


class GroupMember(Base):
    __tablename__ = "group_members"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "group_id"],
            ["groups.org_id", "groups.id"],
            name="group_members_group_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "membership_id"],
            ["memberships.org_id", "memberships.id"],
            name="group_members_membership_fkey",
            ondelete="CASCADE",
        ),
        Index("group_members_org_membership_idx", "org_id", "membership_id"),
    )

    org_id: Mapped[UUID]
    group_id: Mapped[UUID] = mapped_column(primary_key=True)
    membership_id: Mapped[UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = _created()


class Invitation(Base):
    __tablename__ = "invitations"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="invitations_org_id_id_key"),
        ForeignKeyConstraint(
            ["org_id", "department_id"],
            ["departments.org_id", "departments.id"],
            name="invitations_department_fkey",
            ondelete="SET NULL (department_id)",
        ),
        Index(
            "invitations_pending_email_key",
            "org_id",
            "email",
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    email: Mapped[str]
    role: Mapped[OrgRole] = mapped_column(ORG_ROLE)
    department_id: Mapped[UUID | None]
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    invited_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]
    accepted_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    revoked_at: Mapped[datetime | None]
    revoked_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("audit_events_org_id_idx", "org_id", text("id DESC")),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    org_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    actor_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[UUID | None]
    decision: Mapped[AuditDecision] = mapped_column(
        AUDIT_DECISION, server_default=text("'not_applicable'::nexus.audit_decision")
    )
    via_elevation: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    request_id: Mapped[str | None]
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _created()


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    session_hash: Mapped[bytes] = mapped_column(primary_key=True)
    first_seen_at: Mapped[datetime] = _created()


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[bytes]
    status_code: Mapped[int | None] = mapped_column(Integer)
    response: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = _created()


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="collections_org_id_id_key"),
        Index(
            "collections_org_name_key",
            "org_id",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    name: Mapped[str]
    description: Mapped[str] = mapped_column(server_default=text("''"))
    default_classification: Mapped[Classification] = mapped_column(
        CLASSIFICATION, server_default=text("'internal'::nexus.classification")
    )
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()
    archived_at: Mapped[datetime | None]


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="documents_org_id_id_key"),
        ForeignKeyConstraint(
            ["org_id", "collection_id"],
            ["collections.org_id", "collections.id"],
            name="documents_collection_fkey",
        ),
        ForeignKeyConstraint(
            ["org_id", "current_version_id"],
            ["document_versions.org_id", "document_versions.id"],
            name="documents_current_version_org_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["current_version_id", "id"],
            ["document_versions.id", "document_versions.document_id"],
            name="documents_current_version_same_document_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("documents_org_collection_idx", "org_id", "collection_id"),
        Index("documents_org_lifecycle_idx", "org_id", "lifecycle_status"),
        Index("documents_tags_idx", "tags", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    collection_id: Mapped[UUID]
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str]
    classification: Mapped[Classification] = mapped_column(CLASSIFICATION)
    inherit_collection_acl: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    lifecycle_status: Mapped[DocumentLifecycle] = mapped_column(
        DOCUMENT_LIFECYCLE, server_default=text("'active'::nexus.document_lifecycle")
    )
    current_version_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()
    archived_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="document_versions_org_id_id_key"),
        UniqueConstraint("id", "document_id", name="document_versions_id_document_key"),
        UniqueConstraint("document_id", "version_no", name="document_versions_document_no_key"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="document_versions_document_fkey",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("document_versions_org_sha256_idx", "org_id", "sha256"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    document_id: Mapped[UUID]
    version_no: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str]
    original_filename: Mapped[str]
    detected_format: Mapped[DocFormat] = mapped_column(DOC_FORMAT)
    detected_mime: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[bytes]
    processing_status: Mapped[ProcessingStatus] = mapped_column(
        PROCESSING_STATUS, server_default=text("'uploaded'::nexus.processing_status")
    )
    error_code: Mapped[str | None]
    page_count: Mapped[int | None] = mapped_column(Integer)
    extraction_meta: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    chunking_config: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    embedding_model: Mapped[str | None]
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    completed_at: Mapped[datetime | None]


class AccessGrant(Base):
    __tablename__ = "access_grants"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="access_grants_org_id_id_key"),
        ForeignKeyConstraint(
            ["org_id", "collection_id"],
            ["collections.org_id", "collections.id"],
            name="access_grants_collection_fkey",
        ),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="access_grants_document_fkey",
        ),
        Index(
            "access_grants_document_idx",
            "org_id",
            "document_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index(
            "access_grants_collection_idx",
            "org_id",
            "collection_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("access_grants_principal_idx", "org_id", "principal_type", "principal_id"),
        Index(
            "access_grants_active_principal_key",
            "org_id",
            func.coalesce(text("collection_id"), text("document_id")),
            "principal_type",
            "principal_id",
            "permission",
            "effect",
            unique=True,
            postgresql_where=text("revoked_at IS NULL AND principal_type <> 'role'"),
        ),
        Index(
            "access_grants_active_role_key",
            "org_id",
            func.coalesce(text("collection_id"), text("document_id")),
            "principal_role",
            "permission",
            "effect",
            unique=True,
            postgresql_where=text("revoked_at IS NULL AND principal_type = 'role'"),
        ),
        CheckConstraint(
            "(collection_id IS NULL) <> (document_id IS NULL)", "access_grants_one_resource"
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_by IS NULL)", "access_grants_revocation_pair"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    collection_id: Mapped[UUID | None]
    document_id: Mapped[UUID | None]
    principal_type: Mapped[PrincipalType] = mapped_column(PRINCIPAL_TYPE)
    principal_id: Mapped[UUID | None]
    principal_role: Mapped[OrgRole | None] = mapped_column(ORG_ROLE)
    permission: Mapped[Permission] = mapped_column(PERMISSION)
    effect: Mapped[GrantEffect] = mapped_column(GRANT_EFFECT)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    revoked_at: Mapped[datetime | None]
    revoked_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))


class AccessElevation(Base):
    __tablename__ = "access_elevations"
    __table_args__ = (
        UniqueConstraint("org_id", "id", name="access_elevations_org_id_id_key"),
        ForeignKeyConstraint(
            ["org_id", "collection_id"],
            ["collections.org_id", "collections.id"],
            name="access_elevations_collection_fkey",
        ),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="access_elevations_document_fkey",
        ),
        Index(
            "access_elevations_user_idx",
            "org_id",
            "user_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        CheckConstraint(
            "(collection_id IS NULL) <> (document_id IS NULL)", "access_elevations_one_resource"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    collection_id: Mapped[UUID | None]
    document_id: Mapped[UUID | None]
    reason: Mapped[str]
    granted_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    revoked_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    expiry_recorded: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="jobs_idempotency_key_key"),
        Index(
            "jobs_claim_idx", "priority", "run_after", postgresql_where=text("status = 'queued'")
        ),
        Index("jobs_lease_idx", "lease_expires_at", postgresql_where=text("status = 'running'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    kind: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    status: Mapped[JobStatus] = mapped_column(
        JOB_STATUS, server_default=text("'queued'::nexus.job_status")
    )
    priority: Mapped[int] = mapped_column(SmallInteger, server_default=text("100"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, server_default=text("5"))
    run_after: Mapped[datetime] = _created()
    lease_owner: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None]
    idempotency_key: Mapped[str | None]
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()
    finished_at: Mapped[datetime | None]


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        CheckConstraint("ordinal >= 0", name="chunks_ordinal_check"),
        CheckConstraint("length(text) > 0", name="chunks_text_check"),
        CheckConstraint("char_start >= 0", name="chunks_char_start_check"),
        CheckConstraint("token_count >= 0", name="chunks_token_count_check"),
        CheckConstraint("char_end >= char_start", name="chunks_span"),
        CheckConstraint(
            "(page_start IS NULL AND page_end IS NULL) "
            "OR (page_start IS NOT NULL AND page_end IS NOT NULL AND page_end >= page_start)",
            name="chunks_pages",
        ),
        UniqueConstraint("version_id", "ordinal", name="chunks_version_ordinal_key"),
        UniqueConstraint("org_id", "id", name="chunks_org_id_id_key"),
        ForeignKeyConstraint(
            ["org_id", "version_id"],
            ["document_versions.org_id", "document_versions.id"],
            name="chunks_version_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["version_id", "document_id"],
            ["document_versions.id", "document_versions.document_id"],
            name="chunks_document_fkey",
            ondelete="CASCADE",
        ),
        Index("chunks_org_version_idx", "org_id", "version_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    parent_chunk_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("chunks.id", ondelete="SET NULL")
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[ChunkKind] = mapped_column(CHUNK_KIND)
    text: Mapped[str] = mapped_column(Text)
    section_path: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    token_count: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[bytes]


class ChunkTerm(Base):
    __tablename__ = "chunk_terms"
    __table_args__ = (
        CheckConstraint("tf > 0", name="chunk_terms_tf_check"),
        ForeignKeyConstraint(
            ["org_id", "chunk_id"],
            ["chunks.org_id", "chunks.id"],
            name="chunk_terms_chunk_fkey",
            ondelete="CASCADE",
        ),
        Index(
            "chunk_terms_lookup_idx",
            "org_id",
            "term",
            "version_id",
            postgresql_include=["chunk_id", "tf"],
        ),
        Index("chunk_terms_version_idx", "org_id", "version_id"),
    )

    org_id: Mapped[UUID]
    chunk_id: Mapped[UUID] = mapped_column(
        ForeignKey("chunks.id", ondelete="CASCADE"), primary_key=True
    )
    version_id: Mapped[UUID]
    term: Mapped[str] = mapped_column(Text, primary_key=True)
    tf: Mapped[int] = mapped_column(Integer)


class PipelineStageRun(Base):
    __tablename__ = "pipeline_stage_runs"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="pipeline_stage_runs_attempt_check"),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'skipped')",
            name="pipeline_stage_runs_status_check",
        ),
        ForeignKeyConstraint(
            ["org_id", "version_id"],
            ["document_versions.org_id", "document_versions.id"],
            name="stage_runs_version_fkey",
            ondelete="CASCADE",
        ),
        Index("pipeline_stage_runs_version_idx", "org_id", "version_id", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    version_id: Mapped[UUID]
    job_id: Mapped[UUID | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    stage: Mapped[str]
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str]
    started_at: Mapped[datetime] = _created()
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None]
    metrics: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class RetrievalTrace(Base):
    __tablename__ = "retrieval_traces"
    __table_args__ = (
        CheckConstraint(
            "strategy IN ('dense', 'bm25', 'hybrid', 'hybrid_rerank')",
            name="retrieval_traces_strategy_check",
        ),
        CheckConstraint("latency_ms >= 0", name="retrieval_traces_latency_ms_check"),
        Index("retrieval_traces_user_idx", "org_id", "user_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    strategy: Mapped[str]
    query_hash: Mapped[bytes]
    params: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    stats: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    acl_epoch: Mapped[int] = mapped_column(BigInteger)
    latency_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created()


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        CheckConstraint("k BETWEEN 1 AND 50", name="evaluation_runs_k_check"),
        Index("evaluation_runs_org_idx", "org_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    dataset: Mapped[str]
    k: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    results: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _created()


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("length(btrim(title)) BETWEEN 1 AND 200", name="conversations_title_check"),
        UniqueConstraint("org_id", "id", name="conversations_org_id_id_key"),
        Index(
            "conversations_user_idx",
            "org_id",
            "user_id",
            text("updated_at DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str]
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()
    deleted_at: Mapped[datetime | None]


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="messages_role_check"),
        CheckConstraint(
            "answer_mode IN ('generated', 'evidence_only', 'abstained')",
            name="messages_answer_mode_check",
        ),
        CheckConstraint(
            "abstention_reason IN ('no_evidence', 'insufficient_evidence', "
            "'conflicting_evidence', 'validation_failed', 'provider_unavailable')",
            name="messages_abstention_reason_check",
        ),
        CheckConstraint(
            "status IN ('streaming', 'complete', 'failed', 'stopped')", name="messages_status_check"
        ),
        ForeignKeyConstraint(
            ["org_id", "conversation_id"],
            ["conversations.org_id", "conversations.id"],
            name="messages_conversation_fkey",
            ondelete="CASCADE",
        ),
        UniqueConstraint("org_id", "id", name="messages_org_id_id_key"),
        Index("messages_conversation_idx", "org_id", "conversation_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    role: Mapped[str]
    content: Mapped[str] = mapped_column(server_default="")
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    answer_mode: Mapped[str | None]
    abstention_reason: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="complete")
    provider: Mapped[str | None]
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    retrieval_trace_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("retrieval_traces.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created()


class MessageCitation(Base):
    __tablename__ = "message_citations"
    __table_args__ = (
        CheckConstraint(
            "support IN ('direct', 'inference', 'conflict', 'excerpt')",
            name="message_citations_support_check",
        ),
        ForeignKeyConstraint(
            ["org_id", "message_id"],
            ["messages.org_id", "messages.id"],
            name="citations_message_fkey",
            ondelete="CASCADE",
        ),
        Index("message_citations_message_idx", "org_id", "message_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
    message_id: Mapped[UUID]
    marker: Mapped[str]
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey("chunks.id", ondelete="CASCADE"))
    version_id: Mapped[UUID]
    document_id: Mapped[UUID]
    quote_start: Mapped[int | None] = mapped_column(Integer)
    quote_end: Mapped[int | None] = mapped_column(Integer)
    support: Mapped[str]


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("rating IN ('up', 'down')", name="feedback_rating_check"),
        CheckConstraint(
            "category IN ('incorrect', 'missing_citation', 'irrelevant', 'outdated', "
            "'permission_problem', 'other')",
            name="feedback_category_check",
        ),
        CheckConstraint("length(comment) <= 2000", name="feedback_comment_check"),
        ForeignKeyConstraint(
            ["org_id", "message_id"],
            ["messages.org_id", "messages.id"],
            name="feedback_message_fkey",
            ondelete="CASCADE",
        ),
        UniqueConstraint("message_id", "user_id", name="feedback_message_user_key"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
    message_id: Mapped[UUID]
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[str]
    category: Mapped[str | None]
    comment: Mapped[str | None]
    created_at: Mapped[datetime] = _created()


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('embedding', 'rerank', 'generation')", name="usage_events_kind_check"
        ),
        Index("usage_events_org_idx", "org_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    request_id: Mapped[str | None]
    kind: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default=text("0"))
    latency_ms: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = _created()


class Bookmark(Base):
    __tablename__ = "bookmarks"
    __table_args__ = (
        CheckConstraint("length(note) <= 500", name="bookmarks_note_check"),
        ForeignKeyConstraint(
            ["org_id", "document_id"],
            ["documents.org_id", "documents.id"],
            name="bookmarks_document_fkey",
            ondelete="CASCADE",
        ),
        UniqueConstraint("user_id", "document_id", name="bookmarks_user_document_key"),
        Index("bookmarks_user_idx", "org_id", "user_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    document_id: Mapped[UUID]
    note: Mapped[str | None]
    created_at: Mapped[datetime] = _created()


class VersionEmbedding(Base):
    """A version's vectors exist, verified, in one embedding model's collection (ADR-011)."""

    __tablename__ = "version_embeddings"
    __table_args__ = (
        CheckConstraint(
            "length(embedding_key) >= 1 AND length(embedding_key) <= 300",
            name="version_embeddings_embedding_key_check",
        ),
        CheckConstraint("dimensions > 0", name="version_embeddings_dimensions_check"),
        CheckConstraint("format_version > 0", name="version_embeddings_format_version_check"),
        CheckConstraint("chunk_count >= 0", name="version_embeddings_chunk_count_check"),
        ForeignKeyConstraint(
            ["org_id", "version_id"],
            ["document_versions.org_id", "document_versions.id"],
            name="version_embeddings_version_fkey",
            ondelete="CASCADE",
        ),
        Index("version_embeddings_org_key_idx", "org_id", "embedding_key"),
    )

    org_id: Mapped[UUID]
    version_id: Mapped[UUID] = mapped_column(primary_key=True)
    embedding_key: Mapped[str] = mapped_column(primary_key=True)
    provider: Mapped[str]
    model: Mapped[str]
    model_revision: Mapped[str]
    dimensions: Mapped[int] = mapped_column(Integer)
    format_version: Mapped[int] = mapped_column(Integer)
    chunk_count: Mapped[int] = mapped_column(Integer)
    embedded_at: Mapped[datetime] = _created()


class PgVector(UserDefinedType[Any]):
    """pgvector's ``vector`` type (schema ``extensions``), without a fixed dimension.

    Values are read and written as pgvector text (``[0.1,0.2]``) in explicit SQL; the ORM only
    declares the column so that the schema stays in step with the migrations."""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "extensions.vector"


# Let schema reflection (Alembic autogenerate, drift tests) recognise the column type.
ischema_names["vector"] = PgVector
ischema_names["extensions.vector"] = PgVector


class ChunkEmbedding(Base):
    """One chunk's vector for one embedding model identity (ADR-011, ADR-012)."""

    __tablename__ = "chunk_embeddings"
    __table_args__ = (
        CheckConstraint(
            "length(embedding_key) >= 1 AND length(embedding_key) <= 300",
            name="chunk_embeddings_embedding_key_check",
        ),
        CheckConstraint(
            "dimensions >= 1 AND dimensions <= 4096", name="chunk_embeddings_dimensions_check"
        ),
        CheckConstraint(
            "extensions.vector_dims(embedding) = dimensions",
            name="chunk_embeddings_dimensions_match",
        ),
        ForeignKeyConstraint(
            ["org_id", "chunk_id"],
            ["chunks.org_id", "chunks.id"],
            name="chunk_embeddings_chunk_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "version_id"],
            ["document_versions.org_id", "document_versions.id"],
            name="chunk_embeddings_version_fkey",
            ondelete="CASCADE",
        ),
        Index("chunk_embeddings_search_idx", "org_id", "embedding_key", "version_id"),
        Index("chunk_embeddings_version_idx", "version_id"),
        Index("chunk_embeddings_document_idx", "document_id"),
    )

    org_id: Mapped[UUID]
    chunk_id: Mapped[UUID] = mapped_column(primary_key=True)
    embedding_key: Mapped[str] = mapped_column(primary_key=True)
    document_id: Mapped[UUID]
    version_id: Mapped[UUID]
    dimensions: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[Any] = mapped_column(PgVector())
