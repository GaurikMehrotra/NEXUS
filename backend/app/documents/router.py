"""Collections, documents, versions and downloads (Phase 3).

Reading is decided by the SQL access engine (docs/security/authorization.md):
listings show documents the caller can read, plus metadata of documents they can
manage but not read (the "managed but not readable" state). Anything else is 404.
"""

from __future__ import annotations

import contextlib
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, File, Form, Header, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, any_, func, literal, or_, select, tuple_
from sqlalchemy.exc import IntegrityError

from app.access import engine
from app.api.common import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    InputModel,
    Page,
    check_if_match,
    decode_cursor,
    encode_cursor,
    etag_for,
)
from app.audit import service as audit
from app.auth.dependencies import Authenticated
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.db.errors import violated_constraint
from app.db.models import (
    AccessGrant,
    Classification,
    Collection,
    DocFormat,
    Document,
    DocumentLifecycle,
    DocumentVersion,
    GrantEffect,
    OrgRole,
    Permission,
    PrincipalType,
    ProcessingStatus,
    User,
)
from app.documents import validation
from app.jobs.queue import enqueue
from app.orgs.access import OrgSession, forbidden, not_found, org_transaction

router = APIRouter(prefix="/orgs", tags=["documents"])

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=512)]
IfMatch = Annotated[str | None, Header(alias="If-Match")]

MAX_TAGS = 20
MAX_TAG_LENGTH = 40


def _now() -> datetime:
    return datetime.now(UTC)


def clean_tags(tags: list[str]) -> list[str]:
    cleaned: list[str] = []
    for tag in tags:
        value = " ".join(tag.split()).lower()
        if not value:
            continue
        if len(value) > MAX_TAG_LENGTH:
            raise ValueError(f"A tag can have at most {MAX_TAG_LENGTH} characters.")
        if value not in cleaned:
            cleaned.append(value)
    if len(cleaned) > MAX_TAGS:
        raise ValueError(f"A document can have at most {MAX_TAGS} tags.")
    return cleaned


# --- collections ---------------------------------------------------------------------


