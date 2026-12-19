"""Object storage abstraction - Cloudflare R2 today (S3-compatible).

Same layout as the reference project: a small backend protocol, an R2
implementation built on boto3, and shared upload validation / key building.
The bucket must be public (r2.dev subdomain or a custom domain) so
``R2_PUBLIC_BASE_URL`` returns working links.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from fastapi import HTTPException, UploadFile, status

from app.config.logger import get_logger
from app.config.settings import settings

logger = get_logger(__name__)


@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    image_url: str
    content_type: str
    file_size: int


class ObjectStorageBackend(Protocol):
    def upload(
        self,
        *,
        storage_key: str,
        content: bytes,
        content_type: str,
    ) -> str:
        """Upload bytes and return the public URL."""

    def download(self, storage_key: str) -> tuple[bytes, str] | None:
        """Download bytes and content type for an object, or None if missing."""

    def delete(self, storage_key: str) -> None:
        """Remove an object from storage."""


class R2StorageBackend:
    def __init__(self) -> None:
        import boto3

        endpoint = f"https://{settings.R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=settings.R2_ACCESS_KEY_ID,
            aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
            region_name=settings.R2_REGION,
        )
        self._bucket = settings.R2_BUCKET_NAME
        self._public_base = settings.R2_PUBLIC_BASE_URL.rstrip("/")
        logger.info(
            "R2 storage backend initialized (bucket='%s' endpoint='%s')",
            self._bucket,
            endpoint,
        )

    def upload(
        self,
        *,
        storage_key: str,
        content: bytes,
        content_type: str,
    ) -> str:
        self._client.put_object(
            Bucket=self._bucket,
            Key=storage_key,
            Body=content,
            ContentType=content_type,
        )
        logger.info(
            "R2 upload stored key='%s' bytes=%d type=%s",
            storage_key,
            len(content),
            content_type,
        )
        return f"{self._public_base}/{storage_key}"

    def delete(self, storage_key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=storage_key)
        logger.info("R2 delete key='%s'", storage_key)

    def download(self, storage_key: str) -> tuple[bytes, str] | None:
        try:
            obj = self._client.get_object(Bucket=self._bucket, Key=storage_key)
        except Exception:
            logger.warning("R2 download missing key='%s'", storage_key)
            return None
        content = obj["Body"].read()
        content_type = obj.get("ContentType", "") or ""
        logger.debug(
            "R2 download key='%s' bytes=%d", storage_key, len(content)
        )
        return content, content_type


def get_storage_backend() -> ObjectStorageBackend:
    backend = settings.STORAGE_BACKEND.lower()
    if backend == "r2":
        return R2StorageBackend()
    logger.error("Unsupported STORAGE_BACKEND configured: %s", settings.STORAGE_BACKEND)
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unsupported STORAGE_BACKEND: {settings.STORAGE_BACKEND}",
    )


async def validate_upload_file(file: UploadFile) -> tuple[bytes, str, int]:
    """Validate file type/size and return content, content_type, and size."""
    content_type = (file.content_type or "").lower()
    if content_type not in settings.FILE_ALLOWED_TYPES:
        logger.warning(
            "File type not allowed: name='%s' type=%s",
            file.filename,
            file.content_type,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"نوع الملف '{file.content_type}' غير مسموح. "
                f"المسموح: {', '.join(settings.FILE_ALLOWED_TYPES)}"
            ),
        )

    content = await file.read()
    file_size = len(content)
    max_bytes = settings.FILE_ALLOWED_SIZE * 1024 * 1024
    if file_size > max_bytes:
        logger.warning(
            "File too large: name='%s' size=%d limit=%d",
            file.filename,
            file_size,
            max_bytes,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"حجم الملف أكبر من {settings.FILE_ALLOWED_SIZE} ميجابايت.",
        )
    if file_size == 0:
        logger.warning("Empty file rejected: name='%s'", file.filename)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="الملف فاضي.",
        )
    logger.debug(
        "File validated: name='%s' type=%s size=%d",
        file.filename,
        content_type,
        file_size,
    )
    return content, content_type, file_size


def build_storage_key(
    *,
    church_id: int,
    entity_type: str,
    entity_id: str,
    file_name: str,
) -> str:
    """Deterministic path layout: church/entity/id/unique_name."""
    safe_name = file_name.replace("/", "_").replace("\\", "_")
    unique = uuid.uuid4().hex
    return f"{church_id}/{entity_type}/{entity_id}/{unique}_{safe_name}"
