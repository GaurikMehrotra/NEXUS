"""Identity endpoints: the caller's profile and organizations, development tokens,
and accepting invitations."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update

from app.api.common import InputModel
from app.audit import service as audit
from app.auth.dependencies import Authenticated, CurrentUser, require_verified_email
from app.auth.verification import DEV_TOKEN_TTL_SECONDS, DevSigner
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.db.models import (
    Invitation,
    Membership,
    MembershipStatus,
    Organization,
    OrgRole,
    User,
)
from app.db.session import scoped_transaction, set_context

router = APIRouter(tags=["identity"])

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")  # 32 random bytes, base64url


class Profile(BaseModel):
    id: UUID
    email: str
    email_verified: bool
    display_name: str
    avatar_url: str | None


class ProfileUpdate(InputModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=2048)

    @field_validator("avatar_url")
    @classmethod
    def _https_only(cls, value: str | None) -> str | None:
        if value is not None and value != "" and not value.startswith("https://"):
            raise ValueError("avatar_url must be an https:// URL")
        return value or None


class MyOrganization(BaseModel):
    id: UUID
    slug: str
    name: str
    role: OrgRole
    status: MembershipStatus
    membership_id: UUID


def _profile(user: CurrentUser) -> Profile:
    return Profile(
        id=user.id,
        email=user.email,
        email_verified=user.email_verified,
        display_name=user.display_name,
        avatar_url=user.avatar_url,
    )


@router.get("/me", response_model=Profile)
async def get_me(user: Authenticated) -> Profile:
    return _profile(user)


@router.patch("/me", response_model=Profile)
async def update_me(request: Request, user: Authenticated, body: ProfileUpdate) -> Profile:
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return _profile(user)
    async with scoped_transaction(request.app.state.resources.sessions, user_id=user.id) as s:
        row = await s.scalar(
            update(User)
            .where(User.id == user.id)
            .values(**changes, updated_at=datetime.now(UTC))
            .returning(User)
        )
        assert row is not None
        await audit.record(
            s,
            actor_user_id=user.id,
            action="user.profile_updated",
            target_type="user",
            target_id=user.id,
            metadata={"fields": ",".join(sorted(changes))},
        )
        return Profile(
            id=row.id,
            email=row.email,
            email_verified=user.email_verified,
            display_name=row.display_name,
            avatar_url=row.avatar_url,
        )


@router.get("/me/organizations", response_model=list[MyOrganization])
async def my_organizations(request: Request, user: Authenticated) -> list[MyOrganization]:
    """All memberships, suspended included, so the UI can explain a suspension."""
    async with scoped_transaction(request.app.state.resources.sessions, user_id=user.id) as s:
        rows = await s.execute(
            select(Membership, Organization)
            .join(Organization, Organization.id == Membership.org_id)
            .where(Membership.user_id == user.id)
            .order_by(Organization.name, Organization.id)
        )
        return [
            MyOrganization(
                id=org.id,
                slug=org.slug,
                name=org.name,
                role=m.role,
                status=m.status,
                membership_id=m.id,
            )
            for m, org in rows.all()
        ]


# --- invitations -------------------------------------------------------------------


class AcceptInvitation(InputModel):
    token: str = Field(min_length=43, max_length=43)


class AcceptedInvitation(BaseModel):
    organization: MyOrganization


def hash_invitation_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@router.post("/invitations/accept", response_model=AcceptedInvitation)
async def accept_invitation(
    request: Request, user: Authenticated, body: AcceptInvitation
) -> AcceptedInvitation:
    require_verified_email(user)
    unknown = ProblemError(404, "This invitation does not exist.", type_="invitation-not-found")
    if not TOKEN_PATTERN.match(body.token):
        raise unknown
    token_hash = hash_invitation_token(body.token)
    sessions = request.app.state.resources.sessions
    async with scoped_transaction(sessions, user_id=user.id) as s:
        # Knowing the token is what makes this single invitation visible (RLS).
        await set_context(s, invitation_token_hash=token_hash)
        org_id = await s.scalar(
            select(Invitation.org_id).where(Invitation.token_hash == token_hash)
        )
        if org_id is None:
            raise unknown
        # Row locks also require the UPDATE policy, which is scoped to the organization:
        # set it before locking (and before the update below).
        await set_context(s, org_id=org_id)
        invitation = await s.scalar(
            select(Invitation).where(Invitation.token_hash == token_hash).with_for_update()
        )
        if invitation is None:
            raise unknown
        if invitation.revoked_at is not None:
            raise ProblemError(410, "This invitation was revoked.", type_="invitation-revoked")
        if invitation.accepted_at is not None:
            raise ProblemError(410, "This invitation was already used.", type_="invitation-used")
        if invitation.expires_at <= datetime.now(UTC):
            raise ProblemError(410, "This invitation has expired.", type_="invitation-expired")
        if invitation.email != user.email:
            raise ProblemError(
                403,
                "This invitation was sent to a different email address.",
                type_="invitation-email-mismatch",
            )

        await set_context(s, org_id=invitation.org_id)
        existing = await s.scalar(
            select(Membership).where(
                Membership.org_id == invitation.org_id, Membership.user_id == user.id
            )
        )
        if existing is not None:
            raise ProblemError(
                409, "You are already a member of this organization.", type_="already-member"
            )
        membership = Membership(
            id=uuid7(),
            org_id=invitation.org_id,
            user_id=user.id,
            role=invitation.role,
            department_id=invitation.department_id,
            status=MembershipStatus.ACTIVE,
        )
        s.add(membership)
        invitation.accepted_at = datetime.now(UTC)
        invitation.accepted_by = user.id
        await s.flush()
        await s.execute(
            update(Organization)
            .where(Organization.id == invitation.org_id)
            .values(acl_epoch=Organization.acl_epoch + 1)
        )
        await audit.record(
            s,
            org_id=invitation.org_id,
            actor_user_id=user.id,
            action="invitation.accepted",
            target_type="invitation",
            target_id=invitation.id,
            metadata={"membership_id": membership.id, "role": membership.role.value},
        )
        org = await s.scalar(select(Organization).where(Organization.id == invitation.org_id))
        assert org is not None
        return AcceptedInvitation(
            organization=MyOrganization(
                id=org.id,
                slug=org.slug,
                name=org.name,
                role=membership.role,
                status=membership.status,
                membership_id=membership.id,
            )
        )


# --- development tokens -------------------------------------------------------------

dev_router = APIRouter(tags=["development"])


class DevTokenRequest(InputModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    email_verified: bool = True


class DevToken(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type name, not a secret
    expires_in: int


def _dev_signer(request: Request) -> DevSigner:
    verifier = request.app.state.resources.auth
    if not isinstance(verifier, DevSigner):  # pragma: no cover - route only exists in dev mode
        raise ProblemError(404, "Not found.")
    return verifier


@dev_router.post("/auth/dev/token", response_model=DevToken)
async def issue_dev_token(
    body: DevTokenRequest, signer: Annotated[DevSigner, Depends(_dev_signer)]
) -> DevToken:
    """Development and test only: sign in as any email address. Not registered when
    ``NEXUS_ENV=production`` or with any other auth mode."""
    token = signer.issue(
        body.email, display_name=body.display_name, email_verified=body.email_verified
    )
    return DevToken(access_token=token, expires_in=DEV_TOKEN_TTL_SECONDS)
