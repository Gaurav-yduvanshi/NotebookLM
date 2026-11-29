"""
apps/api/app/services/storage_service.py
========================================
S3 / MinIO storage service for presigned upload/download URLs and object management.
"""
from __future__ import annotations

from typing import Any

import boto3
import structlog
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import ClientError
from opentelemetry.trace import SpanKind

from app.core.config import settings
from app.core.tracing import start_span

log = structlog.get_logger(__name__)


class StorageService:
    """Manages S3 / MinIO client connections and presigned URL operations."""

    def __init__(self) -> None:
        self._client: BaseClient | None = None

    @property
    def client(self) -> BaseClient:
        """Lazily initialize boto3 S3 client."""
        if self._client is None:
            self._client = boto3.client(
                "s3",
                endpoint_url=settings.S3_ENDPOINT_URL,
                aws_access_key_id=settings.S3_ACCESS_KEY_ID,
                aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
                region_name=settings.S3_REGION,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                ),
            )
        return self._client

    @property
    def presign_client(self) -> BaseClient:
        """Create a client whose endpoint is reachable by browser clients."""
        return boto3.client(
            "s3",
            endpoint_url=settings.S3_PUBLIC_ENDPOINT_URL,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID,
            aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
            region_name=settings.S3_REGION,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
        )

    def generate_presigned_upload_url(
        self,
        key: str,
        mime_type: str,
        bucket: str | None = None,
        expires_in: int | None = None,
    ) -> str:
        """
        Generate a presigned PUT URL allowing the client to upload directly to S3.

        The upload request must include the matching Content-Type header.
        """
        bucket_name = bucket or settings.S3_BUCKET_UPLOADS
        expires = expires_in or settings.S3_UPLOAD_URL_EXPIRY
        params: dict[str, Any] = {
            "Bucket": bucket_name,
            "Key": key,
            "ContentType": mime_type,
        }
        return str(
            self.presign_client.generate_presigned_url(
                ClientMethod="put_object",
                Params=params,
                ExpiresIn=expires,
            )
        )

    def generate_presigned_view_url(
        self,
        key: str,
        bucket: str | None = None,
        expires_in: int | None = None,
    ) -> str:
        """
        Generate a short-lived presigned GET URL for viewing or streaming an object.
        """
        bucket_name = bucket or settings.S3_BUCKET_UPLOADS
        expires = expires_in or settings.S3_VIEW_URL_EXPIRY
        params: dict[str, Any] = {
            "Bucket": bucket_name,
            "Key": key,
        }
        return str(
            self.presign_client.generate_presigned_url(
                ClientMethod="get_object",
                Params=params,
                ExpiresIn=expires,
            )
        )

    def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str,
        bucket: str | None = None,
    ) -> str:
        """Upload raw bytes (e.g., synthesized podcast MP3) to S3/MinIO."""
        bucket_name = bucket or settings.S3_BUCKET_UPLOADS
        with start_span(
            "s3.put_object",
            kind=SpanKind.CLIENT,
            attributes={
                "s3.bucket": bucket_name,
                "s3.key": key,
                "s3.size_bytes": len(data),
            },
        ):
            self.ensure_bucket_exists(bucket=bucket_name)
            self.client.put_object(
                Bucket=bucket_name,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        log.info(
            "s3_object_uploaded",
            bucket=bucket_name,
            key=key,
            size_bytes=len(data),
            content_type=content_type,
        )
        return key

    def delete_object(self, key: str, bucket: str | None = None) -> bool:
        """Delete an object from S3."""
        bucket_name = bucket or settings.S3_BUCKET_UPLOADS
        try:
            with start_span(
                "s3.delete_object",
                kind=SpanKind.CLIENT,
                attributes={"s3.bucket": bucket_name, "s3.key": key},
            ):
                self.client.delete_object(Bucket=bucket_name, Key=key)
            log.info("s3_object_deleted", bucket=bucket_name, key=key)
            return True
        except Exception as exc:
            log.warning("s3_delete_failed", bucket=bucket_name, key=key, error=str(exc))
            return False

    def ensure_bucket_exists(self, bucket: str | None = None) -> None:
        """Create bucket if it doesn't exist (primarily for MinIO local dev)."""
        bucket_name = bucket or settings.S3_BUCKET_UPLOADS
        try:
            self.client.head_bucket(Bucket=bucket_name)
        except ClientError:
            try:
                self.client.create_bucket(Bucket=bucket_name)
                log.info("s3_bucket_created", bucket=bucket_name)
            except Exception as exc:
                log.warning("s3_bucket_create_failed", bucket=bucket_name, error=str(exc))


storage_service = StorageService()
