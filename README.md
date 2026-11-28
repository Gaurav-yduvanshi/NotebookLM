# NotebookLM Enterprise Clone

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-black?logo=next.js&logoColor=white)](https://nextjs.org/)
[![Streamdown](https://img.shields.io/badge/Streamdown-2.8-blue)](https://streamdown.ai/)
[![Shiki](https://img.shields.io/badge/Shiki-Syntax_Highlighter-brightgreen)](https://shiki.style/)
[![KaTeX](https://img.shields.io/badge/KaTeX-Math-teal)](https://katex.org/)
[![ParadeDB](https://img.shields.io/badge/ParadeDB-PostgreSQL_16-336791?logo=postgresql&logoColor=white)](https://www.paradedb.com/)
[![pgvector](https://img.shields.io/badge/pgvector-0.8-blue)](https://github.com/pgvector/pgvector)
[![Celery 5](https://img.shields.io/badge/Celery-5.4-37814A?logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Redis 7](https://img.shields.io/badge/Redis-7.2-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Tests](https://img.shields.io/badge/Tests-388%20Total-brightgreen)](./README.md)

A production-grade, open-source enterprise clone of **Google NotebookLM**. Features multi-format document and media ingestion (PDF, DOCX, PPTX, Web, YouTube transcripts, Audio recordings), socket-level SSRF protection with DNS pinning, atomic Redis token-bucket rate limiters, strict cross-tenant isolation, hardened XML/template prompt-injection quarantine with automated red-teaming (`eval/red_team.py`), two-stage Celery chord orchestration, precomputed ~400-token `map_summary` generation for Studio Map-Reduce artifact synthesis, hybrid retrieval (ParadeDB BM25 + pgvector HNSW fused via Reciprocal Rank Fusion), cross-encoder reranking, version-aware Redis query caching, sentence-level streaming citation verification, a reactive multi-format viewer with character-span highlighting and media playback seeking, a two-host **Podcast Studio** (Kokoro-82M CPU/CUDA GPU + cloud TTS engines, FFmpeg `-16 LUFS` mixing, Chat-to-Audio commands, and a 60fps synchronized transcript player), and an automated **120-pair multilingual & unanswerable RAG evaluation harness** (`eval/run_eval.py`, $\ge 85\%$ faithfulness CI gate).

---

## System Architecture

```
                                  ┌───────────────────────────────┐
                                  │   Next.js 15 App Router UI    │
                                  │  (Sources, Chat, Studio/Doc)  │
                                  └───────────────┬───────────────┘
                                                  │ HTTP / SSE
                                                  ▼
│                                   ┌───────────────────────────────┐
│                                   │      FastAPI API Gateway      │
│                                   │  - Argon2id & JWT Auth        │
│                                   │  - Redis Token-Bucket Limits  │
│                                   │  - Socket-Level SSRF Guard    │
│                                   │  - XML/Template Quarantine    │
│                                   │  - Hybrid RAG & Redis QCache  │
│                                   │  - Chat-to-Audio Command Rule │
│                                   │  - Sentence Citation Verifier │
│                                   │  - Presigned S3 Audio & Docs  │
│                                   └───────┬───────────────┬───────┘
│                                           │               │
│                      studio_tts /         │               │ Redis Query Cache &
│                      ingest_io            │               │ Stream SSE Events
│                                           ▼               ▼
│                 ┌──────────────────────────────────────────────────┐
│                 │                Celery Worker Fleet               │
│                 │                                                  │
│                 │   [ingest_io / studio_tts] [worker-ml GPU]       │
│                 │   - PyMuPDF / DOCX / PPTX  - PaddleOCR GPU/CPU   │
│                 │   - Trafilatura / YouTube  - faster-whisper INT8 │
│                 │   - Two-Stage Chords       - Kokoro CUDA (ORT12) │
│                 │   - Studio Map-Reduce                            │
│                 │   - Kokoro INT8 / Edge TTS                       │
│                 │   - FFmpeg -16 LUFS Mixer                        │
│                 └───────────────┬──────────────────┬───────────────┘
                                 │                  │
                 Relational Data │                  │ Dense Embeddings
                 & Full-Text FTS │                  │ & Cosine Scan
                                 ▼                  ▼
                 ┌──────────────────────────────────────────────────┐
                 │              ParadeDB PostgreSQL 16              │
                 │  - ParadeDB pg_search (BM25 + ICU Tokenizer)     │
                 │  - pgvector 0.8 (Iterative HNSW Indexing)        │
                 │  - Precomputed map_summary JSONB on sources      │
                 │  - Strict Tenant Boundary Enforcement            │
                 └──────────────────────────────────────────────────┘
```

---

## Technology Stack

| Layer | Technology | Purpose |
|---|---|---|
| **Frontend** | Next.js 15, Tailwind CSS, Lucide Icons | 3-panel workspace shell, multi-format viewer, studio panel, citation highlights |
| **Streaming Renderer** | Streamdown 2.8, Shiki, KaTeX | Zero layout shift streaming chat, code highlighting, LaTeX math, non-mutating AST citation badges |
| **API Gateway** | FastAPI, Uvicorn, Pydantic v2 | High-throughput async REST API, SSE streaming, authentication, SSRF guardrail |
| **Relational & Search Engine** | ParadeDB PostgreSQL 16 | ACID transactions, native BM25 full-text search with boolean filter pushdown |
| **Vector Engine** | `pgvector` 0.8 | 1024-dimensional dense vector embeddings with relaxed-order HNSW scan |
| **Task Queue & Events** | Celery 5.4 + Redis 7 Streams | Resumable two-stage fan-out chords, live SSE ingestion progress bridge |
| **Object Storage** | MinIO / AWS S3 | Direct-to-storage presigned uploads, partitioned object layout |
| **Security & Auth** | Argon2id, JWT, Socket SSRF Transport, Redis Lua Token Bucket, `prompt_security.py` | Cryptographic password hashing, tenant isolation, DNS-pinned SSRF defense, distributed rate limits, XML/template prompt quarantine |
| **Document Parsers** | PyMuPDF, pdfplumber, python-docx, python-pptx, trafilatura | Document normalization into visual bboxes, slide indices, and character spans |
| **Media & Audio Transcription** | `youtube-transcript-api`, `faster-whisper` (CTranslate2 INT8), OpenAI Whisper API | Automatic caption extraction, speech-to-text, and second-level timestamp locators |
| **Map-Reduce Summarizer** | `SourceSummarizer`, `LLMGateway` (NVIDIA/OpenAI/Ollama) | Precomputed 400-token structured summaries on source finalization for sub-second Studio synthesis |
| **Embedding & Reranker** | BAAI/bge-m3, BAAI/bge-reranker-v2-m3 | Multilingual dense representation and cross-encoder relevance scoring |
| **Multi-Format Viewer** | react-pdf, Dynamic Multi-Format Router | Normalized visual bboxes, character-span highlights, and auto-seek media playback |
| **Audio Overview** | Kokoro-82M (`kokoro-onnx`), `edge-tts`, OpenAI, NVIDIA Magpie, FFmpeg 7.1.5 | Concurrent `Semaphore(5)` TTS (CPU INT8 & CUDA 12 GPU), `50ms` crossfade, `-16 LUFS` normalization, WPM EMA calibration |
| **Synchronized Podcast Player** | Next.js `useAudioSync`, `PodcastPlayer.tsx` | 60fps `requestAnimationFrame` $O(\log N)$ binary-search turn highlighting, click-to-seek transcript, `1x–2x` speeds |
| **RAG Query Cache** | Redis 7 (`RedisQueryCache`) | Version-scoped answer & verified-citation cache (`rag:qcache:{nb}:{ver}:{hash}`) with $O(1)$ source-mutation invalidation |
| **Evaluation & Red-Teaming** | `eval/run_eval.py`, `eval/red_team.py`, Pydantic v2 | 120 QA pairs (`EN`, `HI`, `Mixed`, `Unanswerable`) with $\ge 85\%$ faithfulness CI gate + 16-case adversarial prompt-injection red-team harness |

---

## Development Roadmap & Status

| Phase | Milestone | Deliverables | Status |
|---|---|---|:---:|
| **Week 1** | **Day 1** | Monorepo skeleton, Docker Compose (ParadeDB, Redis 7, MinIO), worker setup | ✅ Complete |
| | **Day 2** | SQLAlchemy 2.0 ORM models, Alembic migrations, Argon2id, JWT auth | ✅ Complete |
| | **Day 3** | Notebook CRUD, direct S3 presigned upload/confirm, 3-panel workspace shell | ✅ Complete |
| | **Day 4** | Rotation-safe PyMuPDF parser, Markdown table extractor, structure chunker | ✅ Complete |
| | **Day 5** | Contextualized embedding batcher, two-stage Celery chord, Redis SSE bridge | ✅ Complete |
| **Week 2** | **Day 6** | Provider-agnostic `LLMGateway` (OpenAI, Cohere, Ollama, NVIDIA) with cost tracking | ✅ Complete |
| | **Day 7** | Iterative HNSW vector search, ParadeDB BM25 query, Reciprocal Rank Fusion ($k=60$) | ✅ Complete |
| | **Day 8** | Cross-encoder reranking (`bge-reranker-v2-m3`), parent context preloading, XML builder | ✅ Complete |
| | **Day 9** | Streaming `POST /notebooks/{id}/chat` SSE with pre-allocated message IDs | ✅ Complete |
| | **Day 10** | Async sentence-level citation verifier (cosine + NLI) & PDF highlight layer | ✅ Complete |
| **Week 3** | **Day 11** | Unified parser framework and `python-docx` parser with character-span locators | ✅ Complete |
| | **Day 12** | `python-pptx` parser (slide locators) & hardened `trafilatura` web ingestion with socket SSRF | ✅ Complete |
| | **Day 13** | YouTube transcripts & `faster-whisper` audio transcription with timestamp locators | ✅ Complete |
| | **Day 14** | `ingest_ocr_gpu` worker queue with PaddleOCR/Tesseract low-density fallback | ✅ Complete |
| | **Day 15** | Multi-format frontend viewer supporting character-span text highlighting and media seeking | ✅ Complete |
| | **Streamdown Chat** | Streamdown 2.8 integration, Shiki syntax highlighting, KaTeX math, non-mutating citation AST, 3-state citation badges | ✅ Complete |
| **Week 4** | **Day 16** | Per-source `map_summary` generation in chord finalizer & 400-token PostgreSQL JSONB storage | ✅ Complete |
| | **Day 17** | `POST /notebooks/{id}/artifacts` and structured Pydantic reducers for Executive Summary and FAQ | ✅ Complete |
| | **Day 18** | Study Guide & Timeline reducers with source references & Next.js Studio panel UI | ✅ Complete |
| | **Day 19** | Two-host dialogue generator (`140` WPM), `Semaphore(5)` Kokoro CPU/GPU + cloud TTS, FFmpeg `-16 LUFS` mixer | ✅ Complete |
| | **Day 20** | 60fps synchronized Podcast Player UI, Studio model selector, Chat-to-Audio rule parser, and Redis query cache | ✅ Complete |
| **Week 5** | **Day 21** | 120-pair multilingual & unanswerable RAG evaluation dataset (`EN`/`HI`/Mixed/Unanswerable) across 6 complex multi-format documents | ✅ Complete |
| | **Day 22** | `eval/run_eval.py` & `eval/metrics.py` benchmark harness (Recall@K, MRR, Citation Precision, $\ge 85\%$ Claim Faithfulness CI gate) | ✅ Complete |
| | **Day 23** | Atomic Redis token-bucket rate limiters, cross-tenant isolation suite, shared XML/template prompt quarantine & red-team harness (`eval/red_team.py`) | ✅ Complete |
| | **Day 24** | Prometheus metrics (`/metrics`, 5 SLO alert rules), W3C OpenTelemetry distributed tracing, `GET /notebooks/{id}/usage`, hardened Dockerfiles & GitHub Actions CI/CD | ✅ Complete |
| | **Day 25** | End-to-end smoke tests (`eval/smoke_test.py`), latency SLA verification (`eval/latency_bench.py`: retrieval `< 400 ms`, TTFT `< 2.0 s`), startup warmup, and release/DR/incident runbooks | ✅ Complete |

---

## Precomputed Map Summary Architecture (Day 16)

Generating Studio artifacts across multi-source notebooks without precomputed summaries requires loading tens of thousands of raw chunk tokens for every prompt. NotebookLM solves this with a **Cached Map-Reduce Architecture**:

```
Stage 2 Chord Embedding Complete (All Batches Done)
                         │
                         ▼
             finalize_source_ingestion
  1. DB status -> 'summarizing'
  2. Redis Stream event 'source.progress' (status='summarizing')
                         │
                         ▼
  3. Fetch parent_chunks from PostgreSQL
  4. build_bounded_document_excerpt (Max 8,000 tokens)
     - 40% Lead Budget (Intro, Abstract, Methodology)
     - 35% Middle Budget (Distributed Body Sections)
     - 25% Tail Budget (Conclusions, Recommendations)
                         │
                         ▼
  5. SourceSummarizer (LLMGateway @ temperature=0.2)
     - Enforces strict 400-token JSON schema
     - Automatic Markdown code-fence stripping
     - Resilient extractive fallback on LLM failure/timeout
                         │
                         ▼
  6. PostgreSQL Persistence
     - UPDATE sources SET map_summary = :jsonb, status = 'ready'
     - Increment notebooks.notebook_version
                         │
                         ▼
  7. Redis Scratch Cleanup & 'source.ready' Event
```

### Structured Schema (`MapSummary`)
Stored directly in `sources.map_summary` (`JSONB`):
- `title`: Document or source title
- `thesis`: 1–2 sentence central premise (~30–50 tokens)
- `themes`: 3–6 major thematic topics or section categories
- `entities`: 5–12 key systems, technologies, methods, or organizations
- `key_points`: 4–8 dense bullet points capturing core factual takeaways
- `summary`: Dense executive overview targeting approximately 400 tokens
- `token_count`: Tiktoken `cl100k_base` verified token count of the summary
- `total_chunks`: Total chunks indexed for the source

---

## Studio Artifacts & Cached Map-Reduce Reducers (Days 17–18)

Building upon precomputed `map_summary` representations from ingestion, the **Studio Reduce Pipeline** executes cross-document synthesis on demand without reading raw document chunks:

```
User selects sources & clicks a Studio reducer card (Summary, FAQ, Study Guide, Timeline)
                         │
                         ▼
             POST /notebooks/{id}/artifacts
  1. Validates user ownership of notebook & source IDs
  2. Creates Artifact row (status='queued', kind='summary'|'faq'|'study_guide'|'timeline')
  3. Dispatches Celery task to 'studio_tts' queue
                         │
                         ▼
        worker.tasks.studio_tasks.generate_studio_artifact
  1. Status -> 'running'
  2. Queries map_summary across selected sources (generating missing ones on the fly)
  3. Formats structured XML context (<source id="..." title="...">...)
  4. Invokes Pydantic Reducer (ExecutiveSummaryReducer / FAQReducer / StudyGuideReducer / TimelineReducer)
     - Strict JSON Schema prompting via LLMGateway (preserving NVIDIA_MAX_TOKENS headroom)
     - Automatic code fence stripping
     - High-availability extractive fallback on provider failure or invalid JSON
  5. Status -> 'ready' (or 'failed' on error)
  6. Stores structured content in PostgreSQL artifacts.content (JSONB)
                         │
                         ▼
               GET /artifacts/{id}
  Returns 200 OK with status, kind, source attributions, and structured JSON
```

### Studio Artifact Endpoints
| Method | Route | Description |
|---|---|---|
| `GET` | `/artifacts/tts-models` | List configured TTS engines (`kokoro`, `edge`, `openai`, `nvidia`), runtime mode (`CPU INT8` / `CUDA GPU`), availability, and default voices |
| `POST` | `/notebooks/{id}/artifacts` | Trigger generation (`kind`: `"summary" \| "faq" \| "study_guide" \| "timeline" \| "audio"`, optional `source_ids` & `options`) |
| `GET` | `/notebooks/{id}/artifacts` | List all artifacts generated for the notebook (includes presigned `audio_url` for ready podcasts) |
| `GET` | `/artifacts/{id}` | Poll single artifact status, structured JSON content, and presigned `audio_url` |
| `DELETE` | `/artifacts/{id}` | Delete an artifact and clean up MinIO `notebook-audio` MP3 objects with strict tenant verification |

### Structured Reducer Models
1. **`ExecutiveSummaryArtifact` (`kind="summary"`)**: `executive_overview`, `key_takeaways`, `themes`, `entities`, `source_attributions`, `token_count`.
2. **`FAQArtifact` (`kind="faq"`)**: `overview`, `faqs` (question, answer, category, `source_titles`), `total_questions`, `source_attributions`, `token_count`.
3. **`StudyGuideArtifact` (`kind="study_guide"`)**: `overview`, `glossary`, `core_concepts`, `quiz_questions` (interactive options, answer key, explanations), `essay_prompts`, `source_attributions`, `token_count`.
4. **`TimelineArtifact` (`kind="timeline"`)**: `overview`, `eras`, `events` (date, title, description, significance, era, `source_titles`), `total_events`, `source_attributions`, `token_count`.
5. **`PodcastArtifact` (`kind="audio"`)**: `title`, `overview`, `hosts`, `script` (`DialogueTurn` list with `start_sec`/`end_sec` timestamps & `prosody`), `target_duration_seconds`, `total_duration_seconds`, `word_count`, `measured_wpm`, `loudness_lufs`, `tts_provider`, `tts_model`, `runtime_device`, `applied_rules`.

---

## Two-Host Podcast Studio & Synchronized Player (Days 19–20)

- **Calibrated Two-Host Script Generation (`apps/api/app/studio/podcast.py`):** Default `3–5` min episodes target **450–650 spoken words (`10–16` turns)** anchored at `140 WPM` and continuously adapted per provider via Redis EMA (`tts:calibration:wpm:{tts_provider}`). Strips SSML/citation brackets and enforces custom user rules & focused chunk excerpts.
- **CPU & GPU TTS Synthesis (`apps/api/app/studio/tts.py`):**
  - Default **`kokoro` (`Kokoro-82M`)** automatically downloads official `kokoro-onnx` `model-files-v1.0` assets (`kokoro-v1.0.int8.onnx` / `kokoro-v1.0.onnx` + `voices-v1.0.bin`) into `$HF_HOME/kokoro-onnx`.
  - Runs on `worker-io` (`studio_tts` queue, CPU INT8, `intra_op_threads=2`) in `make up-cpu` mode or `worker-ml` (`studio_tts_gpu`, `--concurrency=1`, `CUDAExecutionProvider` via `onnxruntime-gpu<1.25` for CUDA 12.4, `gpu_mem_limit=1024MB`, `TTS_UNLOAD_AFTER_TASK=true`) in `make up-gpu` mode.
  - Also supports `edge`, `openai`, `nvidia`, and `mock` backends behind `asyncio.Semaphore(5)` with isolated per-turn retries.
- **FFmpeg Normalization & Alignment (`apps/api/app/studio/audio_mixer.py`):** Applies `50ms` triangular `acrossfade`, duration drift guards (`> ±25%` trim + `[0.94, 1.07]` `atempo`), two-pass `-16 LUFS` loudnorm to `192k` MP3, `ffprobe` duration alignment for per-turn timestamps, and MinIO `notebook-audio` upload.
- **Chat-to-Audio Command & Synchronized Player:** Natural-language commands in `POST /notebooks/{id}/chat` (`AudioCommandParser`) extract provider/duration/style/rules, emit `event: artifact_created`, and open in the 60fps `PodcastPlayer.tsx` deck (`useAudioSync.ts` binary search across `start_sec`, click-to-seek transcript, search, `1x–2x` speed).

## Version-Aware Redis Query Cache (Day 20)

- **`RedisQueryCache` (`apps/api/app/rag/query_cache.py`):** Stores grounded assistant answers and verified citations under `rag:qcache:{notebook_id}:{notebook_version}:{query_hash}` (TTL `3600s`), replaying `stream_start`, `token`, `citation_verify`, and `done` (`cache_hit: true`, `cost_usd: 0.0`) cleanly while failing open when Redis is offline.
- **Zero-Staleness $O(1)$ Invalidation:** Increments `notebooks.notebook_version` across source ingestion finalization, notebook edits, and source deletion (`delete_user_source()`).

## Multilingual & Unanswerable RAG Evaluation Suite (Days 21–22)

- **Complex Multi-Format Corpus (`eval/dataset/documents/` & `corpus_manifest.json`):** 6 SHA-256-verified documents exercising bordered PDF tables and a `90°`-rotated PDF page (`coastal_aquifer_telemetry_2025.pdf`), Trafilatura HTML specs (`distributed_rag_spec_v3_2.html`), pure Devanagari Hindi Markdown (`jal_jeevan_mission_hi_2025.md`), code-switched Hinglish + Devanagari Markdown (`kharif_rabi_smart_irrigation_mixed.md`), a PowerPoint deck with critical facts in Speaker Notes (`climate_microgrid_q4_briefing.pptx`), and a timestamped bilingual audio transcript (`monsoon_grid_ops_transcript.json`).
- **120 Grounded QA Pairs (`eval/dataset/qa_pairs.json`):** `95` answerable + `25` unanswerable cases (`en`: `45`/`19`, `hi`: `25`/`3`, `mixed`: `25`/`3`) covering single-hop, multi-hop, cross-document synthesis, table reasoning, cross-lingual retrieval, multi-turn anaphora (`7` cases), selective `source_ids_filter` scoping (`9` cases), temporal media spans, and 4 adversarial unanswerable traps (`near_miss_entity`, `out_of_corpus`, `false_premise`, `temporal_gap`).
- **Schema & Chunk-Grounding Validator (`eval/schema.py`, `eval/dataset_loader.py`, `eval/validate_dataset.py`):** Enforces strict Pydantic v2 invariants, verifies corpus SHA-256 digests, runs the repository's real parsers (`PyMuPDFParser`, `PptxParser`, `TrafilaturaWebParser`) and `StructureAwareChunker` (`42` parents -> `65` children), and confirms every answerable `exact_quote` maps verbatim into chunked retrieval units.
- **Automated Evaluation Harness & CI Gate (`eval/run_eval.py`, `eval/metrics.py`):** Computes **Recall@K**, **MRR**, **Citation Precision**, **Claim Faithfulness**, **Unanswerable Refusal Rate**, and **p50/p95 Latency** across both an offline in-memory Hybrid RAG engine (`--backend local`, optional `--live-llm` / `--llm-judge`) and live Docker stack HTTP+SSE execution (`--backend live-api`). Enforces `claim_faithfulness >= 0.85` (`100.0%` observed on 120 pairs) and `0` unanswerable hallucinations (`100.0%` refusal accuracy).

## Security Hardening, Rate Limiting & Red-Teaming (Day 23)

- **Atomic Redis Token-Bucket Rate Limiter (`apps/api/app/core/rate_limit.py`):** Uses a single-round-trip Lua script (`TOKEN_BUCKET_LUA`) over Redis Hash keys (`rl:tb:{policy}:{subject}`) with proportional continuous refill, `PEXPIRE` self-cleanup, `X-RateLimit-Limit` / `X-RateLimit-Remaining` / `X-RateLimit-Reset` / `Retry-After` headers (across JSON and SSE `StreamingResponse`), `X-Forwarded-For` anti-spoofing (`RATE_LIMIT_TRUST_PROXY_HEADERS=false`), and graceful `RATE_LIMIT_FAIL_OPEN=true` behavior:
  - **IP-Scoped Auth Quotas** *(executed before Argon2id & DB queries)*: `POST /auth/register` (`10 / 60s`), `POST /auth/login` (`10 / 60s`).
  - **Tenant-Scoped Quotas (`user:{id}`)**: `POST /notebooks/{id}/sources/upload-url` (`20 / 60s`), `POST /sources/{id}/confirm` (`15 / 60s`), `POST /notebooks/{id}/chat` (`20 / 60s`, enforced prior to DB message persistence & SSE stream creation), and `POST /notebooks/{id}/artifacts` (`10 / 60s`).
- **Cross-Tenant Isolation & Traversal Hardening (`test_cross_tenant_security.py`):** Enforces ownership joins (`Notebook.user_id == current_user.id`) across every notebook/source/SSE/chat/artifact route, validates deduplicated `source_ids` and `conversation_id` scoping against BOLA parameter tampering, adds `notebook_id` defense-in-depth inside `preload_parent_context()`, hardens `sanitize_filename()` against POSIX/Windows path traversal and dot-only names, and verifies JWT `alg=none` / forgery / expiry rejection and `RedisQueryCache` tenant separation.
- **Prompt-Injection Quarantine & Red-Team Harness (`apps/api/app/core/prompt_security.py`, `eval/red_team.py`):** Strips invisible zero-width and Unicode bidi-override characters (`\u202e`, `\u200b`, `\ufeff`), escapes XML boundary tags case-insensitively and whitespace-tolerantly, neutralizes chat-template delimiters (`<|im_start|>`, `[INST]`, `<<SYS>>`) across `PromptBuilder`, `SourceSummarizer`, all 4 Studio `Reducers`, `PodcastDialogueReducer`, `QueryRewriter`, and `AudioCommandParser`, logs structured injection risk telemetry, and validates `100.0%` (`16/16`) defense compliance via `eval/red_team.py` (`local`, `live-llm`, and `live-api`).

---

## Production Observability, Usage Ledger & CI/CD (Day 24)

- **Prometheus Metrics (`apps/api/app/core/metrics.py`, `GET /metrics`):**
  - Pure ASGI `MetricsAndRequestIdMiddleware` captures `notebook_http_requests_total`, `notebook_http_request_duration_seconds`, and `notebook_http_requests_in_progress` across standard JSON endpoints and streaming SSE responses while normalizing parameterized FastAPI route templates via `resolve_route_template()` (preventing `/notebooks/{id}/*` UUID cardinality explosion).
  - Emits domain metrics across RAG stage latencies (`notebook_rag_stage_duration_seconds`), query/cache/citation outcomes, LLM calls/tokens/cost (`notebook_llm_tokens_total`, `notebook_llm_cost_usd_total`), rate-limit decisions, prompt-injection detections, TTS turn/script synthesis, Studio artifacts, persistent embedding cache lookups, and Celery tasks (`notebook_celery_tasks_total`, `notebook_celery_task_duration_seconds`), with `PROMETHEUS_MULTIPROC_DIR` aggregation and optional Bearer `METRICS_AUTH_TOKEN` guard.
  - Preconfigured `infra/prometheus/prometheus.yml` scrapes `api:8000`, `worker-io:9101`, and `worker-ml:9102`; `infra/prometheus/alerts.yml` evaluates 5 SLO alert rules (`HighApi5xxErrorRate`, `RagRetrievalLatencyBreach`, `RagTtftSlaBreach`, `CeleryTaskFailureBurst`, `RateLimitBackendErrors`).
- **OpenTelemetry W3C Distributed Tracing (`apps/api/app/core/tracing.py`, `worker/telemetry.py`):**
  - Propagates W3C `traceparent`/`tracestate` headers across FastAPI HTTP/SSE requests (`X-Trace-Id` response header), `LLMGateway` (`llm.stream`, `llm.complete`), `ConcurrentTTSSynthesizer` (`tts.synthesize_script`, `tts.synthesize_turn`), `StorageService` (`s3.put_object`, `s3.delete_object`), SQLAlchemy (`db.{op}`), and Celery tasks (`before_task_publish` -> `task_prerun` `celery.task/{task_name}` consumer spans) while preserving structured non-string Celery protocol headers (`timelimit`, `retries`, `stamps`).
  - Structlog automatically injects `request_id`, `trace_id`, and `span_id` into structured JSON/console logs via `add_trace_context`.
- **Per-Notebook Usage Accounting (`GET /notebooks/{id}/usage`):**
  - Tenant-isolated service (`apps/api/app/services/usage_service.py`, `UsageOut`) aggregating `prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_usd`, `assistant_messages`, `cache_hits`, and `avg_ttft_ms` across all conversations owned by the authenticated user.
- **Hardened Multi-Stage Containers & GitHub Actions Pipelines (`.github/workflows/ci.yml`, `.github/workflows/containers.yml`):**
  - All 5 Dockerfiles include OCI image labels (`GIT_SHA`, `BUILD_DATE`, `APP_VERSION`), container `HEALTHCHECK`s, non-root runtime users on API/Web, OTLP HTTP tracing exporters, and `PROMETHEUS_MULTIPROC_DIR` initialization.
  - Local `observability` compose profile (`make up-observability`) starts Jaeger UI (`:16686`, OTLP HTTP `:4318`) and Prometheus (`:9090`), alongside a standalone `docker-compose.prod.yml` manifest.
  - `.github/workflows/ci.yml` executes Ruff lint checks, strict Mypy type checks, Next.js test & production build, full API/Worker/Eval suites, Day 22 RAG eval & Day 23 red-team gates, and live ParadeDB migration + Redis integration checks; `.github/workflows/containers.yml` builds all container images, runs live smoke probes + Trivy CVE scans, and pushes GHCR images with SBOM and provenance attestations.

---

## Release Readiness, Latency SLAs & Operations Runbooks (Day 25)

- **Startup Warmup & Low-Latency RAG Pipeline (`apps/api/app/main.py`, `embeddings.py`, `reranker.py`, `chat_service.py`):**
  - `RAG_WARMUP_ON_STARTUP=true` pre-loads `BAAI/bge-m3`, the cross-encoder reranker, and `tiktoken` `cl100k_base` BPE tables off the event loop with dummy forward passes during API startup (eliminating first-query cold-start spikes).
  - `QueryEmbeddingProvider.aget_query_embedding_optional()` offloads CPU dense query encoding via `asyncio.to_thread()` with `torch.inference_mode()` and adaptive CPU thread sizing (`min(8, cpu_count // 2)`).
  - CPU Compose defaults configure `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` (`RERANKER_BATCH_SIZE=8`, `RERANKER_MAX_LENGTH=256`, `RERANKER_CANDIDATE_LIMIT=6`) and `NVIDIA_CHAT_ENABLE_THINKING=false` for immediate visible SSE token streaming (while preserving `BAAI/bge-reranker-v2-m3` for GPU/Cohere and `NVIDIA_ENABLE_THINKING=true` for offline synthesis).
- **Verified Live Latency SLAs (`eval/latency_bench.py --backend live-api`, 8 multilingual queries + warmup):**

| Stage / Metric | Observed Mean | Observed p50 | Observed p95 | Target SLA |
|---|---:|---:|---:|---|
| **Hybrid Retrieval** (`bge-m3` + ParadeDB HNSW/BM25 + RRF) | `211.2 ms` | `207.5 ms` | **`238.3 ms`** | `< 400 ms` ✅ |
| **Cross-Encoder Rerank** (`mmarco-mMiniLMv2-L12-H384-v1` CPU) | `244.5 ms` | `256.0 ms` | `271.4 ms` | — |
| **Server Streaming TTFT** | `1,248.9 ms` | `1,128.0 ms` | **`1,799.3 ms`** | `< 2,000 ms` ✅ |
| **Client-Observed SSE TTFT** | `1,283.2 ms` | `1,162.2 ms` | **`1,833.4 ms`** | `< 2,000 ms` ✅ |
| **Redis Query Cache Hit TTFT** | — | — | **`35.5 ms`** | Sub-100ms ✅ |

- **8-Stage End-to-End Smoke Suite (`eval/smoke_test.py`):** Exercises health/readiness/web/Prometheus probes, auth + rate-limit headers, cross-tenant isolation, MinIO presigned PUT/GET + Celery two-stage ingestion, grounded SSE chat + verified citation + latency SLA bounds, Redis query cache hit + unanswerable refusal, `/notebooks/{id}/usage` + Studio artifact synthesis, and cascade teardown across both `--mode local` (offline ASGI) and `--mode live` (Docker Compose).
- **Production Operations & Disaster Recovery Runbooks:**
  - [`docs/runbooks/release-checklist.md`](./docs/runbooks/release-checklist.md) — Pre-release gates (`make release-check`, `make verify-containers`, `make smoke-live`, `make latency-bench`), semantic `vX.Y.Z` GHCR + SBOM + Trivy workflow, `docker-compose.prod.yml` rollout, Alembic migrations, and rollback steps.
  - [`docs/runbooks/disaster-recovery.md`](./docs/runbooks/disaster-recovery.md) — ParadeDB `pg_dump -Fc` backup (`scripts/backup_db.sh`) & `pg_restore` + HNSW/BM25 `REINDEX`, Redis recovery, and orphaned MinIO/S3 reconciliation (`scripts/reconcile_s3_orphans.py` with 6h grace window and safe `--dry-run` default).
  - [`docs/runbooks/incident-response.md`](./docs/runbooks/incident-response.md) — Triage & remediation playbooks mapped 1-to-1 to all 5 Prometheus SLO rules in `infra/prometheus/alerts.yml` plus Jaeger (`:16686`) / `X-Trace-Id` correlation.

---

## Multi-Format Ingestion & Viewer Matrix

Every document and media parser outputs ordered sequences of normalized `Block` objects with lossless locator annotations:

```python
@dataclass
class Block:
    text: str                                    # Clean text or GFM Markdown table
    kind: BlockKind                              # "paragraph" | "heading" | "table" | "list" | "transcript"
    heading_path: list[str]                      # Hierarchical outline path: ["Chapter 1", "Section 1.1"]
    page: int | None = None                      # 1-indexed visual page or slide number
    bbox: tuple[float, float, float, float]      # Normalized [0, 1] visual coordinates (x0, y0, x1, y1)
    char_span: tuple[int, int] | None = None     # Monotonic (start, end) offsets in canonical text
    time_span: tuple[float, float] | None = None # Media transcript timestamp range (start_sec, end_sec)
```

| Source Type | Inputs | Primary Locators | Parser Implementation | Frontend Viewer Experience |
|---|---|---|---|---|
| **PDF** | `.pdf` | `page`, `bbox` (normalized $[0,1]$) | `PyMuPDFParser` + `pdfplumber` | `DynamicPdfCanvas`: Normalized bounding boxes, page jump, zoom, rotation |
| **DOCX** | `.docx`, `.doc` | `char_start`, `char_end` | `DocxParser` | `TextViewer`: Character-span highlight, auto-scroll, word count, font sizing |
| **Web / URL** | `http://`, `https://` | `char_start`, `char_end` | `TrafilaturaWebParser` + SSRF | `TextViewer`: Formatted web content, cited passage pulsing, reading time |
| **Text** | `.txt`, `.md`, `.csv` | `char_start`, `char_end` | `TextParser` | `TextViewer`: Markdown preservation, citation badges, copy to clipboard |
| **PPTX** | `.pptx`, `.ppt` | `page` (slide #), `char_span` | `PptxParser` | `TextViewer`: Slide-by-slide structure, notes preview, character-span highlights |
| **YouTube** | URLs (`watch`, `youtu.be`) | `timestamp_start`, `timestamp_end` | `YouTubeTranscriptParser` | `MediaViewer`: Responsive YouTube player with second-level timestamp seeking |
| **Audio** | `.mp3`, `.wav`, `.m4a` | `timestamp_start`, `timestamp_end` | `AudioParser` (faster-whisper) | `MediaViewer`: Interactive HTML5 audio player, timeline scrubber, 1x-2x speeds |

---

## Streamdown AI Chat Streaming Architecture

The assistant chat workspace uses **[Streamdown](https://streamdown.ai/)** as its streaming Markdown renderer, eliminating layout shifts and unterminated syntax breakages while streaming tokens:

1. **String-Level Incomplete Repair (`remend`)**: Operates on raw text chunks before AST parsing, auto-closing unclosed bold markers (`**`), code fences (```` ``` ````), tables, and lists.
2. **Non-Mutating AST Citation Plugin (`remarkCitations.ts`)**: Traverses the Markdown AST recursively to detect sentence-level citations (`[N]`) exclusively in standard prose nodes (paragraphs, lists, blockquotes, bold/italics), leaving code blocks, inline code, math, and links untouched.
3. **Three-State Citation Lifecycle (`CitationBadge.tsx`)**:
   - `pending`: Rendered in text before verification metadata arrives; displays neutral pulsing badge, disabled from click navigation to prevent invalid viewer state.
   - `verified`: Grounded evidence verified; renders blue badge with evidence quote and page number in hover tooltip, deep-linking on click.
   - `unverified`: Low empirical support; renders amber badge with warning reason on hover.
4. **Shiki Code Highlighting (`@streamdown/code`)**: Syntax-highlighted code blocks with line numbers, header tags, and copy/download controls.
5. **KaTeX Math Engine (`@streamdown/math`)**: Configured with `createMathPlugin({ singleDollarTextMath: true })` for inline `$E = mc^2$` and display math `$$\int_0^\infty e^{-x} dx$$`.
6. **Zero Animation Overhead Post-Stream**: Uses `data-sd-animate` during active token streaming, removing all animation wrappers once streaming finishes.

---

## Quick Start

### 1. Prerequisites
- Docker & Docker Compose v2+
- Python 3.12+
- Node.js 20+ & npm / pnpm

### 2. Environment Configuration
```bash
cd notebook-clone
cp .env.example .env
```

### 3. Launch Services (Single Command for CPU or GPU)

All commands are run from the project root directory (`notebook-clone/`).

#### Option A: Run on CPU (Default)
Builds and starts the stack using the lightweight CPU-based ML worker:
```bash
docker compose up --build -d
# Or: make up-cpu
```

#### Option B: Run on NVIDIA GPU
Starts the stack with NVIDIA CUDA acceleration enabled for `worker-ml` (PaddleOCR, faster-whisper):
```bash
docker compose -f docker-compose.gpu.yml up --build -d
# Or: make up-gpu
```

> **Worker Container Notes**: Both `worker-io` and `worker-ml` mount/copy `app/core`, `app/models`, `app/db`, `app/llm`, and `app/studio` from `apps/api/app/` because Celery loads all task modules at startup. `worker-io` also receives `LLM_MODEL`, `NVIDIA_MAX_TOKENS`, and provider settings from `.env`, and Studio reducers/map summarizer preserve `NVIDIA_MAX_TOKENS` headroom so reasoning models do not truncate structured JSON.

Verify ParadeDB extensions and health:
```bash
# Verify pgvector and pg_search extensions
docker compose exec db psql -U postgres -d notebooklm -c \
  "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_search');"

# Health checks
curl -f http://localhost:8000/health
curl -f http://localhost:8000/health/ready
```

---

## Running the Automated Test Suite

The repository defines **388 automated tests** across the API Gateway (`222`), Celery Worker Suite (`119`), Evaluation, Security & Release Suite (`33`), and Web Frontend (`14`).

### 1. Run Day 25 End-to-End Smoke, Latency SLA & Release Verification
```bash
cd notebook-clone

# 1. Offline smoke & latency-bench tests + runbook/DR script unit tests
make smoke-test
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest eval/tests/test_runbooks_and_scripts.py -v

# 2. Full offline pre-release gate (pytest + dataset grounding + 120-pair RAG eval + 16-case red-team)
make release-check

# 3. Live Docker Compose verification (requires stack up via `make up-observability`)
make smoke-live
make latency-bench

# 4. Disaster Recovery & S3 orphan reconciliation verification
./scripts/backup_db.sh --verify
DATABASE_URL="postgresql+asyncpg://postgres:secretpassword@localhost:5432/notebooklm" \
  S3_ENDPOINT_URL="http://localhost:9000" \
  S3_ACCESS_KEY_ID="minioadmin" \
  S3_SECRET_ACCESS_KEY="minioadmin123" \
  .venv/bin/python scripts/reconcile_s3_orphans.py --dry-run
```

### 2. Run Day 24 Observability, Usage & CI Pipeline Validation
```bash
cd notebook-clone
# Run Day 24 observability & CI suite (16 tests: Prometheus /metrics, OTel tracing, Celery propagation, GET /usage, CI YAML checks)
make observability-test

# Lint, strict Mypy & Next.js frontend checks
.venv/bin/ruff check --select E9,F821,F822,F823 apps/api worker eval
../.venv/bin/mypy --config-file apps/api/pyproject.toml \
  apps/api/app/core/metrics.py apps/api/app/core/tracing.py \
  apps/api/app/core/logging.py apps/api/app/services/usage_service.py worker/telemetry.py
cd apps/web && npm test && npm run build

# Validate compose configs and build all 4 production CPU/Web images
cd .. && make verify-containers

# Optional: start local Jaeger UI (http://localhost:16686) & Prometheus (http://localhost:9090)
make up-observability
```

### 3. Run Day 23 Security, Rate-Limiter, Cross-Tenant & Red-Team Suites
```bash
cd notebook-clone
# Run Day 23 security suite (47 tests: rate limiter, cross-tenant, prompt-injection red-team, auth/JWT)
make security-test

# Run Day 23 Prompt-Injection Red-Team CLI gate (16 attack vectors across 7 categories)
make redteam
# Optional JSON report or live checks:
# FAST_EMBEDDING_FALLBACK=1 .venv/bin/python -m eval.red_team --show-cases --output /tmp/day23_redteam.json
# .venv/bin/python -m eval.red_team --backend live-llm --show-cases
# .venv/bin/python -m eval.red_team --backend live-api --show-cases
```
*(Verifies atomic Redis `TOKEN_BUCKET_LUA` burst/refill, `X-RateLimit-*` + `Retry-After` headers, `X-Forwarded-For` anti-spoofing, JWT `alg=none`/forgery rejection, cross-tenant BOLA/IDOR isolation across CRUD/SSE/S3/Redis/RAG/Studio, and `100.0%` prompt-injection quarantine compliance.)*

### 4. Run Full API, Worker & Eval Suite
```bash
cd notebook-clone
# If your local .env overrides LLM_MODEL, pass the default config model when running test_llm_gateway.py
FAST_EMBEDDING_FALLBACK=1 LLM_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b \
  make test
```

### 5. Run Day 21–22 Evaluation Benchmark, CI Gate & Validation (`120` QA Pairs)
```bash
cd notebook-clone
# 1. Validate corpus SHA-256 checksums and chunk-level quote grounding
.venv/bin/python -m eval.validate_dataset

# 2. Run full 120-pair evaluation benchmark & >=85% Faithfulness CI gate
make eval
# Or against running Docker stack (FastAPI + ParadeDB + bge-m3 + LLM):
# .venv/bin/python -m eval.run_eval --backend live-api --limit 10 --show-failures

# 3. Run automated evaluation & CI workflow pytest suite (21 tests) & Ruff checks
FAST_EMBEDDING_FALLBACK=1 .venv/bin/python -m pytest eval/tests -v
.venv/bin/ruff check eval
```
Verifies SHA-256 corpus integrity across all 6 complex documents, stratified language/unanswerable coverage (`64 EN / 28 HI / 28 Mixed`, `25 Unanswerable`), **Recall@8 (`99.3%`)**, **MRR (`0.9596`)**, **Citation Precision (`87.7%`)**, **Claim Faithfulness (`100.0% >= 85%`)**, and **0 unanswerable hallucinations**.

### 6. Run Day 19–20 Podcast, TTS, Chat Command & Query Cache Tests
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/python -m pytest \
  worker/tests/test_podcast_pipeline.py \
  apps/api/tests/test_artifacts.py \
  apps/api/tests/test_audio_command.py \
  apps/api/tests/test_query_cache.py \
  apps/api/tests/test_chat_sse.py -v
```

### 7. Verify Live Container CPU & GPU Audio Synthesis, Metrics & Rate Limiters
```bash
# Verified inside notebook-worker-io (Kokoro INT8 CPU) & notebook-worker-ml (CUDA 12 ORT)
docker compose -f docker-compose.gpu.yml up -d

# Check Prometheus metrics exposition
curl -s http://localhost:8000/metrics | head -n 25

# Burst-test live Redis token-bucket rate limiter on /auth/login (returns 429 after 10 attempts)
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "req=$i status=%{http_code}\n" -X POST http://localhost:8000/auth/login \
    -H "Content-Type: application/json" -d '{"email":"nobody@example.com","password":"wrong"}'
done
```

### 8. Run Worker Ingestion, Telemetry & Studio Reducer Tests (119 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/python -m pytest worker/tests -v
```
Tests verify:
- Celery W3C `traceparent` propagation (`before_task_publish` / `task_prerun` / `task_postrun`), Celery `timelimit`/`retries`/`stamps` type preservation, and `instrument_celery_task` Prometheus metrics (`test_worker_telemetry.py`)
- Two-host podcast script budgeting (`140` WPM calibration), `Semaphore(5)` TTS concurrency, isolated per-turn retries, Kokoro `model-files-v1.0` caching, CPU vs CUDA session selection, `50ms` crossfade timeline, `-16 LUFS` loudnorm parsing, Redis WPM EMA calibration, and Celery audio tasks (`test_podcast_pipeline.py`)
- Executive Summary, FAQ, Study Guide, and Timeline Pydantic reducers, schema validation, NVIDIA token budget preservation, code-fence stripping, and extractive fallback (`test_reducers.py`)
- Celery `generate_studio_artifact` state machine transitions (`queued` -> `running` -> `ready`) (`test_reducers.py`)
- Per-source `map_summary` generation, bounded excerpts, NVIDIA token headroom, malformed rejection, and fallback (`test_summarizer.py`)
- Two-stage chord orchestration, `summarizing` status progression, and scratch key cleanup (`test_ingestion_chord.py`)
- YouTube transcript fetching, snippet aggregation, and fallback (`test_youtube_parser.py`)
- Audio transcription via `faster-whisper` and OpenAI Whisper API fallback (`test_audio_parser.py`)
- Second-level timestamp propagation in structure-aware chunker (`test_chunker.py`)
- Rotation-safe PDF parsing and table extraction (`test_pdf_parser.py`, `test_table_extractor.py`)
- DOCX sequential body traversal and character spans (`test_docx_parser.py`)
- PPTX visual order, slide locators, GFM tables, and speaker notes (`test_pptx_parser.py`)
- Trafilatura web parsing, metadata extraction, and SSRF blocking (`test_url_parser.py`)
- PaddleOCR and Tesseract fallback page OCR (`test_ocr_tasks.py`)
- Embedding batcher, cache hits, and deterministic vectors (`test_embedder.py`)
- Redis Streams progress events (`test_events.py`)

### 9. Run API Gateway, Observability, Security & RAG Cache Tests (222 tests)
Tests verify:
- Prometheus `/metrics` exposition, optional Bearer `METRICS_AUTH_TOKEN` enforcement, `resolve_route_template` cardinality safety, LLM/RAG/TTS/rate-limit/cache/prompt-security emission (`test_metrics.py`)
- OpenTelemetry W3C `traceparent` propagation, `X-Trace-Id` response header, full HTTP -> RAG -> LLM SSE parent-child span hierarchy, structlog `trace_id`/`span_id` injection, and TTS script/turn spans (`test_tracing.py`)
- Per-notebook multi-conversation token, USD cost, assistant count, cache hits, and TTFT aggregation plus cross-tenant/auth blocking (`test_usage.py`)
- Atomic Redis Lua token-bucket rate limiters (`auth_register`, `auth_login`, `upload`, `confirm`, `chat`, `artifact`), `X-RateLimit-*` / `Retry-After` headers, proxy anti-spoofing, and fail-open behavior (`test_rate_limiter.py`)
- Complete cross-tenant isolation & BOLA/IDOR security matrix across JWT forgery (`alg=none`), notebooks, sources, storage traversal, SSE, chat `source_ids`/`conversation_id`, artifacts, `preload_parent_context`, and `RedisQueryCache` (`test_cross_tenant_security.py`)
- Adversarial prompt-injection red-teaming across XML/chat-template breakouts, Unicode bidi/zero-width stealth, secret/markdown exfiltration, Studio/Podcast/Summarizer quarantine, and ungrounded refusal (`test_prompt_injection_redteam.py`)
- Studio Artifact endpoints `POST /notebooks/{id}/artifacts`, `GET /artifacts/tts-models`, `GET /artifacts/{id}`, `GET /notebooks/{id}/artifacts`, and `DELETE /artifacts/{id}` across Summary, FAQ, Study Guide, Timeline, and Audio with queue routing (`test_artifacts.py`)
- Natural-language Chat-to-Audio command detection, rule extraction, SSE `artifact_created` events, and unconfigured provider refusal (`test_audio_command.py`)
- Version-aware `RedisQueryCache` key hashing, hit/miss SSE streaming, `delete_user_source` invalidation, and Redis fail-open handling (`test_query_cache.py`)
- Tenant isolation across artifact generation, polling, listing, and deletion (`test_artifacts.py`)
- Direct synchronous artifact synthesis with mock LLM gateway (`test_artifacts.py`)
- Argon2id password hashing, JWT authentication, and token expiry (`test_auth.py`, `test_security.py`)
- Notebook CRUD and optimistic concurrency versioning (`test_notebooks.py`)
- Presigned S3 direct upload URLs, confirmation, quotas, and canonical content delivery (`test_sources.py`)
- Socket-level SSRF transport, private IP blocking, DNS pinning, and size caps (`test_ssrf_transport.py`)
- Hybrid RAG retrieval (HNSW + BM25 + RRF) and cross-encoder reranking (`test_retrieval.py`, `test_reranker.py`)
- Streaming SSE chat, XML-delimited prompts, and citation verification (`test_chat_sse.py`, `test_citation_verifier.py`)

### 10. Run Frontend Web Tests (14 tests) & Type Check
```bash
cd notebook-clone/apps/web
npx tsc --noEmit && npm test
```
Verifies Streamdown citation AST plugin, Shiki syntax highlighting, KaTeX math rendering, 3-state citation badge lifecycle, and `findActiveTurnIndex` binary-search / `formatAudioTime` audio sync utilities.

### 11. Build Frontend Web Application
```bash
cd notebook-clone/apps/web
npm run build
```
Verifies Next.js 15 App Router compilation, static page generation, and strict TypeScript types across all viewer components.

---

## API Endpoint Reference

| Method | Route | Description | Auth |
|---|---|---|:---:|
| `POST` | `/auth/register` | Register new user account with Argon2id hash | None |
| `POST` | `/auth/login` | Authenticate credentials and issue JWT bearer token | None |
| `GET` | `/notebooks` | List notebooks owned by authenticated user | Bearer |
| `POST` | `/notebooks` | Create new isolated notebook | Bearer |
| `GET` | `/notebooks/{id}` | Retrieve notebook metadata and active version | Bearer |
| `PATCH` | `/notebooks/{id}` | Rename notebook and increment version | Bearer |
| `DELETE` | `/notebooks/{id}` | Delete notebook and cascade related sources/chunks | Bearer |
| `POST` | `/notebooks/{id}/sources/upload-url` | Generate presigned AWS SigV4 PUT upload URL | Bearer |
| `POST` | `/sources/{id}/confirm` | Confirm upload/URL, validate SSRF, and dispatch Celery chord | Bearer |
| `GET` | `/notebooks/{id}/sources` | List all sources with processing units, status badges, and map_summary | Bearer |
| `GET` | `/sources/{id}` | Get processing progress, unit counters, and map_summary | Bearer |
| `DELETE` | `/sources/{id}` | Remove source, delete S3 object, cascade chunks | Bearer |
| `GET` | `/sources/{id}/events` | Resumable Redis Stream SSE progress stream (`Last-Event-ID`) | Bearer |
| `GET` | `/sources/{id}/view-url` | Generate short-lived presigned GET URL for source viewing | Bearer |
| `GET` | `/sources/{id}/content` | Retrieve canonical reconstructed text content & metadata | Bearer |
| `POST` | `/notebooks/{id}/chat` | SSE streaming chat with query caching, Chat-to-Audio commands, and citation verification | Bearer |
| `GET` | `/notebooks/{id}/messages` | Retrieve conversation history and persisted citation state | Bearer |
| `GET` | `/artifacts/tts-models` | List available TTS engines (`kokoro`, `edge`, `openai`, `nvidia`) and voices | Bearer |
| `POST` | `/notebooks/{id}/artifacts` | Create queued studio artifact (Summary, FAQ, Study Guide, Timeline, Audio Overview) | Bearer |
| `GET` | `/notebooks/{id}/artifacts` | List all studio artifacts generated for this notebook (with presigned `audio_url`) | Bearer |
| `GET` | `/artifacts/{id}` | Poll studio artifact status, structured JSON content, and presigned `audio_url` | Bearer |
| `DELETE` | `/artifacts/{id}` | Permanently delete studio artifact and associated MinIO audio object | Bearer |
| `GET` | `/notebooks/{id}/usage` | Retrieve aggregated prompt/completion tokens, USD cost, cache hits & avg TTFT | Bearer |
| `GET` | `/metrics` | Expose Prometheus exposition metrics (protected when `METRICS_AUTH_TOKEN` is set) | Optional Bearer |
| `GET` | `/health` | Gateway liveness probe | None |
| `GET` | `/health/ready` | Gateway readiness probe verifying PostgreSQL and Redis connectivity | None |

---

## Security & Operational Standards

1. **Strict Tenant Boundary Enforcement**: Every database query on `notebooks`, `sources`, `parent_chunks`, `child_chunks`, `conversations`, and `artifacts` enforces `WHERE user_id = :authenticated_user_id` at the repository layer, backed by `notebook_id` defense-in-depth inside `HybridRetriever` and `preload_parent_context()`, filename traversal sanitization, and versioned `RedisQueryCache` scoping.
2. **Atomic Distributed Rate Limiting**: Redis Lua token-bucket limiters (`app/core/rate_limit.py`) protect `/auth/register` & `/auth/login` by IP (before Argon2id hashing) and upload/confirm/chat/artifact routes by `user_id`, with `X-Forwarded-For` anti-spoofing and `RATE_LIMIT_FAIL_OPEN` resilience.
3. **SSRF Mitigation**: Custom `httpcore` network backend resolves and validates every IPv4/IPv6 address against RFC 1918, RFC 3927, RFC 6598, loopback, and cloud metadata before socket creation, connecting directly to the validated IP while preserving SNI and HTTP Host headers.
4. **Prompt Injection Quarantine (`app/core/prompt_security.py`)**: Source context, map summaries, Studio reduce inputs, podcast rules, and chat history are sanitized against invisible Unicode controls, XML context breakouts, and chat-template tokens inside `<source_context>`, `<source>`, and `<source_document>` delimiters, verified continuously by `eval/red_team.py`.
5. **Idempotent Ingestion**: Chords compute `content_hash = sha256(raw_bytes)` before chunking to detect duplicate uploads within the same notebook.
6. **Observability & Container Supply-Chain Hygiene**: All HTTP/SSE/Celery/SQLAlchemy/S3/LLM/TTS spans carry correlated `trace_id`/`span_id`, `/metrics` enforces route template normalization against cardinality explosions, SLO breach alerts run continuously in Prometheus, and GHCR release builds undergo Trivy CVE scans plus Buildx SBOM & provenance attestation.

---

## License

This project is licensed under the Apache 2.0 License.
