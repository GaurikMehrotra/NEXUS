"""Organizations, members, invitations, departments, groups and the audit log.

Capabilities follow docs/security/authorization.md §2: owners and admins administer
members, invitations, groups and departments and read the audit log; admins
cannot change owners; only owners can create owners.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, select, text, tuple_
from sqlalchemy.exc import IntegrityError

from app.access.engine import self_grant_guard
from app.api.common import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    InputModel,
    Page,
    check_if_match,
    claim_idempotency_key,
    decode_cursor,
    encode_cursor,
    etag_for,
    request_fingerprint,
    require_idempotency_key,
    store_idempotent_response,
)
from app.audit import service as audit
from app.auth.dependencies import Authenticated, require_verified_email
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.db.errors import violated_constraint
from app.db.models import (
    AuditDecision,
    AuditEvent,
    Department,
    Group,
    GroupMember,
    Invitation,
    Membership,
    MembershipStatus,
    Organization,
    OrgRole,
    User,
)
from app.db.session import scoped_transaction, set_context
from app.identity.router import MyOrganization, hash_invitation_token
from app.orgs.access import Capability, OrgSession, forbidden, not_found, org_transaction

router = APIRouter(prefix="/orgs", tags=["organizations"])

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=512)]
IfMatch = Annotated[str | None, Header(alias="If-Match")]
IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]

SLUG_PATTERN = r"^[a-z0-9](-?[a-z0-9]){2,39}$"


def _now() -> datetime:
    return datetime.now(UTC)


# --- organizations -----------------------------------------------------------------


class OrganizationCreate(InputModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(pattern=SLUG_PATTERN)


class OrganizationUpdate(InputModel):
    name: str = Field(min_length=1, max_length=120)


class OrganizationOut(BaseModel):
    id: UUID
    slug: str
    name: str
    created_at: datetime
    your_role: OrgRole


def _org_out(org: Organization, role: OrgRole) -> OrganizationOut:
    return OrganizationOut(
        id=org.id, slug=org.slug, name=org.name, created_at=org.created_at, your_role=role
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=MyOrganization)
async def create_organization(
    request: Request, user: Authenticated, body: OrganizationCreate
) -> MyOrganization:
    require_verified_email(user)
    settings = request.app.state.resources.settings
    org_id = uuid7()
    try:
        async with scoped_transaction(request.app.state.resources.sessions, user_id=user.id) as s:
            owned = await s.scalar(
                select(func.count())
                .select_from(Membership)
                .where(Membership.user_id == user.id, Membership.role == OrgRole.OWNER)
            )
            if (owned or 0) >= settings.max_organizations_per_user:
                raise ProblemError(
                    409,
                    f"You can own at most {settings.max_organizations_per_user} organizations.",
                    type_="organization-limit",
                )
            await set_context(s, org_id=org_id)
            s.add(Organization(id=org_id, slug=body.slug, name=body.name, created_by=user.id))
            await s.flush()
            membership = Membership(
                id=uuid7(),
                org_id=org_id,
                user_id=user.id,
                role=OrgRole.OWNER,
                status=MembershipStatus.ACTIVE,
            )
            s.add(membership)
            await s.flush()
            await audit.record(
                s,
                org_id=org_id,
                actor_user_id=user.id,
                action="organization.created",
                target_type="organization",
                target_id=org_id,
                metadata={"name": body.name, "slug": body.slug},
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == "organizations_slug_key":
            raise ProblemError(409, "This slug is already taken.", type_="slug-taken") from exc
        raise
    return MyOrganization(
        id=org_id,
        slug=body.slug,
        name=body.name,
        role=OrgRole.OWNER,
        status=MembershipStatus.ACTIVE,
        membership_id=membership.id,
    )


async def _load_org(ctx: OrgSession) -> Organization:
    org = await ctx.session.scalar(select(Organization).where(Organization.id == ctx.org_id))
    if org is None:  # pragma: no cover - the membership references it
        raise not_found()
    return org


@router.get("/{org_id}", response_model=OrganizationOut)
async def get_organization(
    request: Request, user: Authenticated, org_id: UUID, response: Response
) -> OrganizationOut:
    async with org_transaction(request, user, org_id) as ctx:
        org = await _load_org(ctx)
        response.headers["ETag"] = etag_for(org.id, org.updated_at)
        return _org_out(org, ctx.membership.role)


@router.patch("/{org_id}", response_model=OrganizationOut)
async def update_organization(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    body: OrganizationUpdate,
    response: Response,
    if_match: IfMatch = None,
) -> OrganizationOut:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        org = await _load_org(ctx)
        check_if_match(if_match, etag_for(org.id, org.updated_at))
        before = org.name
        org.name = body.name
        org.updated_at = _now()
        await ctx.session.flush()
        await audit.record(
            ctx.session,
            org_id=org.id,
            actor_user_id=user.id,
            action="organization.updated",
            target_type="organization",
            target_id=org.id,
            metadata={"before": {"name": before}, "after": {"name": body.name}},
        )
        response.headers["ETag"] = etag_for(org.id, org.updated_at)
        return _org_out(org, ctx.membership.role)


# --- members ------------------------------------------------------------------------


class MemberOut(BaseModel):
    """Admins see every field; other members see names and roles only."""

    membership_id: UUID
    user_id: UUID
    display_name: str
    avatar_url: str | None
    role: OrgRole
    department_id: UUID | None
    email: str | None = None
    status: MembershipStatus | None = None
    joined_at: datetime | None = None
    etag: str | None = None


class MemberUpdate(InputModel):
    role: OrgRole | None = None
    department_id: UUID | None = None
    status: MembershipStatus | None = None


def _member_out(m: Membership, u: User, *, full: bool) -> MemberOut:
    out = MemberOut(
        membership_id=m.id,
        user_id=u.id,
        display_name=u.display_name,
        avatar_url=u.avatar_url,
        role=m.role,
        department_id=m.department_id,
    )
    if full:
        out.email = u.email
        out.status = m.status
        out.joined_at = m.created_at
        out.etag = etag_for(m.id, m.updated_at)
    return out


@router.get("/{org_id}/members", response_model=Page[MemberOut])
async def list_members(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    limit: Limit = DEFAULT_PAGE_SIZE,
    cursor: Cursor = None,
    status_filter: Annotated[MembershipStatus | None, Query(alias="status")] = None,
) -> Page[MemberOut]:
    async with org_transaction(request, user, org_id) as ctx:
        query = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.org_id == org_id)
            .order_by(Membership.id)
            .limit(limit + 1)
        )
        if not ctx.is_admin:
            query = query.where(Membership.status == MembershipStatus.ACTIVE)
        elif status_filter is not None:
            query = query.where(Membership.status == status_filter)
        after = decode_cursor(cursor, [UUID])
        if after:
            query = query.where(Membership.id > after[0])
        rows = (await ctx.session.execute(query)).all()
        items = [_member_out(m, u, full=ctx.is_admin) for m, u in rows[:limit]]
        next_cursor = encode_cursor([str(rows[limit - 1][0].id)]) if len(rows) > limit else None
        return Page[MemberOut](items=items, next_cursor=next_cursor)


async def _target_membership(ctx: OrgSession, membership_id: UUID) -> tuple[Membership, User]:
    row = (
        await ctx.session.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.org_id == ctx.org_id, Membership.id == membership_id)
            .with_for_update(of=Membership)
        )
    ).first()
    if row is None:
        raise not_found("member")
    return row[0], row[1]


async def _keep_an_owner(ctx: OrgSession) -> None:
    """Check the active-owner invariant now rather than at commit, so a violation
    surfaces as a clear 409 instead of a failed commit."""
    try:
        await ctx.session.execute(text("SET CONSTRAINTS nexus.memberships_active_owner IMMEDIATE"))
        await ctx.session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "memberships_active_owner":
            raise ProblemError(
                409,
                "The organization must keep at least one active owner.",
                type_="last-owner",
            ) from exc
        raise


@router.patch("/{org_id}/members/{membership_id}", response_model=MemberOut)
async def update_member(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    membership_id: UUID,
    body: MemberUpdate,
    if_match: IfMatch = None,
) -> MemberOut:
    changes = body.model_dump(exclude_unset=True)
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        target, target_user = await _target_membership(ctx, membership_id)
        check_if_match(if_match, etag_for(target.id, target.updated_at))
        touches_owner = target.role is OrgRole.OWNER or changes.get("role") is OrgRole.OWNER
        if touches_owner and not ctx.is_owner:
            raise forbidden("Only an owner can change an owner or make someone an owner.")
        if target.id == ctx.membership.id and changes.get("status") is MembershipStatus.SUSPENDED:
            raise ProblemError(409, "You cannot suspend yourself.", type_="self-suspension")
        if "role" in changes and changes["role"] is None:
            raise ProblemError(422, "role cannot be null.")
        if "status" in changes and changes["status"] is None:
            raise ProblemError(422, "status cannot be null.")

        before = {
            "role": target.role.value,
            "status": target.status.value,
            "department_id": str(target.department_id) if target.department_id else None,
        }
        if not changes:
            return _member_out(target, target_user, full=True)
        try:
            async with self_grant_guard(ctx):
                for field, value in changes.items():
                    setattr(target, field, value)
                target.updated_at = _now()
                await ctx.session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == "memberships_department_fkey":
                raise ProblemError(422, "The department does not exist.") from exc
            raise
        await _keep_an_owner(ctx)
        after = {
            "role": target.role.value,
            "status": target.status.value,
            "department_id": str(target.department_id) if target.department_id else None,
        }
        action = "membership.updated"
        if before["status"] != after["status"]:
            action = (
                "membership.suspended"
                if target.status is MembershipStatus.SUSPENDED
                else "membership.reactivated"
            )
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action=action,
            target_type="membership",
            target_id=target.id,
            metadata={"user_id": target_user.id, "before": before, "after": after},
        )
        return _member_out(target, target_user, full=True)


@router.delete("/{org_id}/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    request: Request, user: Authenticated, org_id: UUID, membership_id: UUID
) -> Response:
    """Admins remove members; any member may remove themselves (leave)."""
    async with org_transaction(request, user, org_id) as ctx:
        leaving = membership_id == ctx.membership.id
        if not leaving and not ctx.is_admin:
            raise forbidden()
        target, target_user = await _target_membership(ctx, membership_id)
        if target.role is OrgRole.OWNER and not leaving and not ctx.is_owner:
            raise forbidden("Only an owner can remove an owner.")
        await ctx.session.delete(target)
        await _keep_an_owner(ctx)
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="membership.left" if leaving else "membership.removed",
            target_type="membership",
            target_id=target.id,
            metadata={"user_id": target_user.id, "role": target.role.value},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- invitations ---------------------------------------------------------------------


class InvitationCreate(InputModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: Literal["admin", "manager", "member", "viewer"] = "member"
    department_id: UUID | None = None


class InvitationOut(BaseModel):
    id: UUID
    email: str
    role: OrgRole
    department_id: UUID | None
    status: Literal["pending", "expired", "accepted", "revoked"]
    created_at: datetime
    expires_at: datetime
    invited_by: UUID


class CreatedInvitation(InvitationOut):
    """The token is returned once, at creation. Only its SHA-256 hash is stored, so
    an idempotent replay of the request returns ``token: null``."""

    token: str | None
    accept_url: str | None


def _invitation_status(inv: Invitation) -> Literal["pending", "expired", "accepted", "revoked"]:
    if inv.revoked_at is not None:
        return "revoked"
    if inv.accepted_at is not None:
        return "accepted"
    return "expired" if inv.expires_at <= _now() else "pending"


def _invitation_out(inv: Invitation) -> InvitationOut:
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        role=inv.role,
        department_id=inv.department_id,
        status=_invitation_status(inv),
        created_at=inv.created_at,
        expires_at=inv.expires_at,
        invited_by=inv.invited_by,
    )


@router.post(
    "/{org_id}/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=CreatedInvitation,
)
async def create_invitation(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    body: InvitationCreate,
    response: Response,
    idempotency_key: IdempotencyKeyHeader = None,
) -> CreatedInvitation:
    key = require_idempotency_key(idempotency_key)
    settings = request.app.state.resources.settings
    email = body.email.strip().lower()
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        s = ctx.session
        previous = await claim_idempotency_key(
            s,
            user_id=user.id,
            key=key,
            fingerprint=request_fingerprint("POST", request.url.path, body),
        )
        if previous is not None:
            response.status_code = previous.status_code or status.HTTP_201_CREATED
            return CreatedInvitation.model_validate(previous.response)

        recent = await s.scalar(
            select(func.count())
            .select_from(Invitation)
            .where(Invitation.org_id == org_id, Invitation.created_at > _now() - timedelta(hours=1))
        )
        if (recent or 0) >= settings.invitations_per_org_per_hour:
            raise ProblemError(
                429,
                "Too many invitations were sent recently. Try again later.",
                headers={"Retry-After": "3600"},
            )
        already_member = await s.scalar(
            select(Membership.id)
            .join(User, User.id == Membership.user_id)
            .where(Membership.org_id == org_id, User.email == email)
        )
        if already_member is not None:
            raise ProblemError(409, "This person is already a member.", type_="already-member")
        pending = await s.scalar(
            select(Invitation)
            .where(
                Invitation.org_id == org_id,
                Invitation.email == email,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
            )
            .with_for_update()
        )
        if pending is not None:
            if pending.expires_at > _now():
                raise ProblemError(
                    409,
                    "An invitation for this email is already pending. Revoke it to send a new one.",
                    type_="invitation-pending",
                )
            pending.revoked_at = _now()  # an expired invitation makes way for the new one
            pending.revoked_by = user.id
            await s.flush()

        token = secrets.token_urlsafe(32)
        created = _now()
        invitation = Invitation(
            id=uuid7(),
            org_id=org_id,
            email=email,
            role=OrgRole(body.role),
            department_id=body.department_id,
            token_hash=hash_invitation_token(token),
            invited_by=user.id,
            created_at=created,
            expires_at=created + timedelta(hours=settings.invitation_ttl_hours),
        )
        s.add(invitation)
        try:
            await s.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == "invitations_department_fkey":
                raise ProblemError(422, "The department does not exist.") from exc
            raise
        await audit.record(
            s,
            org_id=org_id,
            actor_user_id=user.id,
            action="invitation.created",
            target_type="invitation",
            target_id=invitation.id,
            metadata={"email": email, "role": body.role},
        )
        out = _invitation_out(invitation)
        stored = CreatedInvitation(**out.model_dump(), token=None, accept_url=None)
        await store_idempotent_response(
            s,
            user_id=user.id,
            key=key,
            status_code=status.HTTP_201_CREATED,
            response=stored.model_dump(mode="json"),
        )
        # The token travels in the URL fragment, which browsers never send to servers.
        accept_url = f"{str(settings.frontend_url).rstrip('/')}/invitations/accept#token={token}"
        return CreatedInvitation(**out.model_dump(), token=token, accept_url=accept_url)


@router.get("/{org_id}/invitations", response_model=Page[InvitationOut])
async def list_invitations(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    limit: Limit = DEFAULT_PAGE_SIZE,
    cursor: Cursor = None,
    include_closed: bool = False,
) -> Page[InvitationOut]:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        query = (
            select(Invitation)
            .where(Invitation.org_id == org_id)
            .order_by(Invitation.id.desc())
            .limit(limit + 1)
        )
        if not include_closed:
            query = query.where(Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None))
        after = decode_cursor(cursor, [UUID])
        if after:
            query = query.where(Invitation.id < after[0])
        rows = list((await ctx.session.scalars(query)).all())
        next_cursor = encode_cursor([str(rows[limit - 1].id)]) if len(rows) > limit else None
        return Page[InvitationOut](
            items=[_invitation_out(i) for i in rows[:limit]], next_cursor=next_cursor
        )


@router.delete("/{org_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    request: Request, user: Authenticated, org_id: UUID, invitation_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        invitation = await ctx.session.scalar(
            select(Invitation)
            .where(Invitation.org_id == org_id, Invitation.id == invitation_id)
            .with_for_update()
        )
        if invitation is None:
            raise not_found("invitation")
        if invitation.accepted_at is not None:
            raise ProblemError(
                409, "This invitation was already accepted.", type_="invitation-used"
            )
        if invitation.revoked_at is None:
            invitation.revoked_at = _now()
            invitation.revoked_by = user.id
            await ctx.session.flush()
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="invitation.revoked",
                target_type="invitation",
                target_id=invitation.id,
                metadata={"email": invitation.email},
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- departments and groups ------------------------------------------------------------


class NamedCreate(InputModel):
    name: str = Field(min_length=1, max_length=80)


class GroupCreate(NamedCreate):
    description: str = Field(default="", max_length=500)


class GroupUpdate(InputModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)


class DepartmentOut(BaseModel):
    id: UUID
    name: str
    created_at: datetime


class GroupOut(BaseModel):
    id: UUID
    name: str
    description: str
    member_count: int
    created_at: datetime


def _name_taken(kind: str) -> ProblemError:
    return ProblemError(409, f"A {kind} with this name already exists.", type_="name-taken")


@router.get("/{org_id}/departments", response_model=Page[DepartmentOut])
async def list_departments(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    limit: Limit = MAX_PAGE_SIZE,
    cursor: Cursor = None,
) -> Page[DepartmentOut]:
    async with org_transaction(request, user, org_id) as ctx:
        query = select(Department).where(Department.org_id == org_id)
        after = decode_cursor(cursor, [str, UUID])
        if after:
            query = query.where(
                tuple_(func.lower(Department.name), Department.id) > tuple_(after[0], after[1])
            )
        query = query.order_by(func.lower(Department.name), Department.id).limit(limit + 1)
        rows = list((await ctx.session.scalars(query)).all())
        last = rows[limit - 1] if len(rows) > limit else None
        return Page[DepartmentOut](
            items=[
                DepartmentOut(id=d.id, name=d.name, created_at=d.created_at) for d in rows[:limit]
            ],
            next_cursor=encode_cursor([last.name.lower(), str(last.id)]) if last else None,
        )


@router.post(
    "/{org_id}/departments", status_code=status.HTTP_201_CREATED, response_model=DepartmentOut
)
async def create_department(
    request: Request, user: Authenticated, org_id: UUID, body: NamedCreate
) -> DepartmentOut:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        department = Department(id=uuid7(), org_id=org_id, name=body.name)
        ctx.session.add(department)
        try:
            await ctx.session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == "departments_org_name_key":
                raise _name_taken("department") from exc
            raise
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="department.created",
            target_type="department",
            target_id=department.id,
            metadata={"name": body.name},
        )
        await ctx.session.refresh(department)
        return DepartmentOut(
            id=department.id, name=department.name, created_at=department.created_at
        )


async def _department(ctx: OrgSession, department_id: UUID) -> Department:
    department = await ctx.session.scalar(
        select(Department).where(Department.org_id == ctx.org_id, Department.id == department_id)
    )
    if department is None:
        raise not_found("department")
    return department


@router.patch("/{org_id}/departments/{department_id}", response_model=DepartmentOut)
async def rename_department(
    request: Request, user: Authenticated, org_id: UUID, department_id: UUID, body: NamedCreate
) -> DepartmentOut:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        department = await _department(ctx, department_id)
        before = department.name
        department.name = body.name
        department.updated_at = _now()
        try:
            await ctx.session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == "departments_org_name_key":
                raise _name_taken("department") from exc
            raise
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="department.renamed",
            target_type="department",
            target_id=department.id,
            metadata={"before": {"name": before}, "after": {"name": body.name}},
        )
        return DepartmentOut(
            id=department.id, name=department.name, created_at=department.created_at
        )


@router.delete("/{org_id}/departments/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    request: Request, user: Authenticated, org_id: UUID, department_id: UUID
) -> Response:
    """Members and pending invitations of the department keep their membership; their
    department becomes empty."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        department = await _department(ctx, department_id)
        await ctx.session.delete(department)
        await ctx.session.flush()
        await ctx.bump_acl_epoch()
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="department.deleted",
            target_type="department",
            target_id=department_id,
            metadata={"name": department.name},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _member_count() -> object:
    return (
        select(func.count())
        .select_from(GroupMember)
        .where(GroupMember.group_id == Group.id)
        .correlate(Group)
        .scalar_subquery()
    )


