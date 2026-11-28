# Disaster Recovery & Storage Reconciliation Runbook

Operational procedures for backing up and restoring **ParadeDB PostgreSQL 16** (`pgvector` + `pg_search`), recovering **Redis 7**, and reconciling orphaned **MinIO / S3** objects.

---

## 1. ParadeDB PostgreSQL 16 Backup & Restore

### 1.1 Automated Logical Backups (`scripts/backup_db.sh`)
Backups use PostgreSQL custom archive format (`pg_dump -Fc`), preserving schemas, `VECTOR(1024)` embeddings, `JSONB` `map_summary` / `citations` / `usage` payloads, and Alembic version metadata.

```bash
cd notebook-clone

# Create timestamped backup in ./backups/ and verify archive + SHA-256 integrity
./scripts/backup_db.sh --verify

# Optional: also upload dump + .sha256 to cold S3/MinIO backup bucket
./scripts/backup_db.sh --verify --upload-s3
```

**Recommended production schedule**:
- Continuous WAL archiving to S3/MinIO cold storage (`archive_mode = on`)
- Daily cron/Beat `pg_dump -Fc` snapshot (`02:00 UTC`), retaining 14 daily and 4 weekly snapshots.

### 1.2 Full Database Restore Procedure
When recovering onto a fresh or replacement `paradedb/paradedb:latest-pg16` instance:

```bash
cd notebook-clone
BACKUP_FILE="./backups/notebooklm_<TIMESTAMP>.dump"

# 1. Verify backup checksum and archive readability before touching target DB
sha256sum -c "${BACKUP_FILE}.sha256"
pg_restore --list "${BACKUP_FILE}" | head -n 25

# 2. Stop API & Celery workers to prevent concurrent writes during restore
docker compose stop api worker-io worker-ml

# 3. Ensure target extensions exist (ParadeDB pgvector + pg_search)
docker compose exec db psql -U postgres -d notebooklm -c '
  CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
  CREATE EXTENSION IF NOT EXISTS "vector";
  CREATE EXTENSION IF NOT EXISTS "pg_search";
'

# 4. Restore schema and data cleanly
docker compose exec -T db pg_restore \
  -U postgres -d notebooklm --clean --if-exists --no-owner --single-transaction < "${BACKUP_FILE}"

# 5. Rebuild / verify HNSW vector and ParadeDB BM25 indexes
docker compose exec db psql -U postgres -d notebooklm -c "
  REINDEX INDEX idx_child_chunks_hnsw_cosine;
  REINDEX INDEX idx_child_chunks_bm25;
  ANALYZE parent_chunks;
  ANALYZE child_chunks;
"

# 6. Confirm schema, extensions, and table row counts
docker compose exec db psql -U postgres -d notebooklm -c "
  SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pg_search');
  SELECT 'users' AS tbl, count(*) FROM users
  UNION ALL SELECT 'notebooks', count(*) FROM notebooks
  UNION ALL SELECT 'sources', count(*) FROM sources
  UNION ALL SELECT 'child_chunks', count(*) FROM child_chunks
  UNION ALL SELECT 'artifacts', count(*) FROM artifacts;
"

# 7. Restart services and verify readiness + smoke test
docker compose start api worker-io worker-ml
curl -sf http://localhost:8000/health/ready
make smoke-live
```

---

## 2. Redis 7 Recovery & Cache Rebuild

Redis 7 holds three logical concerns:
1. **DB `0`**: `RedisQueryCache` (`rag:qcache:{nb}:{ver}:{hash}`), ingestion SSE streams (`source:events:{id}`), scratch keys (`scratch:{id}:*`), and token-bucket rate-limiter keys (`rl:tb:*`).
2. **DB `1` / `2`**: Celery broker queues (`ingest_io`, `ingest_ocr_gpu`, `studio_tts`, `studio_tts_gpu`) and task results.

**Recovery behavior**:
- If Redis restarts cleanly, `--save 60 1` RDB persistence restores recent keys automatically.
- If Redis state is lost completely:
  - Rate limiters (`RATE_LIMIT_FAIL_OPEN=true`) avoid dropping traffic during transient disconnects and recreate `rl:tb:*` hashes automatically on next request.
  - `RedisQueryCache` safely experiences cold misses and repopulates organically.
  - Any `sources` left stuck in `queued`/`parsing`/`embedding` after broker loss can be re-queued or cleaned up cleanly:
    ```bash
    docker compose exec db psql -U postgres -d notebooklm -c \
      "UPDATE sources SET status='failed', error='Interrupted by Redis broker outage; re-confirm upload.' WHERE status IN ('queued','parsing','ocr','chunking','embedding','summarizing') AND updated_at < NOW() - INTERVAL '30 minutes';"
    ```

---

## 3. Orphaned MinIO / S3 Object Reconciliation

Orphaned S3 objects can accumulate when clients request `/upload-url` and abandon direct `PUT` uploads, when Celery ingestion crashes prior to scratch cleanup, or when manual DB restores roll back deleted source/artifact records.

Use `scripts/reconcile_s3_orphans.py` to reconcile `notebook-uploads`, `notebook-audio`, and `notebook-scratch` against PostgreSQL `sources.storage_key` and `artifacts.audio_key`.

- **Safety Guarantees**:
  - Defaults to **`--dry-run`** (never mutates buckets unless `--delete` is explicitly supplied).
  - Enforces a **grace period (`--grace-hours`, default `6.0`)** based on object `LastModified` so active uploads or running ingestion chords are never deleted.

```bash
cd notebook-clone

# 1. Inspect orphaned keys safely (dry-run default)
.venv/bin/python scripts/reconcile_s3_orphans.py --dry-run --grace-hours 6

# 2. Machine-readable JSON audit report
.venv/bin/python scripts/reconcile_s3_orphans.py --dry-run --json

# 3. Purge confirmed expired orphans (irreversible)
.venv/bin/python scripts/reconcile_s3_orphans.py --delete --grace-hours 6
```

Verify MinIO bucket health and object counts directly if needed:
```bash
docker compose exec minio mc ls --recursive local/notebook-uploads | wc -l
docker compose exec minio mc ls --recursive local/notebook-audio | wc -l
```