class CollectionCreate(InputModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    default_classification: Classification = Classification.INTERNAL


class CollectionUpdate(InputModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    default_classification: Classification | None = None


class CollectionOut(BaseModel):
    id: UUID
    name: str
    description: str
    default_classification: Classification
    archived: bool
    document_count: int
    created_at: datetime
    updated_at: datetime
    can_manage: bool
    can_contribute: bool


def _name_taken() -> ProblemError:
    return ProblemError(409, "A collection with this name already exists.", type_="name-taken")


async def _document_counts(ctx: OrgSession, collection_ids: list[UUID]) -> dict[UUID, int]:
    """Readable documents for everyone; admins count all non-deleted documents (they manage
    them), so counts never reveal documents a non-admin cannot see (§7)."""
    if not collection_ids:
        return {}
    visible = (
        Document.lifecycle_status.in_([DocumentLifecycle.ACTIVE, DocumentLifecycle.ARCHIVED])
        if ctx.is_admin
        else and_(
            Document.lifecycle_status == DocumentLifecycle.ACTIVE,
            engine.visible_expr(ctx.user.id),
        )
    )
    rows = await ctx.session.execute(
        select(Document.collection_id, func.count())
        .where(Document.org_id == ctx.org_id, Document.collection_id.in_(collection_ids), visible)
        .group_by(Document.collection_id)
    )
    return {collection_id: int(count) for collection_id, count in rows}


async def _collection_out(
    ctx: OrgSession, collection: Collection, counts: dict[UUID, int] | None = None
) -> CollectionOut:
    if counts is None:
        counts = await _document_counts(ctx, [collection.id])
    return CollectionOut(
        id=collection.id,
        name=collection.name,
        description=collection.description,
        default_classification=collection.default_classification,
        archived=collection.archived_at is not None,
        document_count=counts.get(collection.id, 0),
        created_at=collection.created_at,
        updated_at=collection.updated_at,
        can_manage=await engine.collection_can(ctx, collection.id, Permission.MANAGE),
        can_contribute=await engine.collection_can(ctx, collection.id, Permission.CONTRIBUTE),
    )


@router.get("/{org_id}/collections", response_model=Page[CollectionOut])
async def list_collections(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    include_archived: bool = False,
    limit: Limit = DEFAULT_PAGE_SIZE,
    cursor: Cursor = None,
) -> Page[CollectionOut]:
    async with org_transaction(request, user, org_id) as ctx:
        query = select(Collection).where(Collection.org_id == org_id)
        if not include_archived:
            query = query.where(Collection.archived_at.is_(None))
        if not ctx.is_admin:
            sees_documents = (
                select(Document.id)
                .where(
                    Document.collection_id == Collection.id,
                    Document.org_id == Collection.org_id,
                    engine.visible_expr(user.id),
                )
                .exists()
            )
            query = query.where(
                or_(
                    func.nexus.can_manage_collection(user.id, Collection.id),
                    func.nexus.can_contribute_collection(user.id, Collection.id),
                    sees_documents,
                )
            )
        after = decode_cursor(cursor, [str, UUID])
        if after:
            query = query.where(
                tuple_(func.lower(Collection.name), Collection.id) > tuple_(after[0], after[1])
            )
        rows = list(
            (
                await ctx.session.scalars(
                    query.order_by(func.lower(Collection.name), Collection.id).limit(limit + 1)
                )
            ).all()
        )
        page = rows[:limit]
        counts = await _document_counts(ctx, [c.id for c in page])
        return Page[CollectionOut](
            items=[await _collection_out(ctx, c, counts) for c in page],
            next_cursor=(
                encode_cursor([rows[limit - 1].name.lower(), str(rows[limit - 1].id)])
                if len(rows) > limit
                else None
            ),
        )


@router.post(
    "/{org_id}/collections", status_code=status.HTTP_201_CREATED, response_model=CollectionOut
)
async def create_collection(
    request: Request, user: Authenticated, org_id: UUID, body: CollectionCreate
) -> CollectionOut:
    async with org_transaction(request, user, org_id) as ctx:
        if ctx.membership.role not in {OrgRole.OWNER, OrgRole.ADMIN, OrgRole.MANAGER}:
            raise forbidden("Only owners, admins and managers can create collections.")
        collection = Collection(
            id=uuid7(),
            org_id=org_id,
            name=body.name,
            description=body.description,
            default_classification=body.default_classification,
            created_by=user.id,
        )
        ctx.session.add(collection)
        try:
            await ctx.session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == "collections_org_name_key":
                raise _name_taken() from exc
            raise
        # The creator becomes a collection manager (authorization.md §2) and can add to it.
        for permission in (Permission.MANAGE, Permission.CONTRIBUTE):
            ctx.session.add(
                AccessGrant(
                    id=uuid7(),
                    org_id=org_id,
                    collection_id=collection.id,
                    principal_type=PrincipalType.USER,
                    principal_id=user.id,
                    permission=permission,
                    effect=GrantEffect.ALLOW,
                    created_by=user.id,
                )
            )
        await ctx.session.flush()
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="collection.created",
            target_type="collection",
            target_id=collection.id,
            metadata={"name": body.name, "default_classification": body.default_classification},
        )
        await ctx.session.refresh(collection)
        return await _collection_out(ctx, collection)


@router.get("/{org_id}/collections/{collection_id}", response_model=CollectionOut)
async def get_collection(
    request: Request, user: Authenticated, org_id: UUID, collection_id: UUID, response: Response
) -> CollectionOut:
    async with org_transaction(request, user, org_id) as ctx:
        collection = await engine.load_collection(ctx, collection_id)
        response.headers["ETag"] = etag_for(collection.id, collection.updated_at)
        return await _collection_out(ctx, collection)


@router.patch("/{org_id}/collections/{collection_id}", response_model=CollectionOut)
async def update_collection(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    collection_id: UUID,
    body: CollectionUpdate,
    response: Response,
    if_match: IfMatch = None,
) -> CollectionOut:
    changes = body.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise ProblemError(422, "Fields cannot be null.")
    async with org_transaction(request, user, org_id) as ctx:
        collection = await engine.load_collection(ctx, collection_id, Permission.MANAGE)
        check_if_match(if_match, etag_for(collection.id, collection.updated_at))
        before = {key: str(getattr(collection, key)) for key in changes}
        for field, value in changes.items():
            setattr(collection, field, value)
        if changes:
            collection.updated_at = _now()
            try:
                await ctx.session.flush()
            except IntegrityError as exc:
                if violated_constraint(exc) == "collections_org_name_key":
                    raise _name_taken() from exc
                raise
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="collection.updated",
                target_type="collection",
                target_id=collection.id,
                metadata={"before": before, "after": {k: str(v) for k, v in changes.items()}},
            )
        response.headers["ETag"] = etag_for(collection.id, collection.updated_at)
        return await _collection_out(ctx, collection)


