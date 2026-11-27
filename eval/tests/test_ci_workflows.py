"""Automated validation suite for Day 24 GitHub Actions CI/CD, Prometheus & Compose configs."""
from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_ci_workflow_valid_and_enforces_quality_eval_and_security_gates() -> None:
    ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.exists(), f"Missing CI workflow: {ci_path}"

    raw_text = ci_path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    assert isinstance(data, dict)
    assert "jobs" in data

    jobs = data["jobs"]
    for required_job in (
        "lint-and-typecheck",
        "backend-eval-and-security-gates",
        "migration-and-integration",
    ):
        assert required_job in jobs, f"Missing CI job: {required_job}"

    assert "eval.validate_dataset" in raw_text
    assert "eval.run_eval" in raw_text
    assert "eval.red_team" in raw_text
    assert "alembic" in raw_text and "upgrade head" in raw_text
    assert "paradedb/paradedb:latest-pg16" in raw_text
    assert "redis:7-alpine" in raw_text


def test_container_pipeline_workflow_targets_ghcr_and_existing_dockerfiles() -> None:
    wf_path = REPO_ROOT / ".github" / "workflows" / "containers.yml"
    assert wf_path.exists(), f"Missing containers workflow: {wf_path}"

    raw_text = wf_path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    assert isinstance(data, dict)
    assert data["env"]["REGISTRY"] == "ghcr.io"

    jobs = data["jobs"]
    assert "build-and-verify" in jobs
    assert "build-gpu-worker" in jobs

    matrix_entries = jobs["build-and-verify"]["strategy"]["matrix"]["include"]
    dockerfiles = [entry["dockerfile"] for entry in matrix_entries]
    assert set(dockerfiles) == {
        "infra/docker/Dockerfile.api",
        "infra/docker/Dockerfile.worker-io",
        "infra/docker/Dockerfile.worker-ml.cpu",
        "infra/docker/Dockerfile.web",
    }
    for rel_df in [*dockerfiles, "infra/docker/Dockerfile.worker-ml"]:
        assert (REPO_ROOT / rel_df).exists(), f"Referenced Dockerfile missing: {rel_df}"

    assert "aquasecurity/trivy-action" in raw_text
    assert "docker/build-push-action" in raw_text


def test_prometheus_and_prod_compose_configs_valid() -> None:
    prom_cfg = yaml.safe_load(
        (REPO_ROOT / "infra" / "prometheus" / "prometheus.yml").read_text(encoding="utf-8")
    )
    scrape_jobs = {job["job_name"] for job in prom_cfg["scrape_configs"]}
    assert {"notebook-api", "notebook-worker-io", "notebook-worker-ml"} <= scrape_jobs

    alerts_cfg = yaml.safe_load(
        (REPO_ROOT / "infra" / "prometheus" / "alerts.yml").read_text(encoding="utf-8")
    )
    alert_names = {
        rule["alert"]
        for group in alerts_cfg["groups"]
        for rule in group["rules"]
    }
    assert {
        "HighApi5xxErrorRate",
        "RagRetrievalLatencyBreach",
        "RagTtftSlaBreach",
        "CeleryTaskFailureBurst",
        "RateLimitBackendErrors",
    } <= alert_names

    prod_compose = yaml.safe_load(
        (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    )
    expected_svcs = (
        "db",
        "redis",
        "minio",
        "api",
        "worker-io",
        "worker-ml",
        "web",
        "prometheus",
        "jaeger",
    )
    for svc in expected_svcs:
        assert svc in prod_compose["services"]
