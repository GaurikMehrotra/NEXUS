"""ACL editor, permission preview and elevation (authorization.md §2-4).

Every change here passes the self-grant guard, is audited with before/after
values, and bumps ``acl_epoch`` (a database trigger does the bump, so no code path
can forget it).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError

from app.access import engine
from app.api.common import InputModel
from app.audit import service as audit
from app.auth.dependencies import Authenticated
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.db.errors import violated_constraint
from app.db.models import (
    AccessElevation,
    AccessGrant,
    AuditEvent,
    Collection,
    Department,
    Document,
    GrantEffect,
    Group,
    GroupMember,
    Membership,
    MembershipStatus,
    OrgRole,
    Permission,
    PrincipalType,
    User,
)
from app.orgs.access import Capability, OrgSession, not_found, org_transaction

router = APIRouter(prefix="/orgs", tags=["access"])


def _now() -> datetime:
    return datetime.now(UTC)


# --- ACL ------------------------------------------------------------------------------


class GrantCreate(InputModel):
    principal_type: PrincipalType
    principal_id: UUID | None = None
    principal_role: OrgRole | None = None
    permission: Permission
    effect: GrantEffect = GrantEffect.ALLOW

    @model_validator(mode="after")
    def _shape(self) -> GrantCreate:
        if self.principal_type is PrincipalType.ROLE:
            if self.principal_role is None or self.principal_id is not None:
                raise ValueError("A role principal needs principal_role and no principal_id.")
        elif self.principal_id is None or self.principal_role is not None:
            raise ValueError("This principal needs principal_id and no principal_role.")
        return self


class GrantOut(BaseModel):
    id: UUID
    principal_type: PrincipalType
    principal_id: UUID | None
    principal_role: OrgRole | None
    principal_name: str | None
    permission: Permission
    effect: GrantEffect
    created_by: UUID
    created_at: datetime
    revoked_at: datetime | None
    revoked_by: UUID | None
    scope: Literal["document", "collection"]


async def _principal_names(
    ctx: OrgSession, grants: list[AccessGrant]
) -> dict[tuple[PrincipalType, UUID], str]:
    names: dict[tuple[PrincipalType, UUID], str] = {}
    for kind, model, column in (
        (PrincipalType.USER, User, User.display_name),
        (PrincipalType.GROUP, Group, Group.name),
        (PrincipalType.DEPARTMENT, Department, Department.name),
    ):
        ids = {g.principal_id for g in grants if g.principal_type is kind and g.principal_id}
        if ids:
            rows = await ctx.session.execute(select(model.id, column).where(model.id.in_(ids)))
            names.update({(kind, pid): name for pid, name in rows})
    return names


def _principal_name(grant: AccessGrant, names: dict[tuple[PrincipalType, UUID], str]) -> str | None:
    if grant.principal_role is not None:
        return grant.principal_role.value
    if grant.principal_id is not None:
        return names.get((grant.principal_type, grant.principal_id))
    return None


async def _grants_out(ctx: OrgSession, grants: list[AccessGrant]) -> list[GrantOut]:
    names = await _principal_names(ctx, grants)
    return [
        GrantOut(
            id=g.id,
            principal_type=g.principal_type,
            principal_id=g.principal_id,
            principal_role=g.principal_role,
            principal_name=_principal_name(g, names),
            permission=g.permission,
            effect=g.effect,
            created_by=g.created_by,
            created_at=g.created_at,
            revoked_at=g.revoked_at,
            revoked_by=g.revoked_by,
            scope="document" if g.document_id else "collection",
        )
        for g in grants
    ]


async def _validate_principal(ctx: OrgSession, body: GrantCreate) -> UUID | None:
    """The principal must belong to this organization. Returns the affected user, if any."""
    if body.principal_type is PrincipalType.USER:
        membership = await ctx.session.scalar(
            select(Membership).where(
                Membership.org_id == ctx.org_id, Membership.user_id == body.principal_id
            )
        )
        if membership is None or membership.status is not MembershipStatus.ACTIVE:
            raise ProblemError(422, "That user is not an active member.", type_="unknown-principal")
        if membership.role is OrgRole.VIEWER and (
            body.permission is not Permission.READ and body.effect is GrantEffect.ALLOW
        ):
            raise _viewer_restriction()
        return body.principal_id
    if body.principal_type is PrincipalType.GROUP:
        found = await ctx.session.scalar(
            select(Group.id).where(Group.org_id == ctx.org_id, Group.id == body.principal_id)
        )
    elif body.principal_type is PrincipalType.DEPARTMENT:
        found = await ctx.session.scalar(
            select(Department.id).where(
                Department.org_id == ctx.org_id, Department.id == body.principal_id
            )
        )
    else:
        if (
            body.principal_role is OrgRole.VIEWER
            and body.permission is not Permission.READ
            and body.effect is GrantEffect.ALLOW
        ):
            raise _viewer_restriction()
        return None
    if found is None:
        raise ProblemError(422, "That principal does not exist.", type_="unknown-principal")
    return None


def _viewer_restriction() -> ProblemError:
    return ProblemError(422, "Viewers can only be given read access.", type_="viewer-restriction")


async def _list_grants(
    ctx: OrgSession, *, document_id: UUID | None, collection_id: UUID | None
) -> list[GrantOut]:
    query = select(AccessGrant).where(AccessGrant.org_id == ctx.org_id)
    if document_id:
        query = query.where(AccessGrant.document_id == document_id)
    else:
        query = query.where(AccessGrant.collection_id == collection_id)
    rows = (
        await ctx.session.scalars(
            query.order_by(AccessGrant.revoked_at.is_(None).desc(), AccessGrant.created_at.desc())
        )
    ).all()
    return await _grants_out(ctx, list(rows))


async def _create_grant(
    ctx: OrgSession,
    body: GrantCreate,
    *,
    document_id: UUID | None,
    collection_id: UUID | None,
) -> GrantOut:
    affected = await _validate_principal(ctx, body)
    grant = AccessGrant(
        id=uuid7(),
        org_id=ctx.org_id,
        document_id=document_id,
        collection_id=collection_id,
        principal_type=body.principal_type,
        principal_id=body.principal_id,
        principal_role=body.principal_role,
        permission=body.permission,
        effect=body.effect,
        created_by=ctx.user.id,
    )
    async with engine.self_grant_guard(ctx):
        ctx.session.add(grant)
        try:
            await ctx.session.flush()
        except IntegrityError as exc:
            if (violated_constraint(exc) or "").startswith("access_grants_active"):
                raise ProblemError(409, "This grant already exists.", type_="grant-exists") from exc
            raise
    await audit.record(
        ctx.session,
        org_id=ctx.org_id,
        actor_user_id=ctx.user.id,
        action="access_grant.created",
        target_type="document" if document_id else "collection",
        target_id=document_id or collection_id,
        metadata={
            "grant_id": grant.id,
            "principal_type": body.principal_type.value,
            "principal_id": body.principal_id,
            "principal_role": body.principal_role.value if body.principal_role else None,
            "permission": body.permission.value,
            "effect": body.effect.value,
            "affected_user_id": affected,
        },
    )
    await ctx.session.refresh(grant)
    return (await _grants_out(ctx, [grant]))[0]


async def _revoke_grant(
    ctx: OrgSession, grant_id: UUID, *, document_id: UUID | None, collection_id: UUID | None
) -> None:
    query = select(AccessGrant).where(
        AccessGrant.org_id == ctx.org_id,
        AccessGrant.id == grant_id,
        AccessGrant.revoked_at.is_(None),
    )
    query = query.where(
        AccessGrant.document_id == document_id
        if document_id
        else AccessGrant.collection_id == collection_id
    )
    grant = await ctx.session.scalar(query.with_for_update())
    if grant is None:
        raise not_found("grant")
    # Revoking a deny can open access: it passes the same guard as creating an allow.
    async with engine.self_grant_guard(ctx):
        grant.revoked_at = _now()
        grant.revoked_by = ctx.user.id
        await ctx.session.flush()
    await audit.record(
        ctx.session,
        org_id=ctx.org_id,
        actor_user_id=ctx.user.id,
        action="access_grant.revoked",
        target_type="document" if document_id else "collection",
        target_id=document_id or collection_id,
        metadata={
            "grant_id": grant.id,
            "principal_type": grant.principal_type.value,
            "permission": grant.permission.value,
            "effect": grant.effect.value,
            "affected_user_id": grant.principal_id
            if grant.principal_type is PrincipalType.USER
            else None,
        },
    )


@router.get("/{org_id}/documents/{document_id}/acl", response_model=list[GrantOut])
async def document_acl(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID
) -> list[GrantOut]:
    """Active grants first, then revoked ones (the revocation history)."""
    async with org_transaction(request, user, org_id) as ctx:
        await engine.load_document(ctx, document_id, Permission.MANAGE)
        return await _list_grants(ctx, document_id=document_id, collection_id=None)


@router.post(
    "/{org_id}/documents/{document_id}/acl",
    status_code=status.HTTP_201_CREATED,
    response_model=GrantOut,
)
async def add_document_grant(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID, body: GrantCreate
) -> GrantOut:
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id, Permission.MANAGE)
        if document.lifecycle_status.value in {"deleting", "deleted"}:
            raise ProblemError(409, "The document is being deleted.", type_="not-active")
        return await _create_grant(ctx, body, document_id=document.id, collection_id=None)


@router.delete(
    "/{org_id}/documents/{document_id}/acl/{grant_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def revoke_document_grant(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID, grant_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id) as ctx:
        await engine.load_document(ctx, document_id, Permission.MANAGE)
        await _revoke_grant(ctx, grant_id, document_id=document_id, collection_id=None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{org_id}/collections/{collection_id}/acl", response_model=list[GrantOut])
async def collection_acl(
    request: Request, user: Authenticated, org_id: UUID, collection_id: UUID
) -> list[GrantOut]:
    async with org_transaction(request, user, org_id) as ctx:
        await engine.load_collection(ctx, collection_id, Permission.MANAGE)
        return await _list_grants(ctx, document_id=None, collection_id=collection_id)


@router.post(
    "/{org_id}/collections/{collection_id}/acl",
    status_code=status.HTTP_201_CREATED,
    response_model=GrantOut,
)
async def add_collection_grant(
    request: Request, user: Authenticated, org_id: UUID, collection_id: UUID, body: GrantCreate
) -> GrantOut:
    async with org_transaction(request, user, org_id) as ctx:
        await engine.load_collection(ctx, collection_id, Permission.MANAGE)
        return await _create_grant(ctx, body, document_id=None, collection_id=collection_id)


@router.delete(
    "/{org_id}/collections/{collection_id}/acl/{grant_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def revoke_collection_grant(
    request: Request, user: Authenticated, org_id: UUID, collection_id: UUID, grant_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id) as ctx:
        await engine.load_collection(ctx, collection_id, Permission.MANAGE)
        await _revoke_grant(ctx, grant_id, document_id=None, collection_id=collection_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- permission preview ------------------------------------------------------------------


class DecisionOut(BaseModel):
    allowed: bool
    step: int
    reason: str
    via_elevation: bool


class PreviewGrantOut(BaseModel):
    id: UUID
    scope: Literal["document", "collection"]
    principal_type: PrincipalType
    principal_name: str | None
    permission: Permission
    effect: GrantEffect
    applies_to_user: bool


class PreviewOut(BaseModel):
    user_id: UUID
    display_name: str
    role: OrgRole
    membership_status: MembershipStatus
    department: str | None
    groups: list[str]
    read: DecisionOut
    contribute: DecisionOut
    manage: DecisionOut
    grants: list[PreviewGrantOut]


@router.get("/{org_id}/documents/{document_id}/access-preview", response_model=PreviewOut)
async def access_preview(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    document_id: UUID,
    user_id: Annotated[UUID, Query()],
) -> PreviewOut:
    """ "Why can / can't this person read it?" Evaluated by the same SQL the access
    checks use, so the explanation cannot drift from the behaviour."""
    async with org_transaction(request, user, org_id) as ctx:
        document, _ = await engine.load_document(ctx, document_id, Permission.MANAGE)
        row = (
            await ctx.session.execute(
                select(Membership, User, Department.name)
                .join(User, User.id == Membership.user_id)
                .outerjoin(
                    Department,
                    (Department.org_id == Membership.org_id)
                    & (Department.id == Membership.department_id),
                )
                .where(Membership.org_id == org_id, Membership.user_id == user_id)
            )
        ).first()
        if row is None:
            raise not_found("member")
        membership, member, department = row
        decisions = {
            perm: await engine.decide(ctx.session, user_id, document.id, perm)
            for perm in (Permission.READ, Permission.CONTRIBUTE, Permission.MANAGE)
        }
        group_names = (
            await ctx.session.scalars(
                select(Group.name)
                .join(
                    GroupMember,
                    (GroupMember.org_id == Group.org_id) & (GroupMember.group_id == Group.id),
                )
                .where(GroupMember.membership_id == membership.id)
                .order_by(Group.name)
            )
        ).all()
        grant_rows = (
            await ctx.session.execute(
                text(
                    "SELECT g.id, nexus.grant_matches(g, m) AS applies "
                    "FROM nexus.access_grants g, nexus.memberships m "
                    "WHERE m.id = :mid AND g.org_id = :org AND g.revoked_at IS NULL "
                    "AND (g.document_id = :doc OR g.collection_id = :col)"
                ),
                {
                    "mid": membership.id,
                    "org": org_id,
                    "doc": document.id,
                    "col": document.collection_id,
                },
            )
        ).all()
        applies = {r.id: bool(r.applies) for r in grant_rows}
        grants = (
            await ctx.session.scalars(select(AccessGrant).where(AccessGrant.id.in_(applies)))
            if applies
            else None
        )
        grant_out = await _grants_out(ctx, list(grants.all()) if grants else [])
        return PreviewOut(
            user_id=user_id,
            display_name=member.display_name,
            role=membership.role,
            membership_status=membership.status,
            department=department,
            groups=list(group_names),
            read=DecisionOut(**decisions[Permission.READ].__dict__),
            contribute=DecisionOut(**decisions[Permission.CONTRIBUTE].__dict__),
            manage=DecisionOut(**decisions[Permission.MANAGE].__dict__),
            grants=[
                PreviewGrantOut(
                    id=g.id,
                    scope=g.scope,
                    principal_type=g.principal_type,
                    principal_name=g.principal_name,
                    permission=g.permission,
                    effect=g.effect,
                    applies_to_user=applies[g.id],
                )
                for g in grant_out
            ],
        )


# --- elevation -----------------------------------------------------------------------------

MAX_ELEVATION_MINUTES = 24 * 60


class ElevationCreate(InputModel):
    document_id: UUID | None = None
    collection_id: UUID | None = None
    reason: str = Field(min_length=10, max_length=500)
    duration_minutes: int = Field(default=60, ge=1, le=MAX_ELEVATION_MINUTES)

    @model_validator(mode="after")
    def _one_target(self) -> ElevationCreate:
        if (self.document_id is None) == (self.collection_id is None):
            raise ValueError("Name exactly one of document_id and collection_id.")
        return self


class ElevationOut(BaseModel):
    id: UUID
    user_id: UUID
    user_name: str
    document_id: UUID | None
    collection_id: UUID | None
    target_title: str | None
    reason: str
    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    state: Literal["active", "expired", "revoked"]


async def _record_expired(ctx: OrgSession) -> None:
    """Record ``elevation.expired`` lazily, the first time anyone looks after expiry.

    Expiry itself is enforced at query time, never by this; this only completes the
    audit trail. The event is attributed to whoever triggered the check.
    """
    expired = (
        await ctx.session.scalars(
            select(AccessElevation)
            .where(
                AccessElevation.org_id == ctx.org_id,
                AccessElevation.revoked_at.is_(None),
                AccessElevation.expiry_recorded.is_(False),
                AccessElevation.expires_at <= func.now(),
            )
            .with_for_update(skip_locked=True)
        )
    ).all()
    for elevation in expired:
        elevation.expiry_recorded = True
        await audit.record(
            ctx.session,
            org_id=ctx.org_id,
            actor_user_id=ctx.user.id,
            action="elevation.expired",
            target_type="document" if elevation.document_id else "collection",
            target_id=elevation.document_id or elevation.collection_id,
            metadata={"elevation_id": elevation.id, "user_id": elevation.user_id},
        )


async def _elevations_out(ctx: OrgSession, rows: list[AccessElevation]) -> list[ElevationOut]:
    if not rows:
        return []
    users = dict(
        (
            await ctx.session.execute(
                select(User.id, User.display_name).where(User.id.in_({r.user_id for r in rows}))
            )
        ).all()
    )
    doc_titles = dict(
        (
            await ctx.session.execute(
                select(Document.id, Document.title).where(
                    Document.id.in_({r.document_id for r in rows if r.document_id})
                )
            )
        ).all()
    )
    collection_names = dict(
        (
            await ctx.session.execute(
                select(Collection.id, Collection.name).where(
                    Collection.id.in_({r.collection_id for r in rows if r.collection_id})
                )
            )
        ).all()
    )
    now = _now()
    out = []
    for r in rows:
        state: Literal["active", "expired", "revoked"] = (
            "revoked" if r.revoked_at else "expired" if r.expires_at <= now else "active"
        )
        out.append(
            ElevationOut(
                id=r.id,
                user_id=r.user_id,
                user_name=users.get(r.user_id, ""),
                document_id=r.document_id,
                collection_id=r.collection_id,
                target_title=(
                    doc_titles[r.document_id]
                    if r.document_id
                    else collection_names.get(r.collection_id)  # type: ignore[arg-type]
                ),
                reason=r.reason,
                granted_at=r.granted_at,
                expires_at=r.expires_at,
                revoked_at=r.revoked_at,
                state=state,
            )
        )
    return out


@router.post(
    "/{org_id}/elevations", status_code=status.HTTP_201_CREATED, response_model=ElevationOut
)
async def create_elevation(
    request: Request, user: Authenticated, org_id: UUID, body: ElevationCreate
) -> ElevationOut:
    """Exceptional read access to one document or collection: explicit, reasoned,
    expiring (at most 24 h), audited and revocable. Explicit deny still wins."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        if body.document_id:
            found = await ctx.session.scalar(
                select(Document.id).where(
                    Document.org_id == org_id, Document.id == body.document_id
                )
            )
        else:
            found = await ctx.session.scalar(
                select(Collection.id).where(
                    Collection.org_id == org_id, Collection.id == body.collection_id
                )
            )
        if found is None:
            raise not_found("target")
        await _record_expired(ctx)
        elevation = AccessElevation(
            id=uuid7(),
            org_id=org_id,
            user_id=user.id,
            document_id=body.document_id,
            collection_id=body.collection_id,
            reason=body.reason,
            expires_at=func.now() + timedelta(minutes=body.duration_minutes),
        )
        ctx.session.add(elevation)
        await ctx.session.flush()
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="elevation.granted",
            target_type="document" if body.document_id else "collection",
            target_id=body.document_id or body.collection_id,
            metadata={
                "elevation_id": elevation.id,
                "duration_minutes": body.duration_minutes,
                "reason": body.reason,
                "user_id": user.id,
            },
        )
        await ctx.session.refresh(elevation)
        return (await _elevations_out(ctx, [elevation]))[0]