@router.post("/{org_id}/collections/{collection_id}/archive", response_model=CollectionOut)
@router.post("/{org_id}/collections/{collection_id}/restore", response_model=CollectionOut)
async def set_collection_archived(
    request: Request, user: Authenticated, org_id: UUID, collection_id: UUID
) -> CollectionOut:
    archive = request.url.path.endswith("/archive")
    async with org_transaction(request, user, org_id) as ctx:
        collection = await engine.load_collection(ctx, collection_id, Permission.MANAGE)
        if (collection.archived_at is not None) == archive:
            return await _collection_out(ctx, collection)
        collection.archived_at = _now() if archive else None
        collection.updated_at = _now()
        try:
            await ctx.session.flush()
        except IntegrityError as exc:  # restoring into a name that is now taken
            if violated_constraint(exc) == "collections_org_name_key":
                raise _name_taken() from exc
            raise
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="collection.archived" if archive else "collection.restored",
            target_type="collection",
            target_id=collection.id,
        )
        return await _collection_out(ctx, collection)


@router.delete("/{org_id}/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(
    request: Request, user: Authenticated, org_id: UUID, collection_id: UUID
) -> Response:
    """Only an empty collection can be deleted; documents are moved or deleted first."""
    async with org_transaction(request, user, org_id) as ctx:
        collection = await engine.load_collection(ctx, collection_id, Permission.MANAGE)
        remaining = await ctx.session.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.org_id == org_id, Document.collection_id == collection_id)
        )
        if remaining:
            raise ProblemError(
                409,
                "The collection still contains documents. Move or delete them first.",
                type_="collection-not-empty",
            )
        await ctx.session.execute(
            AccessGrant.__table__.delete().where(  # type: ignore[attr-defined]
                AccessGrant.org_id == org_id, AccessGrant.collection_id == collection_id
            )
        )
        await ctx.session.delete(collection)
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="collection.deleted",
            target_type="collection",
            target_id=collection_id,
            metadata={"name": collection.name},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- documents -------------------------------------------------------------------------


class VersionOut(BaseModel):
    id: UUID
    version_no: int
    original_filename: str
    detected_format: DocFormat
    detected_mime: str
    size_bytes: int
    sha256: str
    processing_status: ProcessingStatus
    error_code: str | None
    page_count: int | None
    uploaded_by: UUID
    created_at: datetime
    completed_at: datetime | None
    is_current: bool


class AccessOut(BaseModel):
    readable: bool
    contributable: bool
    manageable: bool


class DocumentOut(BaseModel):
    id: UUID
    collection_id: UUID
    collection_name: str
    title: str
    classification: Classification
    inherit_collection_acl: bool
    tags: list[str]
    lifecycle_status: DocumentLifecycle
    owner_user_id: UUID
    owner_name: str
    created_at: datetime
    updated_at: datetime
    current_version: VersionOut | None
    latest_version: VersionOut | None
    access: AccessOut


