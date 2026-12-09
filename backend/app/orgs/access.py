"""Organization-scoped transactions.

Every org-scoped request runs inside ``org_transaction``. It sets the RLS context to
the organization in the path (the path *selects* the organization; it never grants
anything) and re-reads the caller's membership in the same transaction:

* no membership, or a suspended one: 404, identical to a missing organization
  (AZ-01, AZ-16);
* a membership without the required capability: 403.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_verified_email
from app.core.errors import ProblemError
from app.db.models import Membership, MembershipStatus, Organization, OrgRole
from app.db.session import scoped_transaction

ADMIN_ROLES = frozenset({OrgRole.OWNER, OrgRole.ADMIN})


class Capability(Enum):
    MEMBER = "member"  # any active member
    ADMIN = "admin"  # owner or admin: members, invitations, groups, departments, audit
    OWNER = "owner"


@dataclass
class OrgSession:
    session: AsyncSession
    user: CurrentUser
    membership: Membership

    @property
    def org_id(self) -> UUID:
        return self.membership.org_id

    @property
    def is_admin(self) -> bool:
        return self.membership.role in ADMIN_ROLES

    @property
    def is_owner(self) -> bool:
        return self.membership.role is OrgRole.OWNER

    async def bump_acl_epoch(self) -> None:
        """Access-affecting changes invalidate cached authorization (data-model §3.1)."""
        await self.session.execute(
            update(Organization)
            .where(Organization.id == self.org_id)
            .values(acl_epoch=Organization.acl_epoch + 1)
        )


def not_found(what: str = "organization") -> ProblemError:
    return ProblemError(404, f"The {what} does not exist or you do not have access to it.")


def forbidden(detail: str = "Your role does not allow this action.") -> ProblemError:
    return ProblemError(403, detail)


@asynccontextmanager
async def org_transaction(
    request: Request,
    user: CurrentUser,
    org_id: UUID,
    capability: Capability = Capability.MEMBER,
) -> AsyncIterator[OrgSession]:
    require_verified_email(user)
    sessions = request.app.state.resources.sessions
    async with scoped_transaction(sessions, user_id=user.id, org_id=org_id) as session:
        membership = await session.scalar(
            select(Membership)
            .where(Membership.org_id == org_id, Membership.user_id == user.id)
            .with_for_update(read=True)  # the role cannot change under this request
        )
        if membership is None or membership.status is not MembershipStatus.ACTIVE:
            raise not_found()
        if capability is Capability.ADMIN and membership.role not in ADMIN_ROLES:
            raise forbidden()
        if capability is Capability.OWNER and membership.role is not OrgRole.OWNER:
            raise forbidden("Only an owner can do this.")
        yield OrgSession(session=session, user=user, membership=membership)
