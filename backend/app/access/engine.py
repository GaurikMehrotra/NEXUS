"""Python side of the SQL access engine (docs/security/authorization.md).

PostgreSQL decides; these helpers call the SQL functions and turn the answers into
HTTP behaviour: 404 for anything the caller may not even see (non-disclosure),
403 for things they can see but may not do.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.db.models import Collection, Document, Permission
from app.orgs.access import OrgSession, forbidden, not_found

_DECISION = text(
    "SELECT allowed, step, reason, via_elevation FROM nexus.document_decision("
    "CAST(:user_id AS uuid), CAST(:document_id AS uuid), CAST(:permission AS nexus.permission))"
)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    step: int
    reason: str
    via_elevation: bool


async def decide(
    session: AsyncSession, user_id: UUID, document_id: UUID, permission: Permission
) -> Decision:
    row = (
        await session.execute(
            _DECISION,
            {"user_id": user_id, "document_id": document_id, "permission": permission.value},
        )
    ).one()
    return Decision(bool(row.allowed), int(row.step), str(row.reason), bool(row.via_elevation))


def can_read_expr(user_id: UUID, document_column: object = Document.id):  # type: ignore[no-untyped-def]
    return func.nexus.can_read(user_id, document_column)


def can_manage_expr(user_id: UUID, document_column: object = Document.id):  # type: ignore[no-untyped-def]
    return func.nexus.can_manage(user_id, document_column)


def can_contribute_expr(user_id: UUID, document_column: object = Document.id):  # type: ignore[no-untyped-def]
    return func.nexus.can_contribute(user_id, document_column)


def visible_expr(user_id: UUID):  # type: ignore[no-untyped-def]
    """A document is listed for a user who can read it or manage it (metadata only)."""
    return can_read_expr(user_id) | can_manage_expr(user_id)


@dataclass(frozen=True)
class DocumentAccess:
    readable: bool
    contributable: bool
    manageable: bool

    @property
    def visible(self) -> bool:
        return self.readable or self.manageable


async def document_access(ctx: OrgSession, document_id: UUID) -> DocumentAccess:
    user = ctx.user.id
    return DocumentAccess(
        readable=(await decide(ctx.session, user, document_id, Permission.READ)).allowed,
        contributable=(await decide(ctx.session, user, document_id, Permission.CONTRIBUTE)).allowed,
        manageable=(await decide(ctx.session, user, document_id, Permission.MANAGE)).allowed,
    )


async def load_document(
    ctx: OrgSession,
    document_id: UUID,
    need: Permission | None = None,
    *,
    lock: bool = False,
) -> tuple[Document, DocumentAccess]:
    """Load a document the caller may see, or raise.

    * unknown, other-tenant or invisible: 404 (indistinguishable);
    * visible but lacking ``need``: 403.
    """
    query = select(Document).where(Document.org_id == ctx.org_id, Document.id == document_id)
    if lock:
        query = query.with_for_update()
    document = await ctx.session.scalar(query)
    if document is None:
        raise not_found("document")
    access = await document_access(ctx, document_id)
    if not access.visible:
        raise not_found("document")
    allowed = {
        None: True,
        Permission.READ: access.readable,
        Permission.CONTRIBUTE: access.contributable,
        Permission.MANAGE: access.manageable,
    }[need]
    if not allowed:
        if need is Permission.READ:
            raise ProblemError(
                403,
                "You can manage this document but not read its content. "
                "Request an access elevation if you need to.",
                type_="content-not-readable",
            )
        raise forbidden()
    return document, access


async def load_collection(
    ctx: OrgSession, collection_id: UUID, need: Permission | None = None
) -> Collection:
    collection = await ctx.session.scalar(
        select(Collection).where(Collection.org_id == ctx.org_id, Collection.id == collection_id)
    )
    if collection is None:
        raise not_found("collection")
    manage = await _collection_can(ctx, collection_id, "manage")
    contribute = await _collection_can(ctx, collection_id, "contribute")
    if not (manage or contribute or ctx.is_admin or await _sees_documents(ctx, collection_id)):
        raise not_found("collection")
    if need is Permission.MANAGE and not manage:
        raise forbidden()
    if need is Permission.CONTRIBUTE and not contribute:
        raise forbidden()
    return collection


async def _collection_can(ctx: OrgSession, collection_id: UUID, permission: str) -> bool:
    return bool(
        (
            await ctx.session.execute(
                text(
                    f"SELECT nexus.can_{permission}_collection(CAST(:u AS uuid), CAST(:c AS uuid))"
                ),
                {"u": ctx.user.id, "c": collection_id},
            )
        ).scalar_one()
    )


async def collection_can(ctx: OrgSession, collection_id: UUID, permission: Permission) -> bool:
    return await _collection_can(ctx, collection_id, permission.value)


async def _sees_documents(ctx: OrgSession, collection_id: UUID) -> bool:
    found = await ctx.session.scalar(
        select(Document.id)
        .where(Document.org_id == ctx.org_id, Document.collection_id == collection_id)
        .where(visible_expr(ctx.user.id))
        .limit(1)
    )
    return found is not None


async def readable_set(session: AsyncSession, user_id: UUID, org_id: UUID) -> set[UUID]:
    rows = await session.execute(
        text("SELECT document_id FROM nexus.readable_documents(:user_id, :org_id)"),
        {"user_id": user_id, "org_id": org_id},
    )
    return {row.document_id for row in rows}


@asynccontextmanager
async def self_grant_guard(ctx: OrgSession) -> AsyncIterator[None]:
    """Reject an administrative change that gives the actor read access they lacked.

    The actor's readable set is computed before and after the change in the same
    transaction; any gain aborts it (AZ-15). Exceptional access goes through the
    elevation flow, which is explicit, expiring and audited.
    """
    before = await readable_set(ctx.session, ctx.user.id, ctx.org_id)
    yield
    await ctx.session.flush()
    after = await readable_set(ctx.session, ctx.user.id, ctx.org_id)
    if after - before:
        raise ProblemError(
            403,
            "This change would give you read access to content you cannot read today. "
            "Use an access elevation (with a reason and an expiry) instead.",
            type_="self-grant-blocked",
        )