class DocumentUpdate(InputModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    tags: list[str] | None = None
    classification: Classification | None = None
    inherit_collection_acl: bool | None = None
    collection_id: UUID | None = None

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else clean_tags(value)


def _version_out(version: DocumentVersion, current_id: UUID | None) -> VersionOut:
    return VersionOut(
        id=version.id,
        version_no=version.version_no,
        original_filename=version.original_filename,
        detected_format=version.detected_format,
        detected_mime=version.detected_mime,
        size_bytes=version.size_bytes,
        sha256=version.sha256.hex(),
        processing_status=version.processing_status,
        error_code=version.error_code,
        page_count=version.page_count,
        uploaded_by=version.uploaded_by,
        created_at=version.created_at,
        completed_at=version.completed_at,
        is_current=version.id == current_id,
    )


async def _documents_out(
    ctx: OrgSession,
    documents: list[Document],
    access: dict[UUID, engine.DocumentAccess] | None = None,
) -> list[DocumentOut]:
    if not documents:
        return []
    ids = [d.id for d in documents]
    latest_no = (
        select(func.max(DocumentVersion.version_no))
        .where(DocumentVersion.document_id == Document.id)
        .correlate(Document)
        .scalar_subquery()
    )
    current_ids = [d.current_version_id for d in documents if d.current_version_id]
    version_rows = (
        await ctx.session.scalars(
            select(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(
                DocumentVersion.org_id == ctx.org_id,
                DocumentVersion.document_id.in_(ids),
                or_(DocumentVersion.version_no == latest_no, DocumentVersion.id.in_(current_ids)),
            )
        )
    ).all()
    by_id = {v.id: v for v in version_rows}
    latest: dict[UUID, DocumentVersion] = {}
    for version in version_rows:
        if (
            version.document_id not in latest
            or version.version_no > latest[version.document_id].version_no
        ):
            latest[version.document_id] = version
    names = dict(
        (
            await ctx.session.execute(
                select(User.id, User.display_name).where(
                    User.id.in_({d.owner_user_id for d in documents})
                )
            )
        ).all()
    )
    collections = dict(
        (
            await ctx.session.execute(
                select(Collection.id, Collection.name).where(
                    Collection.id.in_({d.collection_id for d in documents})
                )
            )
        ).all()
    )
    out: list[DocumentOut] = []
    for document in documents:
        flags = access[document.id] if access else await engine.document_access(ctx, document.id)
        current = by_id.get(document.current_version_id) if document.current_version_id else None
        newest = latest.get(document.id)
        out.append(
            DocumentOut(
                id=document.id,
                collection_id=document.collection_id,
                collection_name=collections.get(document.collection_id, ""),
                title=document.title,
                classification=document.classification,
                inherit_collection_acl=document.inherit_collection_acl,
                tags=list(document.tags),
                lifecycle_status=document.lifecycle_status,
                owner_user_id=document.owner_user_id,
                owner_name=names.get(document.owner_user_id, ""),
                created_at=document.created_at,
                updated_at=document.updated_at,
                current_version=_version_out(current, document.current_version_id)
                if current
                else None,
                latest_version=_version_out(newest, document.current_version_id)
                if newest
                else None,
                access=AccessOut(
                    readable=flags.readable,
                    contributable=flags.contributable,
                    manageable=flags.manageable,
                ),
            )
        )
    return out


SortField = Literal["updated_at", "created_at", "title"]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/{org_id}/documents", response_model=Page[DocumentOut])
async def list_documents(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    q: Annotated[str | None, Query(max_length=200)] = None,
    collection_id: UUID | None = None,
    classification: Classification | None = None,
    lifecycle: DocumentLifecycle = DocumentLifecycle.ACTIVE,
    processing_status: ProcessingStatus | None = None,
    tag: Annotated[str | None, Query(max_length=MAX_TAG_LENGTH)] = None,
    sort: SortField = "updated_at",
    direction: Literal["asc", "desc"] = "desc",
    limit: Limit = DEFAULT_PAGE_SIZE,
    cursor: Cursor = None,
) -> Page[DocumentOut]:
    """Documents the caller can read or manage. Searching matches titles of those
    documents only, so a title the caller cannot see can never be found (AZ-03)."""
    if lifecycle in {DocumentLifecycle.DELETING, DocumentLifecycle.DELETED}:
        raise ProblemError(422, "Deleted documents cannot be listed.")
    async with org_transaction(request, user, org_id) as ctx:
        query = select(Document).where(
            Document.org_id == org_id,
            Document.lifecycle_status == lifecycle,
            engine.visible_expr(user.id),
        )
        if q:
            query = query.where(Document.title.ilike(f"%{_escape_like(q.strip())}%", escape="\\"))
        if collection_id:
            query = query.where(Document.collection_id == collection_id)
        if classification:
            query = query.where(Document.classification == classification)
        if tag:
            query = query.where(literal(tag.strip().lower()) == any_(Document.tags))
        if processing_status:
            newest_status = (
                select(DocumentVersion.processing_status)
                .where(DocumentVersion.document_id == Document.id)
                .order_by(DocumentVersion.version_no.desc())
                .limit(1)
                .correlate(Document)
                .scalar_subquery()
            )
            query = query.where(newest_status == processing_status)

        sort_column = {
            "updated_at": Document.updated_at,
            "created_at": Document.created_at,
            "title": func.lower(Document.title),
        }[sort]
        cursor_types: list[type] = [str if sort == "title" else datetime, UUID]
        after = decode_cursor(cursor, cursor_types)
        if after:
            compare = tuple_(sort_column, Document.id)
            marker = tuple_(after[0], after[1])
            query = query.where(compare > marker if direction == "asc" else compare < marker)
        ordering = (
            (sort_column.asc(), Document.id.asc())
            if direction == "asc"
            else (sort_column.desc(), Document.id.desc())
        )
        rows = list((await ctx.session.scalars(query.order_by(*ordering).limit(limit + 1))).all())
        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit:
            last = page[-1]
            marker_value = {
                "updated_at": last.updated_at.isoformat(),
                "created_at": last.created_at.isoformat(),
                "title": last.title.lower(),
            }[sort]
            next_cursor = encode_cursor([marker_value, str(last.id)])
        return Page[DocumentOut](items=await _documents_out(ctx, page), next_cursor=next_cursor)


@router.get("/{org_id}/documents/{document_id}", response_model=DocumentOut)
async def get_document(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID, response: Response
) -> DocumentOut:
    async with org_transaction(request, user, org_id) as ctx:
        document, access = await engine.load_document(ctx, document_id)
        response.headers["ETag"] = etag_for(document.id, document.updated_at)
        return (await _documents_out(ctx, [document], {document.id: access}))[0]


@router.patch("/{org_id}/documents/{document_id}", response_model=DocumentOut)
async def update_document(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    document_id: UUID,
    body: DocumentUpdate,
    response: Response,
    if_match: IfMatch = None,
) -> DocumentOut:
    """Rename, tag, reclassify or move. Changes that alter who can read the document
    pass the self-grant guard: they cannot give the actor read access (AZ-15)."""
    changes = body.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise ProblemError(422, "Fields cannot be null.")
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id, Permission.MANAGE, lock=True)
        check_if_match(if_match, etag_for(document.id, document.updated_at))
        if document.lifecycle_status is not DocumentLifecycle.ACTIVE and changes:
            raise ProblemError(409, "Restore the document before changing it.", type_="not-active")
        if "collection_id" in changes and changes["collection_id"] != document.collection_id:
            target = await engine.load_collection(ctx, changes["collection_id"])
            if target.archived_at is not None:
                raise ProblemError(409, "The target collection is archived.", type_="archived")
            if not await engine.collection_can(ctx, target.id, Permission.CONTRIBUTE) and not (
                await engine.collection_can(ctx, target.id, Permission.MANAGE)
            ):
                raise forbidden("You cannot add documents to that collection.")
        before = {
            key: ",".join(document.tags) if key == "tags" else str(getattr(document, key))
            for key in changes
        }
        async with engine.self_grant_guard(ctx):
            for field, value in changes.items():
                setattr(document, field, value)
            if changes:
                document.updated_at = _now()
                await ctx.session.flush()
        if changes:
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="document.updated",
                target_type="document",
                target_id=document.id,
                metadata={"fields": ",".join(sorted(changes)), "before": before},
            )
        response.headers["ETag"] = etag_for(document.id, document.updated_at)
        return (await _documents_out(ctx, [document]))[0]


