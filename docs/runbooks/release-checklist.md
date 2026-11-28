# Release Checklist & Production Deployment Runbook

This runbook governs pre-release verification, immutable container publishing, production rollouts, and emergency rollbacks for **NotebookLM Enterprise Clone**.

---

## 1. Pre-Release Quality, Eval, Security & SLA Gates

Execute every gate from `notebook-clone/` before tagging a release (`vX.Y.Z`):

```bash
cd notebook-clone

# 1. Lint & strict static type checks
.venv/bin/ruff check --select E9,F821,F822,F823 apps/api worker eval scripts
.venv/bin/ruff check eval scripts
.venv/bin/mypy --config-file apps/api/pyproject.toml \
  apps/api/app/core/metrics.py \
  apps/api/app/core/tracing.py \
  apps/api/app/core/logging.py \
  apps/api/app/services/usage_service.py \
  worker/telemetry.py

# 2. Full offline test suite, Day 22 RAG eval (>=85% faithfulness), Day 23 red-team, Day 25 smoke
make release-check

# 3. Frontend strict TypeScript, unit tests, and production Next.js build
(cd apps/web && npx tsc --noEmit && npm test && npm run build)

# 4. Compose config validation & multi-image build verification
make verify-containers
```

### Live-Stack Release Verification (Staging / Pre-Prod)

Start the full stack with observability enabled and validate live SLA compliance (`retrieval < 400 ms`, `TTFT < 2.0 s`):

```bash
cd notebook-clone
OTEL_EXPORTER_TYPE=otlp docker compose --profile observability up --build -d

# Wait for healthy dependencies & API model warmup
curl -sf http://localhost:8000/health
curl -sf http://localhost:8000/health/ready
curl -sf http://localhost:3000/api/health
curl -sf http://localhost:8000/metrics | head -n 20

# Execute 8-stage end-to-end smoke suite against live services
make smoke-live

# Execute live retrieval & TTFT latency benchmark (p95 retrieval <= 400ms, p95 TTFT <= 2000ms)
make latency-bench
```

---

## 2. Semantic Release Tagging & GHCR Publishing

`.github/workflows/ci.yml` and `.github/workflows/containers.yml` automate release artifact generation:

1. Ensure `main` is green in **CI Quality, Migration, Eval & Security Gates** (`lint-and-typecheck`, `backend-eval-and-security-gates`, `migration-and-integration`).
2. Tag and push a semantic version tag:
   ```bash
   git tag -a v1.0.0 -m "Release v1.0.0: Day 25 release readiness"
   git push origin v1.0.0
   ```
3. Verify **Production Container Build & GHCR Release Pipeline** (`.github/workflows/containers.yml`):
   - Builds and smoke-tests `notebooklm-api`, `notebooklm-worker-io`, `notebooklm-worker-ml` (CPU), `notebooklm-web`, and `notebooklm-worker-ml-gpu` (CUDA 12.4).
   - Executes Trivy `CRITICAL,HIGH` CVE scans on every built image.
   - Publishes signed GHCR images (`ghcr.io/<owner>/notebooklm-*:<version>`) with Buildx **SBOM** and **SLSA provenance** attestations.

---

## 3. Production Deployment Procedure (`docker-compose.prod.yml`)

### 3.1 Environment & Secret Checklist
Before running `docker-compose.prod.yml`, verify all required production variables are populated with non-default secrets:
- `POSTGRES_PASSWORD` (strong database secret)
- `MINIO_ROOT_USER` & `MINIO_ROOT_PASSWORD` (or AWS S3 IAM credentials)
- `JWT_SECRET_KEY` (256-bit cryptographically random secret)
- `NVIDIA_API_KEY` / `OPENAI_API_KEY` / `COHERE_API_KEY`
- `CORS_ORIGINS` (strict allow-listed frontend origin)
- `METRICS_AUTH_TOKEN` (Bearer token protecting `/metrics`)
- `RAG_WARMUP_ON_STARTUP=true` and `NVIDIA_CHAT_ENABLE_THINKING=false` (recommended for `< 2.0 s` TTFT SLA)

### 3.2 Zero-Downtime Migration & Rollout Steps
1. **Take a pre-deploy database snapshot** (see `docs/runbooks/disaster-recovery.md`):
   ```bash
   ./scripts/backup_db.sh --verify
   ```
2. **Pull immutable release images**:
   ```bash
   export IMAGE_TAG=v1.0.0
   export GHCR_OWNER=gaurav-yduvanshi
   docker compose -f docker-compose.prod.yml pull
   ```
3. **Verify ParadeDB extensions & run forward-compatible Alembic migrations**:
   ```bash
   docker compose -f docker-compose.prod.yml up -d db redis minio
   docker compose -f docker-compose.prod.yml exec db psql -U postgres -d notebooklm -c \
     "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_search');"
   docker compose -f docker-compose.prod.yml run --rm --no-deps api \
     alembic -c alembic.ini upgrade head
   ```
4. **Roll application, workers, and observability services**:
   ```bash
   docker compose -f docker-compose.prod.yml up -d api worker-io worker-ml web prometheus jaeger
   ```
5. **Post-deploy verification**:
   ```bash
   curl -sf http://localhost:8000/health/ready
   curl -sf -H "Authorization: Bearer ${METRICS_AUTH_TOKEN}" http://localhost:8000/metrics | head -n 15
   python -m eval.smoke_test --mode live --metrics-token "${METRICS_AUTH_TOKEN}"
   python -m eval.latency_bench --backend live-api --queries 5 --metrics-token "${METRICS_AUTH_TOKEN}"
   ```
   Confirm Prometheus (`http://localhost:9090/alerts`) shows all 5 SLO rules loaded with zero firing alerts and Jaeger (`http://localhost:16686`) receives spans for `notebook-api`, `notebook-worker-io`, and `notebook-worker-ml`.

---

## 4. Rollback Procedure

If post-deploy smoke tests fail or `HighApi5xxErrorRate` / SLA alerts trigger:

1. **Revert container tag immediately**:
   ```bash
   export IMAGE_TAG=<previous_known_good_tag>
   docker compose -f docker-compose.prod.yml up -d api worker-io worker-ml web
   ```
2. **Database rollback (only if a schema migration introduced regressions)**:
   - Prefer forward-fix migrations in production; if reverting `0001`-style schema changes, run:
     ```bash
     docker compose -f docker-compose.prod.yml run --rm --no-deps api \
       alembic -c alembic.ini downgrade -1
     ```
   - Or restore the pre-deploy custom dump using `docs/runbooks/disaster-recovery.md`.
3. **Invalidate stale cached answers if retrieval logic changed**:
   ```bash
   docker compose -f docker-compose.prod.yml exec redis redis-cli --scan --pattern "rag:qcache:*" | xargs -r docker compose -f docker-compose.prod.yml exec -T redis redis-cli DEL
   ```
4. **Re-run `make smoke-live`** to verify recovery.
