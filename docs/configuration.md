# Configuration Reference

Copy the example environment file before starting the stack:

```bash
cp .env.example .env
```

All variables below are verified directly against `.env.example` and the repository Compose manifests (`docker-compose.yml`, `docker-compose.gpu.yml`, `docker-compose.prod.yml`).

## Core Database, Storage, and Authentication

| Variable | Example / Default | Purpose |
|---|---|---|
| `POSTGRES_PASSWORD` | `secretpassword` | Password for ParadeDB PostgreSQL (`db` service) |
| `MINIO_ROOT_USER` | `minioadmin` | MinIO S3-compatible root access key |
| `MINIO_ROOT_PASSWORD` | `minioadmin123` | MinIO S3-compatible root secret key |
| `JWT_SECRET_KEY` | `change-me-to-a-256-bit-random-hex-string` | HS256 signing secret for access tokens |

## LLM Providers

At least one configured LLM provider is recommended for grounded synthesis, Studio reduction, and podcast scripting. Offline fallbacks exist for summaries and local CI evaluation.

| Variable | Example / Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `nvidia` | Active LLM backend (`nvidia`, `openai`, `cohere`, `ollama`) |
| `LLM_MODEL` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | Model identifier routed through `LLMGateway` |
| `LLM_TIMEOUT_SECONDS` | `60` | Upstream LLM request timeout (seconds) |
| `LLM_MAX_RETRIES` | `3` | Retry budget on transient upstream provider failures |
| `NVIDIA_API_KEY` | *(empty)* | API key for NVIDIA NIM endpoints |
| `NVIDIA_BASE_URL` | `https://integrate.api.nvidia.com/v1` | OpenAI-compatible NVIDIA NIM base URL |
| `NVIDIA_MAX_TOKENS` | `16384` | Output token budget headroom for NVIDIA requests |
| `NVIDIA_TEMPERATURE` | `1.0` | Sampling temperature for NVIDIA requests |
| `NVIDIA_TOP_P` | `0.95` | Nucleus sampling parameter for NVIDIA requests |
| `NVIDIA_SEED` | `42` | Deterministic seed passed to NVIDIA requests |
| `NVIDIA_ENABLE_THINKING` | `true` | Reasoning toggle used for non-streaming/Studio calls |
| `NVIDIA_CHAT_ENABLE_THINKING` | `false` | Disables slow chain-of-thought preamble on interactive chat for `< 2.0 s` TTFT |
| `OPENAI_API_KEY` | *(empty)* | API key when `LLM_PROVIDER=openai` (or OpenAI TTS) |
| `COHERE_API_KEY` | *(empty)* | API key when `LLM_PROVIDER=cohere` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Base URL for local Ollama server |

## Embeddings, Reranking, and Runtime Concurrency

| Variable | Example / Default | Purpose |
|---|---|---|
| `EMBEDDING_MODEL_ID` | `BAAI/bge-m3` | Dense embedding model producing `1024`-d vectors |
| `RERANKER_MODEL_ID` | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | CPU multilingual EN/HI cross-encoder (`BAAI/bge-reranker-v2-m3` recommended on GPU) |
| `RERANKER_DEVICE` | `cpu` | PyTorch execution device (`cpu` or `cuda`) |
| `RERANKER_BATCH_SIZE` | `8` | Cross-encoder inference batch size |
| `RERANKER_MAX_LENGTH` | `256` | Token truncation length per query-chunk pair |
| `RERANKER_MIN_SCORE` | `0.25` | Minimum relevance threshold before evidence gate refusal |
| `RERANKER_FALLBACK_MIN_COVERAGE` | `0.5` | Fallback lexical coverage threshold in evidence verification |
| `RERANKER_TOP_K` | `8` | Maximum chunks passed to parent-context prompt builder |
| `RERANKER_CANDIDATE_LIMIT` | `6` | Maximum reranked candidate chunks scored under tight CPU budget |
| `RERANKER_LOCAL_FILES_ONLY` | `false` | Restrict Hugging Face model loading to cached local files |
| `RAG_WARMUP_ON_STARTUP` | `true` | Pre-loads `BAAI/bge-m3` and cross-encoder during API lifespan startup |
| `API_WORKERS` | `1` | Uvicorn worker count (keep `1` on RAM-constrained CPU hosts running in-process models) |

## GPU Acceleration and Media Ingestion