@router.post("/{org_id}/documents/{document_id}/archive", response_model=DocumentOut)
@router.post("/{org_id}/documents/{document_id}/restore", response_model=DocumentOut)
async def set_document_archived(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID
) -> DocumentOut:
    archive = request.url.path.endswith("/archive")
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id, Permission.MANAGE, lock=True)
        wanted = DocumentLifecycle.ARCHIVED if archive else DocumentLifecycle.ACTIVE
        if document.lifecycle_status is not wanted:
            if document.lifecycle_status not in {
                DocumentLifecycle.ACTIVE,
                DocumentLifecycle.ARCHIVED,
            }:
                raise ProblemError(409, "The document is being deleted.", type_="not-active")
            # Lifecycle changes no permission rule: whoever could read the document
            # before it was archived can read it again, nobody else gains anything.
            document.lifecycle_status = wanted
            document.archived_at = _now() if archive else None
            document.updated_at = _now()
            await ctx.session.flush()
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="document.archived" if archive else "document.restored",
                target_type="document",
                target_id=document.id,
            )
        return (await _documents_out(ctx, [document]))[0]


@router.delete("/{org_id}/documents/{document_id}", status_code=status.HTTP_202_ACCEPTED)
async def delete_document(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID
) -> dict[str, str]:
    """Permanent deletion: the document is tombstoned at once (never readable again) and
    a purge job removes chunks, index entries and stored objects. Members can archive
    their own documents but cannot permanently delete them (authorization.md §2)."""
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id, Permission.MANAGE, lock=True)
        if ctx.membership.role not in {OrgRole.OWNER, OrgRole.ADMIN, OrgRole.MANAGER}:
            raise forbidden("Only owners, admins and managers can permanently delete documents.")
        if document.lifecycle_status in {DocumentLifecycle.DELETING, DocumentLifecycle.DELETED}:
            return {"status": "deleting"}
        document.lifecycle_status = DocumentLifecycle.DELETING
        document.deleted_at = _now()
        document.updated_at = _now()
        await ctx.session.flush()
        await enqueue(
            ctx.session,
            org_id=org_id,
            kind="purge_document",
            payload={"document_id": str(document.id), "requested_by": str(user.id)},
            idempotency_key=f"purge:{document.id}",
            priority=50,
        )
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="document.deleted",
            target_type="document",
            target_id=document.id,
        )
    return {"status": "deleting"}


