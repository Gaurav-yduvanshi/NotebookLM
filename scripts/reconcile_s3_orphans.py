"""Orphaned MinIO / S3 object reconciliation tool for Day 25 DR runbooks.

Compares object keys in ``notebook-uploads``, ``notebook-audio``, and
``notebook-scratch`` against active PostgreSQL references (``sources.storage_key``
and ``artifacts.audio_key``). Defaults to ``--dry-run`` and enforces a grace
window (default 6 hours) so in-flight uploads or Celery chords are untouched.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

_ROOT = Path(__file__).resolve().parent.parent
_API_DIR = _ROOT / "apps" / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.orm import Artifact, Source
from app.services.storage_service import storage_service
from pydantic import BaseModel, Field
from sqlalchemy import select


@dataclass(frozen=True, slots=True)
class S3ObjectEntry:
    """Normalized S3/MinIO object metadata used for orphan reconciliation."""

    bucket: str
    key: str
    size: int
    last_modified: datetime


class OrphanReconcileReport(BaseModel):
    """Structured reconciliation summary emitted in CLI text or JSON mode."""

    dry_run: bool
    grace_hours: float
    referenced_upload_keys: int
    referenced_audio_keys: int
    scanned_objects: int
    orphan_candidates: list[dict[str, Any]] = Field(default_factory=list)
    deleted_keys: list[str] = Field(default_factory=list)
    skipped_within_grace: int = 0
    reclaimed_bytes: int = 0


def find_orphan_objects(
    objects: Iterable[S3ObjectEntry],
    *,
    referenced_keys_by_bucket: Mapping[str, set[str]],
    scratch_bucket: str,
    now: datetime | None = None,
    grace_hours: float = 6.0,
) -> tuple[list[S3ObjectEntry], int]:
    """Identify expired S3 objects unreferenced in PostgreSQL."""
    ref_time = now or datetime.now(UTC)
    cutoff = ref_time - timedelta(hours=max(0.0, grace_hours))

    orphans: list[S3ObjectEntry] = []
    skipped_recent = 0

    for obj in objects:
        lm = obj.last_modified if obj.last_modified.tzinfo else obj.last_modified.replace(tzinfo=UTC)
        is_scratch = obj.bucket == scratch_bucket
        referenced = obj.key in referenced_keys_by_bucket.get(obj.bucket, set())
        if referenced and not is_scratch:
            continue
        if lm > cutoff:
            skipped_recent += 1
            continue
        orphans.append(obj)

    return orphans, skipped_recent


async def fetch_referenced_s3_keys() -> dict[str, set[str]]:
    """Query PostgreSQL for all active ``storage_key`` and ``audio_key`` values."""
    async with AsyncSessionLocal() as session:
        src_rows = (
            await session.execute(select(Source.storage_key).where(Source.storage_key.is_not(None)))
        ).scalars().all()
        art_rows = (
            await session.execute(select(Artifact.audio_key).where(Artifact.audio_key.is_not(None)))
        ).scalars().all()
    return {
        settings.S3_BUCKET_UPLOADS: {str(k) for k in src_rows if k},
        settings.S3_BUCKET_AUDIO: {str(k) for k in art_rows if k},
        settings.S3_BUCKET_SCRATCH: set(),
    }


def list_bucket_objects(buckets: Iterable[str]) -> list[S3ObjectEntry]:
    """List all objects across the configured MinIO / S3 buckets."""
    client = storage_service.client
    entries: list[S3ObjectEntry] = []
    paginator = client.get_paginator("list_objects_v2")
    for bucket in buckets:
        try:
            client.head_bucket(Bucket=bucket)
        except ClientError as exc:
            print(f"[reconcile] skipping unavailable bucket '{bucket}': {exc}", file=sys.stderr)
            continue
        for page in paginator.paginate(Bucket=bucket):
            for item in page.get("Contents") or []:
                entries.append(
                    S3ObjectEntry(
                        bucket=bucket,
                        key=str(item["Key"]),
                        size=int(item.get("Size", 0)),
                        last_modified=item["LastModified"],
                    )
                )
    return entries


async def reconcile_s3_orphans(
    *,
    dry_run: bool = True,
    grace_hours: float = 6.0,
) -> OrphanReconcileReport:
    """Reconcile S3/MinIO buckets against PostgreSQL and optionally delete orphans."""
    referenced = await fetch_referenced_s3_keys()
    buckets = [
        settings.S3_BUCKET_UPLOADS,
        settings.S3_BUCKET_AUDIO,
        settings.S3_BUCKET_SCRATCH,
    ]
    objects = list_bucket_objects(buckets)
    orphans, skipped_recent = find_orphan_objects(
        objects,
        referenced_keys_by_bucket=referenced,
        scratch_bucket=settings.S3_BUCKET_SCRATCH,
        grace_hours=grace_hours,
    )

    deleted_keys: list[str] = []
    reclaimed = sum(o.size for o in orphans)
    if not dry_run:
        for obj in orphans:
            if storage_service.delete_object(obj.key, bucket=obj.bucket):
                deleted_keys.append(f"{obj.bucket}/{obj.key}")

    return OrphanReconcileReport(
        dry_run=dry_run,
        grace_hours=grace_hours,
        referenced_upload_keys=len(referenced.get(settings.S3_BUCKET_UPLOADS, set())),
        referenced_audio_keys=len(referenced.get(settings.S3_BUCKET_AUDIO, set())),
        scanned_objects=len(objects),
        orphan_candidates=[
            {
                "bucket": o.bucket,
                "key": o.key,
                "size": o.size,
                "last_modified": o.last_modified.isoformat(),
            }
            for o in orphans
        ],
        deleted_keys=deleted_keys,
        skipped_within_grace=skipped_recent,
        reclaimed_bytes=reclaimed,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile orphaned MinIO/S3 objects against PostgreSQL records."
    )
    mode_grp = parser.add_mutually_exclusive_group()
    mode_grp.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Report orphaned keys without deleting (default)",
    )
    mode_grp.add_argument(
        "--delete",
        action="store_true",
        help="Delete expired orphaned objects from S3/MinIO",
    )
    parser.add_argument(
        "--grace-hours",
        type=float,
        default=6.0,
        help="Minimum age (hours) before unreferenced objects are eligible for deletion",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON report")
    args = parser.parse_args(argv)

    dry_run = not args.delete
    report = asyncio.run(reconcile_s3_orphans(dry_run=dry_run, grace_hours=args.grace_hours))
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(
            f"S3 Orphan Reconciliation (dry_run={report.dry_run}, grace_hours={report.grace_hours}): "
            f"scanned={report.scanned_objects}, referenced_uploads={report.referenced_upload_keys}, "
            f"referenced_audio={report.referenced_audio_keys}, orphans={len(report.orphan_candidates)}, "
            f"skipped_recent={report.skipped_within_grace}, deleted={len(report.deleted_keys)}, "
            f"reclaimable_bytes={report.reclaimed_bytes}"
        )
        for cand in report.orphan_candidates:
            print(f"  - {cand['bucket']}/{cand['key']} ({cand['size']} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
