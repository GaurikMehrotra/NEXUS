"""Shared API conventions: pagination cursors, ETags and idempotency (docs/api.md §1)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemError
from app.db.models import IdempotencyKey

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


class InputModel(BaseModel):
    """Request bodies reject unknown fields (an ``org_id`` or ``role`` smuggled into a
    body is an error, never silently honoured)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


# --- cursors ---------------------------------------------------------------------


def encode_cursor(values: Sequence[str | int]) -> str:
    raw = json.dumps(list(values), separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None, types: Sequence[type]) -> list[Any] | None:
    """Decode an opaque cursor; anything malformed is a 422, never a 500."""
    if cursor is None:
        return None
    invalid = ProblemError(422, "The cursor is not valid.", type_="invalid-cursor")
    if len(cursor) > 512:
        raise invalid
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise invalid from exc
    if not isinstance(values, list) or len(values) != len(types):
        raise invalid
    decoded: list[Any] = []
    for value, kind in zip(values, types, strict=True):
        try:
            if kind is UUID:
                decoded.append(UUID(str(value)))
            elif kind is datetime:
                decoded.append(datetime.fromisoformat(str(value)))
            elif (kind is int and isinstance(value, int) and not isinstance(value, bool)) or (
                kind is str and isinstance(value, str)
            ):
                decoded.append(value)
            else:
                raise invalid
        except ValueError as exc:
            raise invalid from exc
    return decoded


# --- ETags -----------------------------------------------------------------------


def etag_for(resource_id: UUID, updated_at: datetime) -> str:
    digest = hashlib.sha256(f"{resource_id}:{updated_at.isoformat()}".encode()).hexdigest()
    return f'"{digest[:24]}"'


def check_if_match(if_match: str | None, current: str) -> None:
    """412 when ``If-Match`` is present and names a different version."""
    if if_match is None:
        return
    candidates = {tag.strip().removeprefix("W/") for tag in if_match.split(",")}
    if "*" in candidates or current in candidates:
        return
    raise ProblemError(412, "The resource changed since you last read it. Reload and try again.")


# --- idempotency -----------------------------------------------------------------

IDEMPOTENCY_TTL = timedelta(hours=24)


def require_idempotency_key(key: str | None) -> str:
    if key is None:
        raise ProblemError(
            400,
            "This request requires an Idempotency-Key header.",
            type_="idempotency-key-required",
        )
    if not 1 <= len(key) <= 128 or not key.isprintable() or not key.isascii():
        raise ProblemError(
            400, "Idempotency-Key must be 1-128 printable ASCII characters.", type_="bad-request"
        )
    return key


def request_fingerprint(method: str, path: str, body: BaseModel) -> bytes:
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{method}\x1f{path}\x1f{canonical}".encode()).digest()


async def claim_idempotency_key(
    session: AsyncSession, *, user_id: UUID, key: str, fingerprint: bytes
) -> IdempotencyKey | None:
    """Reserve ``key`` for this request, inside the caller's transaction.

    Returns ``None`` when the key is new (the caller proceeds, then calls
    ``store_idempotent_response``), or the stored record of the earlier request.
    A concurrent duplicate blocks on the row until the first transaction ends.
    A reused key with a different request is a 422.
    """
    await session.execute(
        delete(IdempotencyKey).where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.key == key,
            IdempotencyKey.created_at < datetime.now().astimezone() - IDEMPOTENCY_TTL,
        )
    )
    inserted = await session.execute(
        insert(IdempotencyKey)
        .values(user_id=user_id, key=key, request_hash=fingerprint)
        .on_conflict_do_nothing()
        .returning(IdempotencyKey.key)
    )
    if inserted.scalar_one_or_none() is not None:
        return None
    existing = await session.scalar(
        select(IdempotencyKey)
        .where(IdempotencyKey.user_id == user_id, IdempotencyKey.key == key)
        .with_for_update()
    )
    if existing is None or existing.request_hash != fingerprint:
        raise ProblemError(
            422,
            "This Idempotency-Key was already used for a different request.",
            type_="idempotency-key-reused",
        )
    if existing.status_code is None:  # pragma: no cover - only if a writer crashed mid-flight
        raise ProblemError(409, "The original request is still in progress.")
    return existing


async def store_idempotent_response(
    session: AsyncSession, *, user_id: UUID, key: str, status_code: int, response: dict[str, Any]
) -> None:
    record = await session.get(IdempotencyKey, (user_id, key))
    if record is not None:
        record.status_code = status_code
        record.response = response
        await session.flush()
