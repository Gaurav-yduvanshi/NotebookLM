# API Reference

The FastAPI backend serves REST JSON endpoints and Server-Sent Events (SSE) streams on port `8000`. Interactive OpenAPI documentation is automatically exposed at **`/docs`** (Swagger UI) and **`/redoc`** whenever `APP_ENV != "production"`.

All tenant-owned endpoints require a Bearer JWT token issued by `/auth/register` or `/auth/login`, and emit standard token-bucket headers:

- `X-RateLimit-Limit`
- `X-RateLimit-Remaining`
- `X-RateLimit-Reset`
- `Retry-After` (returned on HTTP `429`)

## Endpoints by Domain

### Authentication (`/auth`)

| Method | Path | Auth | Rate Limit Scope | Description |
|---|---|---|---|---|
| `POST` | `/auth/register` | Public | IP (`auth_register`) | Create a user account with Argon2id password hashing and return an access token |
| `POST` | `/auth/login` | Public | IP (`auth_login`) | Verify credentials and issue an HS256 JWT access token |

### Notebooks & Usage (`/notebooks`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/notebooks` | Bearer JWT | List notebooks owned by the authenticated user |
| `POST` | `/notebooks` | Bearer JWT | Create a new isolated notebook |
| `GET` | `/notebooks/{notebook_id}` | Bearer JWT | Fetch notebook details and source counts |
| `PATCH` | `/notebooks/{notebook_id}` | Bearer JWT | Update notebook title/metadata (increments `notebook_version`) |
| `DELETE` | `/notebooks/{notebook_id}` | Bearer JWT | Cascade-delete a notebook, its chunks, messages, artifacts, and S3 objects |
| `POST` | `/notebooks/{notebook_id}/sources/upload-url` | Bearer JWT (`upload`) | Allocate a source record and return a presigned MinIO/S3 PUT upload URL |
| `GET` | `/notebooks/{notebook_id}/sources` | Bearer JWT | List sources and ingestion statuses in a notebook |
| `GET` | `/notebooks/{notebook_id}/usage` | Bearer JWT | Return notebook token consumption, estimated USD cost, message/cache-hit counts, and average TTFT |

### Sources (`/sources`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/sources/{source_id}/confirm` | Bearer JWT (`confirm`) | Confirm uploaded file or URL/YouTube source and enqueue Celery ingestion |
| `GET` | `/sources/{source_id}` | Bearer JWT | Retrieve source metadata, processing status, and `map_summary` |
| `DELETE` | `/sources/{source_id}` | Bearer JWT | Delete source records, chunks, and backing S3 objects (increments `notebook_version`) |
| `GET` | `/sources/{source_id}/view-url` | Bearer JWT | Issue a short-lived presigned GET URL for viewing the raw PDF/audio/file |
| `GET` | `/sources/{source_id}/content` | Bearer JWT | Return extracted clean full-document text and locator offsets for `TextViewer` |
| `GET` | `/sources/{source_id}/events` | Bearer JWT | Stream real-time ingestion progress updates via SSE |

### Grounded Chat (`/notebooks/{notebook_id}`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/notebooks/{notebook_id}/chat` | Bearer JWT (`chat`) | Execute hybrid RAG query (or Chat-to-Audio command) and stream tokens + verified citations via SSE |
| `GET` | `/notebooks/{notebook_id}/messages` | Bearer JWT | Fetch persisted conversation history and attached citation payloads |

### Studio & Podcast Artifacts (`/notebooks` & `/artifacts`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/notebooks/{notebook_id}/artifacts` | Bearer JWT (`artifact`) | Enqueue generation of a Studio artifact (`summary`, `faq`, `study_guide`, `timeline`, or `audio`) |
| `GET` | `/notebooks/{notebook_id}/artifacts` | Bearer JWT | List generated artifacts inside a notebook |
| `GET` | `/artifacts/tts-models` | Bearer JWT | List available TTS providers, models, and host voices |
| `GET` | `/artifacts/{artifact_id}` | Bearer JWT | Poll artifact generation status, structured JSON content, synced dialogue script, and presigned `audio_url` |
| `DELETE` | `/artifacts/{artifact_id}` | Bearer JWT | Delete an artifact and any synthesized MP3 object in MinIO/S3 |

### Health & Monitoring

| Method | Path | Service | Description |
|---|---|---|---|
| `GET` | `/health` | FastAPI (`:8000`) | Lightweight liveness probe |
| `GET` | `/health/ready` | FastAPI (`:8000`) | Readiness check verifying database and broker connectivity |
| `GET` | `/metrics` | FastAPI (`:8000`) | Prometheus metrics endpoint (protected by optional `METRICS_AUTH_TOKEN` Bearer auth) |
| `GET` | `/api/health` | Next.js (`:3000`) | Frontend container health endpoint |