@router.get("/{org_id}/groups", response_model=Page[GroupOut])
async def list_groups(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    limit: Limit = MAX_PAGE_SIZE,
    cursor: Cursor = None,
) -> Page[GroupOut]:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        after = decode_cursor(cursor, [str, UUID])
        query = select(Group, _member_count()).where(Group.org_id == org_id)  # type: ignore[call-overload]
        if after:
            query = query.where(
                tuple_(func.lower(Group.name), Group.id) > tuple_(after[0], after[1])
            )
        query = query.order_by(func.lower(Group.name), Group.id).limit(limit + 1)
        rows = (await ctx.session.execute(query)).all()
        last = rows[limit - 1][0] if len(rows) > limit else None
        return Page[GroupOut](
            items=[
                GroupOut(
                    id=g.id,
                    name=g.name,
                    description=g.description,
                    member_count=count,
                    created_at=g.created_at,
                )
                for g, count in rows[:limit]
            ],
            next_cursor=encode_cursor([last.name.lower(), str(last.id)]) if last else None,
        )


async def _group(ctx: OrgSession, group_id: UUID) -> Group:
    group = await ctx.session.scalar(
        select(Group).where(Group.org_id == ctx.org_id, Group.id == group_id)
    )
    if group is None:
        raise not_found("group")
    return group