# --- uploads -------------------------------------------------------------------------------


def _storage_key(org_id: UUID, document_id: UUID, version_no: int) -> str:
    """Server-generated; the client's filename never reaches the object store."""
    return f"orgs/{org_id}/documents/{document_id}/v{version_no}-{uuid7().hex}"


async def _visible_duplicates(
    ctx: OrgSession, sha256: bytes, *, exclude_document: UUID | None = None
) -> list[dict[str, str]]:
    query = (
        select(Document.id, Document.title)
        .join(
            DocumentVersion,
            and_(
                DocumentVersion.org_id == Document.org_id,
                DocumentVersion.document_id == Document.id,
            ),
        )
        .where(
            Document.org_id == ctx.org_id,
            DocumentVersion.sha256 == sha256,
            Document.lifecycle_status.in_([DocumentLifecycle.ACTIVE, DocumentLifecycle.ARCHIVED]),
            engine.visible_expr(ctx.user.id),
        )
        .distinct()
        .limit(5)
    )
    if exclude_document:
        query = query.where(Document.id != exclude_document)
    # Only documents the caller may see are named: a duplicate elsewhere is not disclosed.
    return [
        {"document_id": str(document_id), "title": title}
        for document_id, title in (await ctx.session.execute(query))
    ]


async def _receive(
    request: Request, file: UploadFile
) -> tuple[Path, validation.StoredUpload, str, validation.Detected]:
    settings = request.app.state.resources.settings
    filename = validation.sanitize_filename(file.filename)
    directory = Path(tempfile.mkdtemp(prefix="nexus-upload-"))
    destination = directory / "upload"

    def work() -> tuple[validation.StoredUpload, validation.Detected]:
        upload = validation.spool_upload(
            file.file, destination, max_bytes=settings.max_upload_bytes
        )
        return upload, validation.detect_format(upload, filename)

    try:
        upload, detected = await to_thread.run_sync(work)
    except BaseException:
        _cleanup(directory)
        raise
    return directory, upload, filename, detected


