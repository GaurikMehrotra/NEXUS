"""Object storage behind a small interface (ADR-010).

``S3Storage`` speaks the S3 API, which covers Supabase Storage, Cloudflare R2,
AWS S3 and the local versitygw container with one code path. Upload, download
and signed URLs arrive in Phase 3; Phase 1 needs only connectivity checks.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote

import boto3
from anyio import to_thread
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


class ObjectStorage(Protocol):
    async def check(self) -> None:
        """Raise if the configured bucket is not reachable with our credentials."""

    async def put(self, key: str, path: Path, *, content_type: str) -> None:
        """Store the file at ``path`` under ``key`` (private; never public-read)."""

    async def exists(self, key: str) -> bool: ...

    async def get(self, key: str, path: Path) -> None:
        """Download an object to ``path`` (raises ``FileNotFoundError`` if it is missing)."""

    async def delete(self, key: str) -> None:
        """Delete ``key``; deleting a missing object is not an error."""

    def signed_get_url(self, key: str, *, filename: str, expires_in: int) -> str:
        """A time-limited GET URL for ``key`` that downloads as ``filename``."""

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

    async def put(self, key: str, path: Path, *, content_type: str) -> None:
        def upload() -> None:
            with path.open("rb") as handle:
                self._client.put_object(
                    Bucket=self._bucket, Key=key, Body=handle, ContentType=content_type
                )

        await to_thread.run_sync(upload)

    async def get(self, key: str, path: Path) -> None:
        def download() -> None:
            try:
                self._client.download_file(self._bucket, key, str(path))
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                    raise FileNotFoundError(key) from exc
                raise

        await to_thread.run_sync(download)

    async def exists(self, key: str) -> bool:
        def head() -> bool:
            try:
                self._client.head_object(Bucket=self._bucket, Key=key)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                    return False
                raise
            return True

        return await to_thread.run_sync(head)

    async def delete(self, key: str) -> None:
        await to_thread.run_sync(lambda: self._client.delete_object(Bucket=self._bucket, Key=key))

    def signed_get_url(self, key: str, *, filename: str, expires_in: int) -> str:
        disposition = f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
        return self._client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentDisposition": disposition,
                "ResponseContentType": "application/octet-stream",
            },
            ExpiresIn=expires_in,
        )

    async def close(self) -> None:
        await to_thread.run_sync(self._client.close)