async def _group_out(ctx: OrgSession, group: Group) -> GroupOut:
    count = await ctx.session.scalar(
        select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id)
    )
    return GroupOut(
        id=group.id,
        name=group.name,
        description=group.description,
        member_count=count or 0,
        created_at=group.created_at,
    )


@router.post("/{org_id}/groups", status_code=status.HTTP_201_CREATED, response_model=GroupOut)
async def create_group(
    request: Request, user: Authenticated, org_id: UUID, body: GroupCreate
) -> GroupOut:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        group = Group(id=uuid7(), org_id=org_id, name=body.name, description=body.description)
        ctx.session.add(group)
        try:
            await ctx.session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) == "groups_org_name_key":
                raise _name_taken("group") from exc
            raise
        await ctx.session.refresh(group)
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="group.created",
            target_type="group",
            target_id=group.id,
            metadata={"name": body.name},
        )
        return await _group_out(ctx, group)


@router.patch("/{org_id}/groups/{group_id}", response_model=GroupOut)
async def update_group(
    request: Request, user: Authenticated, org_id: UUID, group_id: UUID, body: GroupUpdate
) -> GroupOut:
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        group = await _group(ctx, group_id)
        before = {k: getattr(group, k) for k in changes}
        for field, value in changes.items():
            setattr(group, field, value)
        if changes:
            group.updated_at = _now()
            try:
                await ctx.session.flush()
            except IntegrityError as exc:
                if violated_constraint(exc) == "groups_org_name_key":
                    raise _name_taken("group") from exc
                raise
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="group.updated",
                target_type="group",
                target_id=group.id,
                metadata={"before": before, "after": changes},
            )
        return await _group_out(ctx, group)