def _cleanup(directory: Path) -> None:
    for child in directory.iterdir():
        child.unlink(missing_ok=True)
    directory.rmdir()


async def _store_version(
    ctx: OrgSession,
    request: Request,
    *,
    document: Document,
    upload: validation.StoredUpload,
    filename: str,
    detected: validation.Detected,
) -> DocumentVersion:
    """Create the version row, store the object and queue ingestion, atomically.

    The object is written before commit; if the transaction later fails the object
    is removed (best effort), and a stray key is unreachable anyway because the key
    is only recorded on a committed row.
    """
    next_no = (
        await ctx.session.scalar(
            select(func.coalesce(func.max(DocumentVersion.version_no), 0)).where(
                DocumentVersion.document_id == document.id
            )
        )
        or 0
    ) + 1
    version = DocumentVersion(
        id=uuid7(),
        org_id=ctx.org_id,
        document_id=document.id,
        version_no=next_no,
        storage_key=_storage_key(ctx.org_id, document.id, next_no),
        original_filename=filename,
        detected_format=detected.format,
        detected_mime=detected.mime,
        size_bytes=upload.size,
        sha256=upload.sha256,
        processing_status=ProcessingStatus.QUEUED,
        uploaded_by=ctx.user.id,
    )
    ctx.session.add(version)
    await ctx.session.flush()
    storage = request.app.state.resources.storage
    try:
        await storage.put(version.storage_key, upload.path, content_type="application/octet-stream")
    except Exception as exc:
        raise ProblemError(
            503, "The file could not be stored. Try again.", type_="storage-unavailable"
        ) from exc
    await enqueue(
        ctx.session,
        org_id=ctx.org_id,
        kind="ingest_version",
        payload={"document_id": str(document.id), "version_id": str(version.id)},
        idempotency_key=f"ingest:{version.id}",
    )
    return version


@router.post("/{org_id}/documents", status_code=status.HTTP_201_CREATED, response_model=DocumentOut)
async def upload_document(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[UUID, Form()],
    title: Annotated[str | None, Form(max_length=300)] = None,
    classification: Annotated[Classification | None, Form()] = None,
    tags: Annotated[str | None, Form(max_length=1000)] = None,
    allow_duplicate: Annotated[bool, Form()] = False,
) -> DocumentOut:
    """Upload a new document (its first version). One request per file; the web client
    sends several in parallel for bulk uploads."""
    try:
        parsed_tags = clean_tags((tags or "").split(",")) if tags else []
    except ValueError as exc:
        raise ProblemError(422, str(exc)) from exc
    directory, upload, filename, detected = await _receive(request, file)
    stored_key: str | None = None
    try:
        async with org_transaction(request, user, org_id) as ctx:
            collection = await engine.load_collection(ctx, collection_id, Permission.CONTRIBUTE)
            if collection.archived_at is not None:
                raise ProblemError(409, "The collection is archived.", type_="archived")
            duplicates = await _visible_duplicates(ctx, upload.sha256)
            if duplicates and not allow_duplicate:
                raise ProblemError(
                    409,
                    "A document with identical content already exists. Upload again with "
                    "allow_duplicate to keep both.",
                    type_="duplicate-document",
                    extensions={"duplicates": duplicates},
                )
            document = Document(
                id=uuid7(),
                org_id=org_id,
                collection_id=collection.id,
                owner_user_id=user.id,
                title=(title or Path(filename).stem)[:300].strip() or "Untitled",
                classification=classification or collection.default_classification,
                inherit_collection_acl=True,
                tags=parsed_tags,
            )
            ctx.session.add(document)
            await ctx.session.flush()
            version = await _store_version(
                ctx, request, document=document, upload=upload, filename=filename, detected=detected
            )
            stored_key = version.storage_key
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="document.uploaded",
                target_type="document",
                target_id=document.id,
                metadata={
                    "version_id": version.id,
                    "format": detected.format.value,
                    "size_bytes": upload.size,
                    "classification": document.classification.value,
                    "duplicate_override": bool(duplicates),
                },
            )
            await ctx.session.refresh(document)
            return (await _documents_out(ctx, [document]))[0]
    except BaseException:
        if stored_key is not None:
            await _discard(request, stored_key)
        raise
    finally:
        _cleanup(directory)


