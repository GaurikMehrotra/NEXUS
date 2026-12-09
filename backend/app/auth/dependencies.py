"""Request authentication: verify the bearer token, then provision the user.

Provisioning (ADR-006) upserts ``nexus.users`` by the token's subject on the first
request, keeps the email in step with the provider, and records ``auth.login`` once
per provider session (the first request that presents it).
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.audit import service as audit
from app.auth.verification import AuthError, AuthVerifier, Identity
from app.core.errors import ProblemError
from app.core.logging import get_logger
from app.db.engine import SessionFactory
from app.db.errors import violated_constraint
from app.db.models import AuthSession, User
from app.db.session import scoped_transaction

_log = get_logger("nexus.auth")
LAST_SEEN_RESOLUTION = timedelta(minutes=5)
_SEEN_SESSIONS_MAX = 10_000


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    email: str
    email_verified: bool
    display_name: str
    avatar_url: str | None


def unauthenticated(detail: str = "A valid access token is required.") -> ProblemError:
    return ProblemError(
        401,
        detail,
        headers={"WWW-Authenticate": 'Bearer realm="nexus", error="invalid_token"'},
    )


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization")
    if not header:
        raise ProblemError(
            401,
            "A valid access token is required.",
            headers={"WWW-Authenticate": 'Bearer realm="nexus"'},
        )
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthenticated()
    return token.strip()


def _default_display_name(identity: Identity) -> str:
    if identity.display_name:
        return identity.display_name
    return identity.email.split("@", 1)[0][:120] or "User"


class Provisioner:
    """Creates and refreshes user rows. Remembers recently recorded sessions so a
    steady stream of requests does not write ``auth_sessions`` every time."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions
        self._seen: OrderedDict[tuple[UUID, bytes], None] = OrderedDict()

    def _recently_recorded(self, key: tuple[UUID, bytes]) -> bool:
        if key in self._seen:
            self._seen.move_to_end(key)
            return True
        return False

    def _remember(self, key: tuple[UUID, bytes]) -> None:
        self._seen[key] = None
        if len(self._seen) > _SEEN_SESSIONS_MAX:
            self._seen.popitem(last=False)

    async def provision(self, identity: Identity) -> CurrentUser:
        key = (identity.user_id, identity.session_hash)
        try:
            async with scoped_transaction(self._sessions, user_id=identity.user_id) as session:
                user = await session.scalar(select(User).where(User.id == identity.user_id))
                now = datetime.now(UTC)
                if user is None:
                    await session.execute(
                        insert(User)
                        .values(
                            id=identity.user_id,
                            email=identity.email,
                            display_name=_default_display_name(identity),
                        )
                        .on_conflict_do_nothing(index_elements=[User.id])
                    )
                    user = await session.scalar(select(User).where(User.id == identity.user_id))
                    assert user is not None
                    await audit.record(
                        session,
                        actor_user_id=user.id,
                        action="user.provisioned",
                        target_type="user",
                        target_id=user.id,
                    )
                elif user.email != identity.email or now - user.last_seen_at > LAST_SEEN_RESOLUTION:
                    changed_email = user.email != identity.email
                    await session.execute(
                        update(User)
                        .where(User.id == user.id)
                        .values(email=identity.email, last_seen_at=now)
                    )
                    if changed_email:
                        await audit.record(
                            session,
                            actor_user_id=user.id,
                            action="user.email_changed",
                            target_type="user",
                            target_id=user.id,
                        )
                    await session.refresh(user)

                if not self._recently_recorded(key):
                    inserted = await session.execute(
                        insert(AuthSession)
                        .values(user_id=identity.user_id, session_hash=identity.session_hash)
                        .on_conflict_do_nothing()
                        .returning(AuthSession.user_id)
                    )
                    if inserted.scalar_one_or_none() is not None:
                        await audit.record(
                            session,
                            actor_user_id=identity.user_id,
                            action="auth.login",
                            target_type="user",
                            target_id=identity.user_id,
                        )
                current = CurrentUser(
                    id=user.id,
                    email=user.email,
                    email_verified=identity.email_verified,
                    display_name=user.display_name,
                    avatar_url=user.avatar_url,
                )
        except IntegrityError as exc:
            if violated_constraint(exc) == "users_email_key":
                # Another account (different subject) already uses this email address.
                raise ProblemError(
                    409,
                    "This email address belongs to a different account.",
                    type_="account-conflict",
                ) from exc
            raise
        self._remember(key)  # only once the transaction has committed
        return current


def _verifier(request: Request) -> AuthVerifier:
    verifier: AuthVerifier = request.app.state.resources.auth
    return verifier


async def current_user(request: Request) -> CurrentUser:
    token = _bearer(request)
    try:
        identity = await _verifier(request).verify(token)
    except AuthError as exc:
        _log.info("token_rejected", reason=exc.reason.value)
        raise unauthenticated() from exc
    provisioner: Provisioner = request.app.state.resources.provisioner
    return await provisioner.provision(identity)


Authenticated = Annotated[CurrentUser, Depends(current_user)]


def require_verified_email(user: CurrentUser) -> None:
    """Organization actions need a confirmed email address (ADR-006)."""
    if not user.email_verified:
        raise ProblemError(
            403,
            "Confirm your email address before using organizations.",
            type_="email-not-verified",
        )
