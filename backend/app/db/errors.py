"""Map database integrity errors to the constraint that raised them."""

from __future__ import annotations

from sqlalchemy.exc import DBAPIError


def violated_constraint(exc: DBAPIError) -> str | None:
    """The constraint name PostgreSQL reported, if any (asyncpg exposes it)."""
    current: BaseException | None = exc.orig
    seen = 0
    while current is not None and seen < 5:
        name = getattr(current, "constraint_name", None)
        if isinstance(name, str):
            return name
        current = current.__cause__
        seen += 1
    return None
