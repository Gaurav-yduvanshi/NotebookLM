# Incident Response & Prometheus SLO Alert Playbook

This playbook maps each SLO alert rule in `infra/prometheus/alerts.yml` to diagnostic queries, Jaeger trace correlation, and concrete remediation steps.

---

## 1. Cross-Service Trace & Log Correlation

Every FastAPI response returns two correlation headers:
- **`X-Request-Id`**: Structlog request correlation ID (`request_id` field across JSON logs).
- **`X-Trace-Id`**: 32-hex OpenTelemetry W3C Trace ID propagated into RAG stages, SQLAlchemy (`db.*`), S3 (`s3.*`), LLM (`llm.stream` / `llm.complete`), TTS (`tts.*`), and Celery worker tasks (`celery.task/*`).

```bash
# 1. Filter API logs for a failing request or trace ID
docker compose logs api --since 15m | grep "<TRACE_OR_REQUEST_ID>"

# 2. Inspect end-to-end distributed spans in Jaeger UI
open "http://localhost:16686/trace/<TRACE_ID>"

# 3. Inspect active Prometheus alert states
curl -s http://localhost:9090/api/v1/alerts | jq '.data.alerts'
```

---

## 2. Alert Playbooks (`infra/prometheus/alerts.yml`)

### Alert 1: `HighApi5xxErrorRate` (`severity: critical`)
- **Trigger**: HTTP `5xx` error ratio exceeds `5%` over 5 minutes.
- **Immediate Triage**:
  1. Check `/health/ready` for PostgreSQL or Redis outages:
     ```bash
     curl -i http://localhost:8000/health/ready
     ```
  2. Inspect recent `5xx` log entries and tracebacks:
     ```bash
     docker compose logs --tail=200 api | grep -E "status=500|exception|Traceback"
     ```
  3. Inspect `notebook_http_requests_total{status_code=~"5.."}` in Prometheus (`:9090`) to isolate the affected `route` template.
- **Remediation**:
  - If DB/Redis down: restore container health (`docker compose up -d db redis`) and check connection pool errors.
  - If triggered right after deployment: execute the rollback steps in `docs/runbooks/release-checklist.md`.

---

### Alert 2: `RagRetrievalLatencyBreach` (`severity: warning`)
- **Trigger**: `histogram_quantile(0.95, sum(rate(notebook_rag_stage_duration_seconds_bucket{stage="retrieve"}[5m])) by (le)) > 0.4` (`400 ms`).
- **Immediate Triage**:
  1. Check Jaeger traces for `rag.embed_query` vs `rag.retrieval.hybrid` durations.
  2. Verify startup warmup completed (`rag_models_warmed` in `api` logs) so `BAAI/bge-m3` is not cold-loading on request threads:
     ```bash
     docker compose logs api | grep -E "rag_model_runtime|rag_models_warmed"
     ```
  3. Check PostgreSQL HNSW and ParadeDB BM25 query plans (`EXPLAIN ANALYZE`) and confirm `idx_child_chunks_hnsw_cosine` / `idx_child_chunks_bm25` exist.
- **Remediation**:
  - Ensure `RAG_WARMUP_ON_STARTUP=true` is active in Compose/production environment.
  - Run `ANALYZE child_chunks;` (or `REINDEX INDEX` if post-restore bloat occurred).
  - Verify `api` container is not CPU-throttled (`docker stats notebook-api`).

---

### Alert 3: `RagTtftSlaBreach` (`severity: warning`)
- **Trigger**: `histogram_quantile(0.95, sum(rate(notebook_rag_stage_duration_seconds_bucket{stage="ttft"}[5m])) by (le)) > 2.0` (`2.0 s`).
- **Immediate Triage**:
  1. Break down stage histograms in Prometheus (`stage="retrieve"`, `stage="rerank"`, `stage="parent_preload"`, `stage="ttft"`) and check `notebook_llm_request_duration_seconds`.
  2. Verify whether reasoning thinking mode was inadvertently enabled for chat (`NVIDIA_CHAT_ENABLE_THINKING=true` causes reasoning models to emit `reasoning_content` before visible `delta.content` tokens).
  3. Verify CPU reranker tuning (`RERANKER_BATCH_SIZE=8`, `RERANKER_MAX_LENGTH=256`, `RERANKER_CANDIDATE_LIMIT=6` or Cohere API reranking via `COHERE_API_KEY`).
- **Remediation**:
  - Set `NVIDIA_CHAT_ENABLE_THINKING=false` and `RAG_WARMUP_ON_STARTUP=true` in deployment env and recreate `api`.
  - If upstream LLM provider (`NVIDIA_BASE_URL` / OpenAI) has elevated latency, check `notebook_llm_requests_total{status="error"}` and switch `LLM_PROVIDER` fallback if necessary.

---

### Alert 4: `CeleryTaskFailureBurst` (`severity: warning`)
- **Trigger**: `increase(notebook_celery_tasks_total{status="error"}[5m]) > 0`.
- **Immediate Triage**:
  1. Inspect failed worker tasks and trace IDs:
     ```bash
     docker compose logs --tail=200 worker-io worker-ml | grep -E "ERROR|Task .* raised|handle_ingestion_failure"
     ```
  2. Query failed sources/artifacts in ParadeDB:
     ```bash
     docker compose exec db psql -U postgres -d notebooklm -c \
       "SELECT id, type, status, error, updated_at FROM sources WHERE status='failed' ORDER BY updated_at DESC LIMIT 10;"
     ```
  3. Check worker Prometheus targets (`worker-io:9101`, `worker-ml:9102`) and GPU/memory limits (`OOMKilled` via `docker inspect`).
- **Remediation**:
  - For CUDA/memory pressure on `worker-ml`: confirm `TTS_UNLOAD_AFTER_TASK=true`, `TTS_LOCAL_GPU_CONCURRENCY=1`, and `--max-tasks-per-child` settings.
  - For stuck chords or transient S3/LLM outages: verify `sources.status` transitioned to `failed` via `on_error(handle_ingestion_failure)` and instruct client retry or re-confirm.

---

### Alert 5: `RateLimitBackendErrors` (`severity: warning`)
- **Trigger**: `increase(notebook_rate_limit_decisions_total{decision="fail_open_error"}[5m]) > 0`.
- **Immediate Triage**:
  1. Check Redis container health and memory saturation (`used_memory` vs `maxmemory 512mb`):
     ```bash
     docker compose exec redis redis-cli ping
     docker compose exec redis redis-cli info memory | grep -E "used_memory_human|maxmemory_human|evicted_keys"
     ```
  2. Check API logs for `rate_limit.backend_error`.
- **Remediation**:
  - Restore Redis connectivity immediately. Note that with `RATE_LIMIT_FAIL_OPEN=true`, user traffic remains available during transient Redis blips, whereas `RATE_LIMIT_FAIL_OPEN=false` fails closed with `503 Service Unavailable`.
  - If Redis OOM eviction is occurring, clear non-essential `rag:qcache:*` keys or increase `--maxmemory`.