| Variable | Default / Override | Purpose |
|---|---|---|
| `CUDA_VISIBLE_DEVICES` | `0` | Selects NVIDIA GPU device index(es) when running `docker-compose.gpu.yml` |
| `YOUTUBE_PROXY` | *(commented)* | Optional HTTP/HTTPS proxy URL if datacenter IP is rate-limited by YouTube |
| `OCR_VLM_ENABLED` | `true` | Enables multimodal `LLMGateway` transcription for low-text/scanned PDF pages |
| `OCR_VLM_MODEL` | *(empty → `LLM_MODEL`)* | Optional vision model override for VLM OCR |
| `OCR_VLM_TIMEOUT_SECONDS` | `90` | Request timeout for per-page VLM transcription |
| `OCR_VLM_MAX_TOKENS` | `2048` | Output token budget per transcribed page |
| `OCR_VLM_MAX_CONCURRENCY` | `3` | Maximum concurrent VLM OCR page requests per batch |
| `PADDLE_OCR_LANG` | `en` | Language pack passed to PaddleOCR fallback |
| `PADDLE_ENABLE_MKLDNN` | `false` | Enables oneDNN/MKL-DNN in PaddleOCR CPU inference |
| `PADDLE_IR_OPTIM` | `false` | Enables Paddle inference IR optimization passes |
| `TESSERACT_LANG` | `eng` | Language pack passed to Tesseract fallback (`eng+hin` supported via apt package) |
| `TESSERACT_MIN_CONFIDENCE` | `40` | Minimum word confidence threshold (`0`–`100`) retained by Tesseract fallback |

When launching `docker-compose.gpu.yml`, the ML worker overlay additionally sets:
- `TTS_GPU_ENABLED=true` and `TTS_DEVICE=cuda` (with Kokoro ONNX model `kokoro-v1.0.onnx`)
- `PADDLE_USE_GPU=0` (CPU PaddleOCR fallback avoids CUDA 11/cuDNN 8 vs CUDA 12/cuDNN 9 conflict with GPU Kokoro TTS)
- Celery GPU queues: `ingest_ocr_gpu,studio_tts_gpu`

## Rate Limiting (`RedisTokenBucketBackend`)

| Variable | Default | Scope | Purpose |
|---|---|---|---|
| `RATE_LIMIT_ENABLED` | `true` | Global | Enables Redis Lua token-bucket middleware |
| `RATE_LIMIT_FAIL_OPEN` | `true` | Global | Allows traffic if Redis is temporarily unreachable |
| `RATE_LIMIT_TRUST_PROXY_HEADERS` | `false` | Global | Only trust `X-Forwarded-For` / `X-Real-IP` behind a verified proxy |
| `RATE_LIMIT_AUTH_REGISTER_CAPACITY` / `_WINDOW_SECONDS` | `10` / `60` | IP | Quota for `POST /auth/register` |
| `RATE_LIMIT_AUTH_LOGIN_CAPACITY` / `_WINDOW_SECONDS` | `10` / `60` | IP | Quota before Argon2id check on `POST /auth/login` |
| `RATE_LIMIT_UPLOAD_CAPACITY` / `_WINDOW_SECONDS` | `20` / `60` | User | Quota for presigned upload initialization |
| `RATE_LIMIT_CONFIRM_CAPACITY` / `_WINDOW_SECONDS` | `15` / `60` | User | Quota for triggering ingestion workflows |
| `RATE_LIMIT_CHAT_CAPACITY` / `_WINDOW_SECONDS` | `20` / `60` | User | Quota for grounded RAG SSE streaming chat |
| `RATE_LIMIT_ARTIFACT_CAPACITY` / `_WINDOW_SECONDS` | `10` / `60` | User | Quota for Studio & Podcast artifact generation |

## Observability (Metrics & OpenTelemetry)

| Variable | Example / Default | Purpose |
|---|---|---|
| `PROMETHEUS_ENABLED` | `true` | Enables `/metrics` Prometheus instrumentation and custom RAG/Celery/rate-limit collectors |
| `METRICS_AUTH_TOKEN` | *(empty)* | Optional Bearer token required for scraping `GET /metrics` |
| `OTEL_ENABLED` | `true` | Enables OpenTelemetry tracing hooks in API and Celery workers |
| `OTEL_EXPORTER_TYPE` | `none` | Trace exporter mode (Compose observability profile switches to OTLP -> Jaeger) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://jaeger:4318/v1/traces` | OTLP HTTP trace collector endpoint |
| `OTEL_TRACES_SAMPLER_RATIO` | `1.0` | Trace sampling ratio (`0.0`–`1.0`) |

## Production Image Compose Variables

When deploying `docker-compose.prod.yml`, two optional variables select pre-built GHCR images:
- `GHCR_OWNER` (defaults to `gaurav-yduvanshi`)
- `IMAGE_TAG` (defaults to `latest`)
