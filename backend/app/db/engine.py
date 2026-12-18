"""Async SQLAlchemy engine and session factory for the API's database role."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.settings import Settings

SessionFactory = async_sessionmaker[AsyncSession]


def connect_args(settings: Settings, application_name: str) -> dict[str, Any]:
    """asyncpg connect arguments shared by the API and worker engines."""
    args: dict[str, Any] = {
        "server_settings": {"application_name": application_name},
        "timeout": settings.health_check_timeout_seconds * 2,
    }
    if settings.db_disable_prepared_statements:
        # Poolers (Supabase's Supavisor, PgBouncer) hand server connections from one
        # client to the next without clearing prepared statements, so asyncpg's
        # per-process names (__asyncpg_stmt_1__, ...) collide with ones a previous
        # client left behind. Disable the caches and give every statement a unique name.
        args["statement_cache_size"] = 0
        args["prepared_statement_cache_size"] = 0
        args["prepared_statement_name_func"] = _unique_statement_name
    return args


def _unique_statement_name() -> str:
    return f"__asyncpg_{uuid4().hex}__"


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args=connect_args(settings, "nexus-api"),
    )


def create_session_factory(engine: AsyncEngine) -> SessionFactory:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