async def _discard(request: Request, key: str) -> None:
    with contextlib.suppress(Exception):  # best effort; an unreferenced key is unreachable
        await request.app.state.resources.storage.delete(key)


@router.post(
    "/{org_id}/documents/{document_id}/versions",
    status_code=status.HTTP_201_CREATED,
    response_model=VersionOut,
)
async def upload_version(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    document_id: UUID,
    file: Annotated[UploadFile, File()],
    allow_duplicate: Annotated[bool, Form()] = False,
) -> VersionOut:
    """Upload a new version. The current version keeps serving until the new one
    completes processing (AZ-13)."""
    directory, upload, filename, detected = await _receive(request, file)
    stored_key: str | None = None
    try:
        async with org_transaction(request, user, org_id) as ctx:
            document, _ = await engine.load_document(
                ctx, document_id, Permission.CONTRIBUTE, lock=True
            )
            duplicates = await _visible_duplicates(ctx, upload.sha256)
            if duplicates and not allow_duplicate:
                raise ProblemError(
                    409,
                    "A document with identical content already exists. Upload again with "
                    "allow_duplicate to keep both.",
                    type_="duplicate-document",
                    extensions={"duplicates": duplicates},
                )
            version = await _store_version(
                ctx, request, document=document, upload=upload, filename=filename, detected=detected
            )
            stored_key = version.storage_key
            document.updated_at = _now()
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="document.version_uploaded",
                target_type="document",
                target_id=document.id,
                metadata={
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "format": detected.format.value,
                    "size_bytes": upload.size,
                },
            )
            return _version_out(version, document.current_version_id)
    except BaseException:
        if stored_key is not None:
            await _discard(request, stored_key)
        raise
    finally:
        _cleanup(directory)


@router.get("/{org_id}/documents/{document_id}/versions", response_model=list[VersionOut])
async def list_versions(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID
) -> list[VersionOut]:
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id)
        versions = (
            await ctx.session.scalars(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.version_no.desc())
            )
        ).all()
        return [_version_out(v, document.current_version_id) for v in versions]


class DownloadOut(BaseModel):
    url: str
    expires_at: datetime
    filename: str


@router.post(
    "/{org_id}/documents/{document_id}/versions/{version_id}/download",
    response_model=DownloadOut,
)
async def download_version(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID, version_id: UUID
) -> DownloadOut:
    """A signed URL, valid for at most five minutes, created per request (AZ-19).

    Requires ``read`` on the document (an admin without it gets a pointer to the
    elevation flow). Versions other than the current one are limited to people who
    manage the document or uploaded that version."""
    settings = request.app.state.resources.settings
    async with org_transaction(request, user, org_id) as ctx:
        document, access = await engine.load_document(ctx, document_id, Permission.READ)
        version = await ctx.session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.org_id == org_id,
                DocumentVersion.document_id == document.id,
                DocumentVersion.id == version_id,
            )
        )
        if version is None:
            raise not_found("version")
        if (
            version.id != document.current_version_id
            and not access.manageable
            and version.uploaded_by != user.id
        ):
            raise not_found("version")
        decision = await engine.decide(ctx.session, user.id, document.id, Permission.READ)
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="document.downloaded",
            target_type="document",
            target_id=document.id,
            metadata={"version_id": version.id},
            via_elevation=decision.via_elevation,
        )
        ttl = settings.download_url_ttl_seconds
        url = request.app.state.resources.storage.signed_get_url(
            version.storage_key, filename=version.original_filename, expires_in=ttl
        )
        return DownloadOut(
            url=url,
            expires_at=_now() + timedelta(seconds=ttl),
            filename=version.original_filename,
        )
