# Testing and Development Guide

All commands assume your working directory is `notebook-clone/`.

## Quick Makefile Commands

| Command | Purpose |
|---|---|
| `make test` | Run backend pytest suite (`apps/api`, `worker`, `eval` excluding `@pytest.mark.integration`) |
| `make eval` | Run Day 22 120-QA RAG evaluation CI gate (`eval/run_eval.py`) |
| `make redteam` | Run Day 23 16-case prompt-injection red-team suite (`eval/red_team.py`) |
| `make security-test` | Run rate-limiter, tenant isolation, SSRF, and red-team test suites |
| `make observability-test` | Run Prometheus metrics, OpenTelemetry tracing, usage ledger, and CI workflow tests |
| `make smoke-test` | Run offline Day 25 smoke and latency-bench pytest suites |
| `make smoke-live` | Run 8-stage end-to-end smoke verification against a running Compose stack |
| `make latency-bench` | Run live retrieval (`< 400 ms`) & TTFT (`< 2.0 s`) latency SLA benchmark |
| `make release-check` | Run complete offline release check (Python tests, dataset validation, eval gate, red-team) |
| `make verify-containers` | Validate Compose configurations and build production Docker images |

## Granular Verification by Component

### Python Backend, Worker, and Evaluation (`FAST_EMBEDDING_FALLBACK=1`)

Using `FAST_EMBEDDING_FALLBACK=1` keeps offline unit runs fast without downloading full 2 GB embedding weights:

```bash
# All offline tests across API (222), Worker (119), and Eval (33)
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/pytest -q -m "not integration"

# Targeted component suites
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/pytest apps/api/tests -q -m "not integration"
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/pytest worker/tests -q
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/pytest eval/tests -q
```

### Dataset, Eval Gate, and Adversarial Verification

```bash
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/python -m eval.validate_dataset
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/python -m eval.run_eval --show-failures
FAST_EMBEDDING_FALLBACK=1 ../.venv/bin/python -m eval.red_team --show-cases
```

### Next.js Frontend (`apps/web`)

```bash
cd apps/web
npx tsc --noEmit
npm test
npm run build
```

Frontend verification covers `CitationBadge`, `remarkCitations`, and `useAudioSync` (`14` Node tests) alongside full TypeScript compilation and production Next.js build validation.

### Linting and Static Type Checking

Matches `.github/workflows/ci.yml`:

```bash
../.venv/bin/ruff check apps/api worker eval scripts
../.venv/bin/mypy apps/api/app/rag/citation_verifier.py \
  apps/api/app/rag/evidence.py \
  apps/api/app/core/rate_limit.py \
  apps/api/app/core/prompt_security.py \
  apps/api/app/core/ssrf_transport.py
```

## Live Stack Operations & Runbooks

When running the Docker Compose stack (`make up-cpu` or `make up-gpu`):

- Run full live validation: `make smoke-live && make latency-bench`
- Verify PostgreSQL backups: `./scripts/backup_db.sh --verify`
- Inspect orphaned MinIO objects (non-destructive): `../.venv/bin/python scripts/reconcile_s3_orphans.py --dry-run`
- Follow operational procedures in:
  - [Release Checklist](./runbooks/release-checklist.md)
  - [Disaster Recovery Runbook](./runbooks/disaster-recovery.md)
  - [Incident Response Runbook](./runbooks/incident-response.md)
