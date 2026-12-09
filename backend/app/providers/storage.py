"""Object storage behind a small interface (ADR-010).

``S3Storage`` speaks the S3 API, which covers Supabase Storage, Cloudflare R2,
AWS S3 and the local versitygw container with one code path. Upload, download
and signed URLs arrive in Phase 3; Phase 1 needs only connectivity checks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

import boto3
from anyio import to_thread
from botocore.config import Config

from app.core.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


class ObjectStorage(Protocol):
    async def check(self) -> None:
        """Raise if the configured bucket is not reachable with our credentials."""

    async def close(self) -> None: ...


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.s3_bucket
        timeout = settings.health_check_timeout_seconds
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=str(settings.s3_endpoint_url) if settings.s3_endpoint_url else None,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key_id.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_access_key.get_secret_value(),
            config=Config(
                s3={"addressing_style": settings.s3_addressing_style},
                signature_version="s3v4",
                connect_timeout=timeout,
                read_timeout=timeout,
                retries={"max_attempts": 1, "mode": "standard"},
            ),
        )

    async def check(self) -> None:
        await to_thread.run_sync(lambda: self._client.head_bucket(Bucket=self._bucket))

    async def close(self) -> None:
        await to_thread.run_sync(self._client.close)
