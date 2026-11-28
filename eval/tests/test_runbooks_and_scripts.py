"""Automated tests for Day 25 operational runbooks, backup script, and S3 orphan reconciliation."""
from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import yaml

from scripts.reconcile_s3_orphans import (
    S3ObjectEntry,
    find_orphan_objects,
    reconcile_s3_orphans,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_release_dr_and_incident_runbooks_complete() -> None:
    runbook_dir = REPO_ROOT / "docs" / "runbooks"
    release_md = (runbook_dir / "release-checklist.md").read_text(encoding="utf-8")
    dr_md = (runbook_dir / "disaster-recovery.md").read_text(encoding="utf-8")
    incident_md = (runbook_dir / "incident-response.md").read_text(encoding="utf-8")

    assert "make release-check" in release_md
    assert "make smoke-live" in release_md
    assert "make latency-bench" in release_md
    assert "docker-compose.prod.yml" in release_md

    assert "pg_dump" in dr_md and "pg_restore" in dr_md
    assert "REINDEX INDEX idx_child_chunks_hnsw_cosine" in dr_md
    assert "reconcile_s3_orphans.py" in dr_md

    alerts_cfg = yaml.safe_load(
        (REPO_ROOT / "infra" / "prometheus" / "alerts.yml").read_text(encoding="utf-8")
    )
    alert_names = {
        rule["alert"]
        for group in alerts_cfg["groups"]
        for rule in group["rules"]
    }
    for alert_name in alert_names:
        assert alert_name in incident_md, f"Missing incident playbook for alert {alert_name}"


def test_backup_db_script_syntax_and_help() -> None:
    script = REPO_ROOT / "scripts" / "backup_db.sh"
    assert script.exists()
    syntax = subprocess.run(["bash", "-n", str(script)], check=False, capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr

    help_res = subprocess.run(
        ["bash", str(script), "--help"], check=False, capture_output=True, text=True
    )
    assert help_res.returncode == 0
    assert "--verify" in help_res.stdout


def test_find_orphan_objects_protects_referenced_and_grace_window() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    objects = [
        # Referenced upload (old) -> keep
        S3ObjectEntry("notebook-uploads", "uploads/nb1/s1/doc.pdf", 1024, now - timedelta(hours=24)),
        # Unreferenced upload (old) -> orphan
        S3ObjectEntry("notebook-uploads", "uploads/nb1/s2/abandoned.pdf", 2048, now - timedelta(hours=10)),
        # Unreferenced upload (recent within 6h grace window) -> keep
        S3ObjectEntry("notebook-uploads", "uploads/nb1/s3/inflight.pdf", 4096, now - timedelta(hours=2)),
        # Referenced audio (old) -> keep
        S3ObjectEntry("notebook-audio", "audio/nb1/a1.mp3", 8192, now - timedelta(hours=48)),
        # Expired scratch object -> orphan
        S3ObjectEntry("notebook-scratch", "scratch/job1/part0.json", 512, now - timedelta(hours=8)),
    ]
    orphans, skipped_recent = find_orphan_objects(
        objects,
        referenced_keys_by_bucket={
            "notebook-uploads": {"uploads/nb1/s1/doc.pdf"},
            "notebook-audio": {"audio/nb1/a1.mp3"},
            "notebook-scratch": set(),
        },
        scratch_bucket="notebook-scratch",
        now=now,
        grace_hours=6.0,
    )
    assert [(o.bucket, o.key) for o in orphans] == [
        ("notebook-uploads", "uploads/nb1/s2/abandoned.pdf"),
        ("notebook-scratch", "scratch/job1/part0.json"),
    ]
    assert skipped_recent == 1


@pytest.mark.asyncio
async def test_reconcile_s3_orphans_dry_run_vs_delete() -> None:
    old = datetime.now(UTC) - timedelta(hours=12)
    fake_objects = [
        S3ObjectEntry("notebook-uploads", "uploads/nb/keep.pdf", 100, old),
        S3ObjectEntry("notebook-uploads", "uploads/nb/orphan.pdf", 500, old),
    ]
    fake_refs = {
        "notebook-uploads": {"uploads/nb/keep.pdf"},
        "notebook-audio": set(),
        "notebook-scratch": set(),
    }

    with (
        patch("scripts.reconcile_s3_orphans.fetch_referenced_s3_keys", AsyncMock(return_value=fake_refs)),
        patch("scripts.reconcile_s3_orphans.list_bucket_objects", return_value=fake_objects),
        patch("scripts.reconcile_s3_orphans.storage_service.delete_object", return_value=True) as del_mock,
    ):
        dry_report = await reconcile_s3_orphans(dry_run=True, grace_hours=6.0)
        assert dry_report.dry_run is True
        assert len(dry_report.orphan_candidates) == 1
        assert dry_report.deleted_keys == []
        assert dry_report.reclaimed_bytes == 500
        del_mock.assert_not_called()

        del_report = await reconcile_s3_orphans(dry_run=False, grace_hours=6.0)
        assert del_report.dry_run is False
        assert del_report.deleted_keys == ["notebook-uploads/uploads/nb/orphan.pdf"]
        del_mock.assert_called_once_with("uploads/nb/orphan.pdf", bucket="notebook-uploads")