@router.get("/{org_id}/elevations", response_model=list[ElevationOut])
async def list_elevations(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    state: Literal["active", "all"] = "active",
) -> list[ElevationOut]:
    """Admins see every elevation; document owners see those on their documents."""
    async with org_transaction(request, user, org_id) as ctx:
        await _record_expired(ctx)
        query = select(AccessElevation).where(AccessElevation.org_id == org_id)
        if not ctx.is_admin:
            owned = select(Document.id).where(
                Document.org_id == org_id, Document.owner_user_id == user.id
            )
            query = query.where(
                or_(AccessElevation.document_id.in_(owned), AccessElevation.user_id == user.id)
            )
        if state == "active":
            query = query.where(
                AccessElevation.revoked_at.is_(None), AccessElevation.expires_at > func.now()
            )
        rows = (
            await ctx.session.scalars(query.order_by(AccessElevation.granted_at.desc()).limit(200))
        ).all()
        return await _elevations_out(ctx, list(rows))


@router.delete("/{org_id}/elevations/{elevation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_elevation(
    request: Request, user: Authenticated, org_id: UUID, elevation_id: UUID
) -> Response:
    """Any owner or admin can revoke; the grantee can end their own."""
    async with org_transaction(request, user, org_id) as ctx:
        elevation = await ctx.session.scalar(
            select(AccessElevation)
            .where(AccessElevation.org_id == org_id, AccessElevation.id == elevation_id)
            .with_for_update()
        )
        if elevation is None or not (ctx.is_admin or elevation.user_id == user.id):
            raise not_found("elevation")
        if elevation.revoked_at is None:
            elevation.revoked_at = _now()
            elevation.revoked_by = user.id
            await ctx.session.flush()
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="elevation.revoked",
                target_type="document" if elevation.document_id else "collection",
                target_id=elevation.document_id or elevation.collection_id,
                metadata={"elevation_id": elevation.id, "user_id": elevation.user_id},
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- access review ------------------------------------------------------------------------