@router.delete("/{org_id}/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_group(
    request: Request, user: Authenticated, org_id: UUID, group_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        group = await _group(ctx, group_id)
        await ctx.session.delete(group)
        await ctx.session.flush()
        await ctx.bump_acl_epoch()
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="group.deleted",
            target_type="group",
            target_id=group_id,
            metadata={"name": group.name},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{org_id}/groups/{group_id}/members", response_model=Page[MemberOut])
async def list_group_members(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    group_id: UUID,
    limit: Limit = DEFAULT_PAGE_SIZE,
    cursor: Cursor = None,
) -> Page[MemberOut]:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        await _group(ctx, group_id)
        query = (
            select(Membership, User)
            .join(GroupMember, GroupMember.membership_id == Membership.id)
            .join(User, User.id == Membership.user_id)
            .where(GroupMember.group_id == group_id, GroupMember.org_id == org_id)
            .order_by(Membership.id)
            .limit(limit + 1)
        )
        after = decode_cursor(cursor, [UUID])
        if after:
            query = query.where(Membership.id > after[0])
        rows = (await ctx.session.execute(query)).all()
        next_cursor = encode_cursor([str(rows[limit - 1][0].id)]) if len(rows) > limit else None
        return Page[MemberOut](
            items=[_member_out(m, u, full=True) for m, u in rows[:limit]], next_cursor=next_cursor
        )


@router.put(
    "/{org_id}/groups/{group_id}/members/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def add_group_member(
    request: Request, user: Authenticated, org_id: UUID, group_id: UUID, membership_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        await _group(ctx, group_id)
        _, target_user = await _target_membership(ctx, membership_id)
        exists = await ctx.session.get(GroupMember, (group_id, membership_id))
        if exists is None:
            # Adding yourself (or a department change) to something that opens content
            # you could not read is the self-grant the elevation flow exists for (AZ-15).
            async with self_grant_guard(ctx):
                ctx.session.add(
                    GroupMember(org_id=org_id, group_id=group_id, membership_id=membership_id)
                )
                await ctx.session.flush()
            await audit.record(
                ctx.session,
                org_id=org_id,
                actor_user_id=user.id,
                action="group.member_added",
                target_type="group",
                target_id=group_id,
                metadata={"membership_id": membership_id, "user_id": target_user.id},
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{org_id}/groups/{group_id}/members/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_group_member(
    request: Request, user: Authenticated, org_id: UUID, group_id: UUID, membership_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        await _group(ctx, group_id)
        result = await ctx.session.execute(
            delete(GroupMember).where(
                GroupMember.org_id == org_id,
                GroupMember.group_id == group_id,
                GroupMember.membership_id == membership_id,
            )
        )
        if result.rowcount == 0:  # type: ignore[attr-defined]
            raise not_found("group member")
        await audit.record(
            ctx.session,
            org_id=org_id,
            actor_user_id=user.id,
            action="group.member_removed",
            target_type="group",
            target_id=group_id,
            metadata={"membership_id": membership_id},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- audit log --------------------------------------------------------------------------


class AuditEventOut(BaseModel):
    id: int
    action: str
    actor_user_id: UUID | None
    actor_display_name: str | None
    target_type: str | None
    target_id: UUID | None
    decision: AuditDecision
    via_elevation: bool
    request_id: str | None
    metadata: dict[str, object]
    created_at: datetime


@router.get("/{org_id}/audit-events", response_model=Page[AuditEventOut])
async def list_audit_events(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    limit: Limit = DEFAULT_PAGE_SIZE,
    cursor: Cursor = None,
    action: Annotated[str | None, Query(max_length=80, pattern=r"^[a-z_.]+$")] = None,
    actor_user_id: UUID | None = None,
    target_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> Page[AuditEventOut]:
    """Newest first. ``action`` matches exactly, or as a prefix when it ends with a dot
    (``membership.`` lists every membership event)."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        query = (
            select(AuditEvent, User.display_name)
            .outerjoin(User, User.id == AuditEvent.actor_user_id)
            .where(AuditEvent.org_id == org_id)
            .order_by(AuditEvent.id.desc())
            .limit(limit + 1)
        )
        if action:
            if action.endswith("."):
                query = query.where(AuditEvent.action.startswith(action, autoescape=True))
            else:
                query = query.where(AuditEvent.action == action)
        conditions = []
        if actor_user_id:
            conditions.append(AuditEvent.actor_user_id == actor_user_id)
        if target_id:
            conditions.append(AuditEvent.target_id == target_id)
        if since:
            conditions.append(AuditEvent.created_at >= since)
        if until:
            conditions.append(AuditEvent.created_at < until)
        if conditions:
            query = query.where(and_(*conditions))
        after = decode_cursor(cursor, [int])
        if after:
            query = query.where(AuditEvent.id < after[0])
        rows = (await ctx.session.execute(query)).all()
        next_cursor = encode_cursor([rows[limit - 1][0].id]) if len(rows) > limit else None
        return Page[AuditEventOut](
            items=[
                AuditEventOut(
                    id=e.id,
                    action=e.action,
                    actor_user_id=e.actor_user_id,
                    actor_display_name=name,
                    target_type=e.target_type,
                    target_id=e.target_id,
                    decision=e.decision,
                    via_elevation=e.via_elevation,
                    request_id=e.request_id,
                    metadata=e.metadata_,
                    created_at=e.created_at,
                )
                for e, name in rows[:limit]
            ],
            next_cursor=next_cursor,
        )