class ReviewEventOut(BaseModel):
    id: int
    action: str
    actor_user_id: UUID | None
    target_type: str | None
    target_id: UUID | None
    created_at: datetime


class AccessReviewOut(BaseModel):
    active_elevations: list[ElevationOut]
    changes_affecting_you: list[ReviewEventOut]


@router.get("/{org_id}/access-review", response_model=AccessReviewOut)
async def access_review(request: Request, user: Authenticated, org_id: UUID) -> AccessReviewOut:
    """Active elevations, and administrative changes that touched the caller's own access."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        await _record_expired(ctx)
        active = (
            await ctx.session.scalars(
                select(AccessElevation)
                .where(
                    AccessElevation.org_id == org_id,
                    AccessElevation.revoked_at.is_(None),
                    AccessElevation.expires_at > func.now(),
                )
                .order_by(AccessElevation.granted_at.desc())
            )
        ).all()
        mine = str(user.id)
        events = (
            await ctx.session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.org_id == org_id,
                    or_(
                        AuditEvent.action.like("access_grant.%"),
                        AuditEvent.action.like("elevation.%"),
                        AuditEvent.action.like("group.member_%"),
                        AuditEvent.action.like("membership.%"),
                    ),
                    or_(
                        AuditEvent.metadata_["user_id"].astext == mine,
                        AuditEvent.metadata_["affected_user_id"].astext == mine,
                    ),
                )
                .order_by(AuditEvent.id.desc())
                .limit(100)
            )
        ).all()
        return AccessReviewOut(
            active_elevations=await _elevations_out(ctx, list(active)),
            changes_affecting_you=[
                ReviewEventOut(
                    id=e.id,
                    action=e.action,
                    actor_user_id=e.actor_user_id,
                    target_type=e.target_type,
                    target_id=e.target_id,
                    created_at=e.created_at,
                )
                for e in events
            ],
        )
