<div align="center">

# NotebookLM Clone

**An open-source, self-hostable AI research workspace for grounded document analysis, verifiable inline citations, and synchronized two-host podcast generation.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![ParadeDB pgvector](https://img.shields.io/badge/ParadeDB-pgvector%20%2B%20BM25-336791?logo=postgresql&logoColor=white)](https://www.paradedb.com/)
[![Celery + Redis](https://img.shields.io/badge/Celery-Redis%20Broker-37814A?logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![BGE-M3](https://img.shields.io/badge/Embeddings-BAAI%2Fbge--m3-FF6F00)](https://huggingface.co/BAAI/bge-m3)
[![Status](https://img.shields.io/badge/Status-Active%20Development-2EA44F)](#roadmap)

</div>

> **Self-Hostable & Evidence-First**: Built around hybrid dense + sparse retrieval, cross-encoder reranking, sentence-level citation verification, and cached Map-Reduce synthesis across English, Hindi, and code-switched corpora.

---

## Table of Contents

- [Product Showcase](#product-showcase)
- [Architecture](#architecture)
- [Hybrid RAG and Citation Verification](#hybrid-rag-and-citation-verification)
- [Podcast Studio and AI Studio](#podcast-studio-and-ai-studio)
- [Evaluation and Performance Benchmarks](#evaluation-and-performance-benchmarks)
- [Overview and Key Capabilities](#overview-and-key-capabilities)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [Project Structure](#project-structure)
- [API Documentation](#api-documentation)
- [Security](#security)
- [Testing and Development](#testing-and-development)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License and Acknowledgements](#license-and-acknowledgements)

---

## Product Showcase

NotebookLM Clone pairs a three-pane research workspace with verifiable document grounding: upload multi-format sources on the left, ask grounded questions with verified citation pills in the center, and inspect cited evidence or synthesize audio briefings and study guides on the right.

<div align="center">
  <img src="./docs/assets/workspace-overview.png" alt="NotebookLM Clone Editorial Three-Pane Research Workspace" width="100%" />
  <p><em>Editorial Light three-pane workbench showing active multi-format sources (PDF, PPTX, and standalone PNG diagrams), grounded Q&amp;A with citation badges and a <code>Ctrl+V</code> image prompt bar, <code>⌘ Quick Jump</code> command palette, and Studio Lab artifact generators.</em></p>
</div>

What makes this workspace different:
- **Zero black-box citations**: Every inline `[n]` badge is checked at the sentence level and resolves directly to a PDF bounding box, standalone image region, clean text character span, or media timestamp.
- **Multimodal vision + hybrid retrieval**: Supports standalone image sources (PNG, JPEG, WebP, GIF, BMP, TIFF) and direct clipboard `Ctrl+V` image pasting in chat queries alongside dense `BAAI/bge-m3` embeddings (`pgvector` HNSW), ParadeDB BM25 (`icu` tokenizer), RRF, and cross-encoder reranking.
- **Broadcast-mastered audio briefings**: Two-host scripts synthesized concurrently via Kokoro ONNX, Edge TTS, OpenAI, or NVIDIA voices, normalized to EBU R128 `-16 LUFS`, and paired with a persistent mini-bar and 60fps synced transcript player.

---

## Architecture

### System Architecture

```mermaid
flowchart TB
    User["Browser / Client"] --> Web["Next.js 15 Frontend (:3000)"]
    Web -->|"REST + SSE + Presigned PUT/GET"| API["FastAPI Backend (:8000)"]

    subgraph DataLayer["State & Storage"]
        DB["ParadeDB PostgreSQL 16\n(pgvector HNSW + pg_search BM25)"]
        Redis["Redis 7\n(Broker, Cache, Rate Limits)"]
        MinIO["MinIO / S3\n(Sources, Chat Images & Audio)"]
    end

    subgraph AsyncWorkers["Celery Distributed Workers"]
        WorkerIO["worker-io\n(Parsing, URL/YT, Finalize)"]
        WorkerML["worker-ml (CPU / GPU)\n(VLM/PaddleOCR, Whisper, BGE-M3, Kokoro/FFmpeg)"]
    end

    subgraph ModelServices["Inference & Audio"]
        Models["Local Hugging Face Models\n(BAAI/bge-m3, Cross-Encoder Reranker)"]
        LLM["LLMGateway Providers\n(NVIDIA NIM, OpenAI, Cohere, Ollama)"]
        TTS["TTS & Audio Mastering\n(Kokoro ONNX, Edge TTS, FFmpeg)"]
    end

    subgraph Observability["Optional Observability Profile"]
        Prom["Prometheus (:9090)"]
        Jaeger["Jaeger OTLP (:16686)"]
    end

    API <--> DB
    API <--> Redis
    API <--> MinIO
    API --> Models
    API --> LLM
    API -->|"Enqueue Tasks"| Redis
    Redis --> WorkerIO
    Redis --> WorkerML
    WorkerIO <--> DB
    WorkerIO <--> MinIO
    WorkerML <--> DB
    WorkerML <--> MinIO
    WorkerML --> Models
    WorkerML --> LLM
    WorkerML --> TTS

    API -.->|"Metrics / traces"| Prom
    API -.->|"OTLP HTTP"| Jaeger
    WorkerIO -.-> Jaeger
    WorkerML -.-> Jaeger
```

### Technology Stack

| Component | Technology | Purpose |
|---|---|---|
| Frontend | Next.js 15, React 19, TypeScript, Tailwind CSS, `react-resizable-panels`, `cmdk`, `next-themes`, `react-pdf`, `streamdown` | Editorial Light/Dark 3-pane workbench, `Cmd/Ctrl+K` palette, `Ctrl+V` image paste in chat, PDF/Image bbox viewers, interactive Quiz & 3D Flashcards, persistent audio player |
| Backend | FastAPI, Python 3.12, Uvicorn, Pydantic v2, SQLAlchemy 2 (`asyncpg`), Alembic, `Pillow` | Async REST/SSE API, multimodal chat attachments, raster image validation, dependency-injected security, database migrations |
| Database | PostgreSQL 16 via `paradedb/paradedb` | Relational multi-tenant state (`users`, `notebooks`, `sources`, chunks, `messages.attachments`, artifacts, telemetry) |
| Vector Search | `pgvector` (`VECTOR(1024)`, HNSW cosine index) | Semantic similarity search over `BAAI/bge-m3` chunk embeddings |
| Full-Text Search | ParadeDB `pg_search` (BM25 with `icu` tokenizer) | Multilingual exact-keyword, entity, and numeric matching |
| Task Queue | Celery 5.4 + Redis 7 | Distributed chord workflows across `ingest_io`, `ingest_ocr_gpu`, `studio_tts`, and `studio_tts_gpu` |
| Object Storage | MinIO (S3-compatible via `boto3`) | Presigned uploads/downloads for raw source documents, pasted chat images, and mastered podcast MP3 files |
| Embeddings | `BAAI/bge-m3` (`sentence-transformers`) | Contextualized dense vector generation (`1024`-d) for ingestion and query retrieval |
| Reranking | Cross-Encoder (`mmarco-mMiniLMv2-L12-H384-v1` CPU / `bge-reranker-v2-m3` GPU) | High-precision pairwise candidate rescoring and evidence threshold gating |
| LLM Integration | Custom `LLMGateway` (NVIDIA NIM, OpenAI, Cohere, Ollama) | Multimodal vision + streaming chat, query rewriting, Map-Reduce Studio artifacts, and podcast scripting |
| OCR & Vision Ingestion | VLM (`OCR_VLM_ENABLED`) + `PaddleOCR` + `pytesseract` fallback | Visual summary + verbatim Markdown OCR for low-text PDFs and standalone image uploads |
| Speech Transcription | `faster-whisper` + `youtube-transcript-api` + `trafilatura` | Audio/video transcription, YouTube caption extraction, and clean web article extraction |
| TTS & Mastering | `kokoro-onnx`, `edge-tts`, OpenAI/NVIDIA TTS, `FFmpeg` | Multi-voice synthesis normalized to two-pass EBU R128 (`-16 LUFS`, 192 kbps MP3) |
| Monitoring | `prometheus-client`, OpenTelemetry, `structlog`, Jaeger | `/metrics` counters/histograms, distributed API/worker trace spans, structured JSON logs |

---

## Hybrid RAG and Citation Verification

### Retrieval-to-Verification Pipeline

```mermaid
flowchart LR
    Q["User Query"] --> QR["Query Intent &\nRewriting"]
    QR --> Cache{"Redis Versioned\nCache Hit?"}
    Cache -->|"Yes"| Stream
    Cache -->|"No"| Hyb["Hybrid Retrieval\n(pgvector HNSW + ParadeDB BM25)"]
    Hyb --> RRF["Reciprocal Rank\nFusion (RRF)"]
    RRF --> RR["Cross-Encoder Reranking\n& Evidence Gate"]
    RR -->|"Insufficient Evidence"| Refuse["Grounded Refusal"]
    RR -->|"Supported"| Ctx["Parent Context &\nXML Quarantine"]
    Ctx --> Gen["Streaming LLM\nGeneration"]
    Gen --> Ver["Sentence-Level\nCitation Verifier"]
    Ver --> Stream["SSE Tokens +\nVerified Citations"]
```

<div align="center">
  <img src="./docs/assets/citation-highlighting.png" alt="Interactive PDF Citation Bounding-Box Highlighting" width="100%" />
  <p><em>Clicking verified citation badge <code>[4]</code> jumps the Source Viewer straight to Page 1 of the PDF with normalized bounding-box overlays and the verified source evidence quote card.</em></p>
</div>

<div align="center">
  <img src="./docs/assets/multimodal-image-viewer.png" alt="Multimodal Chat Image Paste and Interactive ImageViewer" width="100%" />
  <p><em>Multimodal chat query with a directly pasted telemetry schematic paired against indexed notebook sources, alongside the interactive <code>ImageViewer</code> (zoom/rotate controls and extracted OCR text tab).</em></p>
</div>

### How the Ingestion & Grounding Pipelines Work

Detailed architecture notes and invariants live in [docs/architecture.md](./docs/architecture.md).

<details>
<summary>1. Two-Stage Document Ingestion (Celery Chord)</summary>

Why a two-stage chord? Separating lightweight I/O parsing from heavy compute avoids blocking API threads and lets queues scale independently:

1. Clients upload directly to MinIO using a presigned PUT URL (`POST /notebooks/{id}/sources/upload-url`) and confirm via `POST /sources/{id}/confirm` (or trigger re-indexing later via `POST /sources/{id}/reingest`).
2. `worker-io` (`ingest_io`) extracts structured blocks using registered parsers (`.pdf`, `.docx`/`.doc`, `.pptx`/`.ppt` with slide notes, standalone raster images via `ImageParser` with EXIF orientation normalization, web URLs/HTML via Trafilatura, YouTube transcripts, and audio/video via Faster-Whisper, plus plain-text fallback handling).
3. Low-text PDF pages (`< 50` characters) and standalone image sources dispatch `ocr_page_batch` tasks to `worker-ml` (`ingest_ocr_gpu`), running VLM Visual/Markdown OCR (`OCR_VLM_ENABLED=true`) with `PaddleOCR` → `pytesseract` (`eng`) fallback.
4. Child chunks fan out to batched `embed_batch` jobs computing `1024`-d `BAAI/bge-m3` vectors, then `finalize_source_ingestion` persists the ~400-token `map_summary` and increments `notebooks.notebook_version`.

</details>

<details>
<summary>2. Structure-Aware Parent-Child Chunking</summary>

Why index two granularities? Small chunks sharpen retrieval precision while larger parent sections preserve reasoning context:

- **Parent Chunks (`600–800` tokens)** group consecutive blocks sharing the same `heading_path`, keeping section headers paired with introductory paragraphs.
- **Child Chunks (`150–200` tokens, `15%` sentence overlap)** keep clean unmodified `text` for ParadeDB BM25 search and quote verification while embedding `[Document: {title} | Section: {section_path}] {text}` and deduplicating via SHA-256 `chunk_hash`.
- Normalized PDF bounding boxes (`rect: [x0, y0, x1, y1]`), character offsets (`TextViewer`), and audio/video timestamps (`MediaViewer`) travel with every child chunk.

</details>

<details>
<summary>3. Hybrid Retrieval, Reciprocal Rank Fusion, and Versioned Caching</summary>

Why combine dense vectors and BM25? `BAAI/bge-m3` bridges cross-lingual semantics (such as English questions over Hindi/Hinglish text) while ParadeDB BM25 (`icu` tokenizer) locks onto numeric thresholds, station IDs, and technical terms:

- Candidates merge via Reciprocal Rank Fusion (`RRF`), then pass through a cross-encoder reranker under `torch.inference_mode()`.
- `EvidenceEvaluator` enforces `RERANKER_MIN_SCORE` and lexical coverage thresholds, returning a grounded refusal instead of fabricating an answer when sources lack evidence.
- Verified responses are cached at `rag:qcache:{notebook_id}:{notebook_version}:{query_hash}`, invalidating in `O(1)` whenever sources change.

</details>

<details>
<summary>4. Sentence-Level Citation Verification</summary>

Why verify citations during streaming? Unchecked inline `[n]` numbers frequently point to irrelevant passages:

- `SentenceBuffer` buffers streamed LLM tokens across English and Devanagari (`।`) sentence boundaries.
- `CitationVerifier` validates cited spans against retrieved chunk texts and parent contexts, emitting structured SSE citation events (`source_id`, `page`, `bboxes`, `char_start`/`char_end`, `timestamp_start`/`timestamp_end`, `locator.type` including `"image"`, `quote`).
- Clicking a `CitationBadge` jumps `PdfCanvas`, `ImageViewer`, `TextViewer`, or `MediaViewer` straight to the source locator.
- Pasting/attaching images directly in the chat query textarea uploads raster payloads cleanly via `POST /notebooks/{id}/chat/attachments/upload-url`, stores durable keys in `messages.attachments`, bypasses text-retrieval refusals for pure visual queries, and combines `<source_context>` citations when notebook sources match.

</details>

---

## Podcast Studio and AI Studio

NotebookLM Clone synthesizes structured study documents and synchronized two-host podcasts (**Alex** and **Maya**) from precomputed source summaries, with interactive turn highlighting powered by a 60fps `requestAnimationFrame` loop (`useAudioSync`).

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="./docs/assets/podcast-studio.png" alt="Podcast Studio Synchronized Player and Persistent MiniAudioBar" width="100%" />
      <p><strong>Podcast Studio &amp; Mini-Bar</strong>: Live <code>kokoro</code> CPU synthesis mastered to <code>-16 LUFS</code>, calibrated at <code>100 WPM</code>, honoring custom <code>&lt;user_command_rules&gt;</code> with synchronized dialogue turns and a persistent footer <code>MiniAudioBar</code>.</p>
    </td>
    <td width="50%" valign="top">
      <img src="./docs/assets/studio-artifacts.png" alt="Studio Map-Reduce Study Guide Interactive Practice Quiz" width="100%" />
      <p><strong>Cached Map-Reduce Studio (Dark Theme)</strong>: Cross-document <em>Study Guide</em> featuring Core Concepts, 3D Flip Flashcards, live-graded Practice Quiz with answer rationales, Glossary, and Essay Prompts.</p>
    </td>
  </tr>
</table>

<details>
<summary>5. Cached Map-Reduce Studio Generation</summary>

Why precompute `map_summary`? Summarizing multi-document notebooks directly at query time overflows context windows and increases tail latency:

- At ingestion finalization, `worker/ingestion/summarizer.py` condenses up to `8,000` input tokens per source into a Pydantic-validated ~400-token `MapSummary` stored in `sources.map_summary` (JSONB).
- On-demand Studio generators (`summary`, `faq`, `study_guide`, `timeline`) reduce only selected `map_summary` records inside XML-quarantined prompts, falling back deterministically to extractive assembly if the upstream LLM provider fails.

</details>

<details>
<summary>6. Concurrent Two-Host Podcast Synthesis & EBU R128 Mastering</summary>

Why custom FFmpeg mastering and WPM calibration? Stitching disparate TTS clips causes speaker volume jumps and script timestamp drift:

- `PodcastDialogueReducer` writes structured **Alex** (`host_1`) and **Maya** (`host_2`) dialogue calibrated around `140` WPM and supports natural-language Chat-to-Audio instructions via `<user_command_rules>`.
- Dialogue turns synthesize concurrently via `asyncio.Semaphore(5)` with per-turn retries across `kokoro`, `edge`, `openai`, or `nvidia` voices.
- `AudioMixer` standardizes clips to 44.1 kHz stereo PCM WAV, stitches with 50 ms crossfades, normalizes to two-pass EBU R128 (`-16 LUFS`, `192 kbps` MP3), saves exact `start_sec`/`end_sec` timings, and updates Redis WPM calibration (`tts:calibration:wpm:{provider}`).

</details>

---

## Evaluation and Performance Benchmarks

All evaluation harnesses live under `eval/` and enforce automated quality, security, smoke, and latency gates. Full per-language tables and methodology are in [docs/evaluation.md](./docs/evaluation.md).

### Grounding & Retrieval Quality (`make eval` / `eval/run_eval.py`)

Verified across a **6-document, 120-QA multilingual benchmark** (`95` answerable, `25` unanswerable; `64` English, `28` Devanagari Hindi, `28` code-switched Hinglish/Devanagari) in deterministic offline `--backend local` mode (exercising the real parsers, `StructureAwareChunker`, hybrid RRF retrieval, reranking, XML quarantine, and `CitationVerifier`):

| Metric | Verified Result (`--backend local`) | CI Gate Threshold |
|---|---:|---:|
| Evaluation QA pairs | `120` (`64` EN / `28` HI / `28` Mixed) | — |
| Recall@8 | `99.3%` (`DocRecall@8: 99.7%`) | `>= 75.0%` |
| MRR | `0.9596` | `>= 0.65` |
| Citation Precision | `87.7%` | `>= 75.0%` |
| Claim Faithfulness | `100.0%` | `>= 85.0%` |
| Unanswerable hallucinations | `0` (`100.0%` refusal rate) | `<= 0` |

> **Offline vs. Live Distinction**: `--backend local` verifies deterministic chunking, retrieval, quarantine, and verification logic in CI without external LLM variance. Live end-to-end generative runs use `--backend live-api` or `--live-llm --llm-judge`.

### Measured Latency SLAs (`make latency-bench`)

| Metric | Measured Result | SLA Target |
|---|---:|---:|
| Hybrid retrieval mean | `211.2 ms` (`p50: 207.5 ms`) | `< 400 ms` |
| Hybrid retrieval p95 | `238.3 ms` (`max: 245.0 ms`) | `< 400 ms` |
| Server TTFT mean | `1248.9 ms` (`p95: 1799.3 ms`) | `< 2000 ms` |
| Client SSE TTFT mean | `1283.2 ms` (`p95: 1833.4 ms`) | `< 2000 ms` |
| Redis cache hit TTFT | `35.5 ms` (`verified=True`) | — |

**Benchmark Conditions**: Measured live via `make latency-bench` against the Docker Compose CPU stack on a 12-core Linux host (`RAG_WARMUP_ON_STARTUP=true`, `API_WORKERS=1`, `BAAI/bge-m3`, `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` on CPU, NVIDIA NIM `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` with `NVIDIA_CHAT_ENABLE_THINKING=false`) across 1 warmup query, 8 EN/HI/Mixed queries, and a Redis cache-hit check. Figures represent that reference setup and upstream API network latency rather than universal guarantees.

### Security Red-Teaming & Smoke Verification

- **Prompt-Injection Red Teaming (`make redteam`)**: `16/16` (`100.0%`) passed across 7 attack categories (`--backend local`; also supports `live-llm` and `live-api`).
- **End-to-End Live Smoke (`make smoke-live`)**: `8/8` stages passed against the running Compose stack (health/metrics -> auth & rate-limit headers -> tenant isolation -> PDF upload/ingest/view -> SSE grounded chat -> query cache & grounded refusal -> usage ledger & Studio artifacts -> cascade teardown).

---

## Overview and Key Capabilities

Generic LLM chat apps make it difficult to audit answers or trust citations across complex files. **NotebookLM Clone** is designed for engineers, researchers, and self-hosters who need source-grounded answers, tenant boundaries, and reproducible evaluation gates across 8 capability areas:

1. **Document & Image Intelligence**: Two-stage Celery chord parsing for PDF (`PyMuPDF` + `pdfplumber`), DOCX, PPTX (with speaker notes), standalone images (`ImageParser` for PNG/JPEG/WebP/GIF/BMP/TIFF), web URLs/HTML (`Trafilatura`), YouTube transcripts, audio/video (`Faster-Whisper`), VLM-first OCR with `PaddleOCR`/`Tesseract` fallback, re-ingestion (`POST /sources/{id}/reingest`), and live SSE status streaming.
2. **Hybrid RAG & Multimodal Vision Engine**: Parent-child chunking, `BAAI/bge-m3` `1024`-d HNSW vector search, ParadeDB BM25 (`icu` tokenizer), RRF fusion, cross-encoder reranking, `O(1)` version-scoped Redis query caching, and direct `Ctrl+V` query image pasting for NVIDIA/OpenAI/Ollama vision models.
3. **Citation Verification**: Streaming EN/HI sentence buffering and empirical evidence verification producing grounded refusals when support is absent.
4. **Editorial Research Studio UI & Viewers**: Light/Dark themes, resizable 3-pane workspace, `Cmd/Ctrl+K` command palette, `PdfCanvas` and `ImageViewer` (zoom, rotate, bbox overlays, OCR text tab), `TextViewer` character-span highlights, `MediaViewer` timestamp seeking, lightbox previews, and `Streamdown` Markdown/LaTeX/CJK rendering.
5. **AI Studio**: Persistent per-source `MapSummary` precomputation feeding cross-document Summary, FAQ, Study Guide (interactive graded Quiz & 3D Flashcards), and Timeline reducers with deterministic fallbacks.
6. **Podcast Studio**: Two-host scripts calibrated at ~140 WPM, Chat-to-Audio natural-language steering, concurrent `Semaphore(5)` TTS synthesis, `-16 LUFS` FFmpeg mastering, persistent bottom `MiniAudioBar`, and 60fps synced playback.
7. **Security and Reliability**: Argon2id hashing, HS256 JWT, tenant isolation, atomic Redis Lua token-bucket rate limiting, DNS-pinned SSRF transport, XML/template prompt quarantine, and presigned MinIO URLs.
8. **Monitoring and Evaluation**: Per-notebook token/cost/TTFT usage ledger, Prometheus `/metrics`, OpenTelemetry tracing (`Jaeger`), Alertmanager rules (`infra/prometheus/alerts.yml`), and automated offline/live test harnesses.

---

## Quick Start

### Prerequisites

- **Docker** and **Docker Compose v2** (`docker compose version`)
- **Python 3.12+** and **Node.js 22+** (only required for running host test suites outside Docker)
- **Hardware**: `8 GB+` RAM recommended for local `BAAI/bge-m3` embeddings + CPU reranking; **NVIDIA GPU + NVIDIA Container Toolkit** (CUDA 12.4+) for GPU mode

### Installation & Environment Setup

```bash
cd notebook-clone
cp .env.example .env
```

Edit `.env` before booting the stack:
- Add at least one LLM credential (`NVIDIA_API_KEY` for default `LLM_PROVIDER=nvidia`, or configure `OPENAI_API_KEY`, `COHERE_API_KEY`, or `OLLAMA_BASE_URL`).
- Replace default credentials (`JWT_SECRET_KEY`, `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD`) before non-local deployment.

### CPU Deployment (Default)

```bash
make up-cpu
# equivalent: docker compose up --build -d
```

### NVIDIA GPU Deployment

Extends `docker-compose.yml` via `docker-compose.gpu.yml` (`TTS_GPU_ENABLED=true`, `TTS_DEVICE=cuda`, `PADDLE_USE_GPU=1`, Kokoro ONNX, and Celery GPU queues `ingest_ocr_gpu,studio_tts_gpu`):

```bash
make up-gpu
# equivalent: docker compose -f docker-compose.gpu.yml up --build -d
```

### Verify Installation

Wait briefly for `RAG_WARMUP_ON_STARTUP=true` to preload embedding and reranker weights, apply any pending Alembic schema migrations (required when upgrading existing Postgres volumes), and verify health endpoints:

```bash
docker exec notebook-api alembic upgrade head
curl -sf http://localhost:8000/health
curl -sf http://localhost:8000/health/ready
```

| Service | URL | Scope | Purpose |
|---|---|---|---|
| Web UI | `http://localhost:3000` | Required | Next.js 3-pane research workspace |
| API Server | `http://localhost:8000` | Required | FastAPI REST & SSE API |
| OpenAPI / Swagger | `http://localhost:8000/docs` | Required (non-prod) | Interactive Swagger docs (`APP_ENV != "production"`) |
| MinIO Console | `http://localhost:9001` | Required | S3 object storage console |
| Prometheus | `http://localhost:9090` | Optional (`make up-observability`) | Scrapes `/metrics` and evaluates `alerts.yml` |
| Jaeger UI | `http://localhost:16686` | Optional (`make up-observability`) | OpenTelemetry trace viewer |

---

## Configuration

Core variables defined in `.env.example` (full breakdown including rate-limit quotas and tracing controls in [docs/configuration.md](./docs/configuration.md)):

| Category | Key Variables | Default / Example |
|---|---|---|
| **Database & Storage** | `POSTGRES_PASSWORD`, `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD` | `secretpassword`, `minioadmin`, `minioadmin123` |
| **Security & Auth** | `JWT_SECRET_KEY`, `RATE_LIMIT_ENABLED`, `RATE_LIMIT_TRUST_PROXY_HEADERS`, `METRICS_AUTH_TOKEN` | Change secret; `true`, `false`, empty |
| **LLM Provider** | `LLM_PROVIDER`, `LLM_MODEL`, `NVIDIA_API_KEY`, `NVIDIA_CHAT_ENABLE_THINKING`, `OPENAI_API_KEY`, `COHERE_API_KEY`, `OLLAMA_BASE_URL` | `nvidia`, `nvidia/nemotron-3.5-super-vl-120b-a12b`, `false` |
| **Embeddings & Reranking** | `EMBEDDING_MODEL_ID`, `RERANKER_MODEL_ID`, `RERANKER_DEVICE`, `RAG_WARMUP_ON_STARTUP`, `API_WORKERS` | `BAAI/bge-m3`, `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, `cpu`, `true`, `1` |
| **OCR, Vision & Chat Images** | `OCR_VLM_ENABLED`, `OCR_VLM_MODEL`, `CHAT_MAX_IMAGES_PER_MESSAGE`, `CHAT_IMAGE_MAX_BYTES`, `CHAT_IMAGE_MAX_DIMENSION` | `true`, empty (inherits `LLM_MODEL`), `4`, `15 MiB`, `2048` |
| **GPU & Ingestion** | `CUDA_VISIBLE_DEVICES`, `YOUTUBE_PROXY` (optional) | `0`, commented out |
| **Observability** | `PROMETHEUS_ENABLED`, `OTEL_ENABLED`, `OTEL_EXPORTER_TYPE`, `OTEL_EXPORTER_OTLP_ENDPOINT` | `true`, `true`, `none` (`otlp` in observability profile), `http://jaeger:4318/v1/traces` |

---

## Project Structure

```text
notebook-clone/
├── apps/
│   ├── api/                 # FastAPI backend, Alembic migrations, RAG/LLM/Studio services (231 tests)
│   └── web/                 # Next.js 15 frontend, editorial workbench, PDF/Image/text/media viewers (18 tests)
├── worker/                  # Celery app, format & image parsers, VLM/Paddle/Tesseract OCR, chunker, embedder (132 tests)
├── eval/                    # 120-QA EN/HI/Mixed dataset, run_eval, red_team, smoke_test, latency_bench (33 tests)
├── infra/                   # Dockerfiles (api, web, worker-io, worker-ml, cpu), Prometheus configs & alerts
├── docs/                    # Architecture, configuration, API, evaluation, security, testing, assets/, runbooks/
├── scripts/                 # Operational scripts: backup_db.sh, reconcile_s3_orphans.py
├── docker-compose.yml       # Core CPU stack + optional observability profile
├── docker-compose.gpu.yml   # NVIDIA GPU overlay extending docker-compose.yml
├── docker-compose.prod.yml  # Production GHCR image stack
├── Makefile                 # Stack management, tests, eval gates, smoke & latency commands
└── .env.example             # Documented environment variable template
```

---

## API Documentation

Interactive OpenAPI specifications are served at `GET /docs` and `GET /redoc` when `APP_ENV != "production"`. See [docs/api-reference.md](./docs/api-reference.md) for the complete reference.

| Domain | Endpoints | Auth |
|---|---|---|
| **Authentication** | `POST /auth/register`, `POST /auth/login` | Public (IP rate-limited) |
| **Notebooks** | `GET /notebooks`, `POST /notebooks`, `GET/PATCH/DELETE /notebooks/{id}` | Bearer JWT |
| **Sources** | `POST /notebooks/{id}/sources/upload-url`, `GET /notebooks/{id}/sources`, `POST /sources/{id}/confirm`, `POST /sources/{id}/reingest`, `GET/DELETE /sources/{id}`, `GET /sources/{id}/view-url`, `GET /sources/{id}/content`, `GET /sources/{id}/events` (SSE) | Bearer JWT |
| **Chat** | `POST /notebooks/{id}/chat/attachments/upload-url`, `POST /notebooks/{id}/chat` (SSE streaming RAG + multimodal + citations), `GET /notebooks/{id}/messages` | Bearer JWT |
| **Studio & Podcast** | `POST/GET /notebooks/{id}/artifacts`, `GET /artifacts/tts-models`, `GET/DELETE /artifacts/{id}` | Bearer JWT |
| **Usage** | `GET /notebooks/{id}/usage` | Bearer JWT |
| **Health & Monitoring** | `GET /health`, `GET /health/ready`, `GET /metrics` (`METRICS_AUTH_TOKEN` optional), Web `GET /api/health` | Public / Optional Bearer |

---

## Security

Full technical security design is documented in [docs/security.md](./docs/security.md):

- **Argon2id & HS256 JWT**: Hardened `argon2-cffi` parameters (`time_cost=3`, `memory_cost=65536` KiB, `parallelism=4`) and 60-minute default JWT tokens.
- **Tenant Isolation**: Every notebook, source, chunk, usage, and artifact query scopes strictly to authenticated `user_id`; MinIO access uses short-lived presigned URLs after authorization.
- **Atomic Redis Rate Limiting**: Lua script (`TOKEN_BUCKET_LUA`) across auth, upload, confirm, chat, and artifact endpoints, ignoring `X-Forwarded-For` unless `RATE_LIMIT_TRUST_PROXY_HEADERS=true`.
- **DNS-Pinned SSRF Defense**: Validates resolved IPs against private/loopback/link-local ranges, caps downloads at `15 MB`, and enforces `5s` connect / `15s` read timeouts across max 3 redirects.
- **Prompt-Injection Quarantine**: Shared `app/core/prompt_security.py` strips zero-width/bidi characters, escapes XML boundary tags, neutralizes chat-template tokens (`<|im_start|>`, `[INST]`), and logs telemetry signals.
- **Input & Metrics Protection**: Strict Pydantic v2 validation across API and LLM JSON schemas plus optional Bearer `METRICS_AUTH_TOKEN` for `/metrics`.

---

## Testing and Development

Detailed developer commands live in [docs/testing.md](./docs/testing.md).

```bash
cd notebook-clone

# Offline Python suites (API 231, Worker 132, Eval 33) & release gate
make test
make eval
make redteam
make security-test
make observability-test
make smoke-test
make release-check

# Live stack validation (with make up-cpu or make up-gpu running)
make smoke-live
make latency-bench
```

Frontend, lint, static typing, and container verification:

```bash
# Component pytest runs
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest apps/api/tests -q -m "not integration"
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests -q

# Frontend checks (18 Node tests, TypeScript check, production build)
(cd apps/web && npx tsc --noEmit && npm test && npm run build)

# Ruff + Mypy (matching .github/workflows/ci.yml)
.venv/bin/ruff check apps/api worker eval scripts
.venv/bin/mypy apps/api/app/rag/citation_verifier.py apps/api/app/rag/evidence.py \
  apps/api/app/core/rate_limit.py apps/api/app/core/prompt_security.py \
  apps/api/app/core/ssrf_transport.py

# Compose & production container validation
make verify-containers
```

Operational runbooks: [Release Checklist](./docs/runbooks/release-checklist.md), [Disaster Recovery](./docs/runbooks/disaster-recovery.md), and [Incident Response](./docs/runbooks/incident-response.md).

---

## Roadmap

### Completed Core Platform
- Hybrid ParadeDB BM25 + `pgvector` HNSW RAG with structure-aware parent-child chunking and Reciprocal Rank Fusion.
- Two-stage Celery chord ingestion across PDF (VLM-first OCR with `PaddleOCR`/`Tesseract` fallback), DOCX, PPTX, standalone images (`ImageParser`), web URLs, YouTube, and audio/video with live SSE updates and `POST /sources/{id}/reingest`.
- Sentence-level citation verification linked to interactive PDF bounding boxes, image regions (`ImageViewer`), character spans, and media timestamps, plus multimodal `Ctrl+V` query image pasting.
- Editorial Light/Dark workspace with resizable panes, `Cmd/Ctrl+K` palette, interactive Study Guide quizzes/flashcards, persistent `MiniAudioBar`, and `-16 LUFS` two-host Podcast Studio with 60fps synchronized transcript playback.
- Argon2id + JWT authentication, tenant isolation, Redis rate limiting, SSRF defense, XML prompt quarantine, Prometheus/OpenTelemetry observability, and automated eval/red-team/smoke/latency harnesses.

### Future Improvements & Contribution Ideas
- Add an explicit root `LICENSE` file matching project distribution intent.
- Register dedicated plain-text/Markdown parsers cleanly in `worker/ingestion/parsers/__init__.py` alongside existing document and image parsers.
- Add automated `--live-llm --llm-judge` evaluation runs in CI matrix workflows alongside deterministic offline gates.

---

## Contributing

Contributions are welcome. Before opening a pull request:

1. Branch off `main` for feature or bugfix work.
2. Add or update unit/evaluation tests (`apps/api/tests`, `worker/tests`, `eval/tests`, or `apps/web`).
3. Ensure `make release-check`, `(cd apps/web && npx tsc --noEmit && npm test && npm run build)`, `ruff`, and `mypy` pass cleanly.
4. Never commit `.env` files, real API secrets, or fabricated benchmark figures.

---

## License and Acknowledgements

### License Status
No `LICENSE` file is currently present in this repository. Container Dockerfiles specify `org.opencontainers.image.licenses="Apache-2.0"` metadata labels for image tooling, which does not establish a repository-wide license file. Add or confirm an explicit root `LICENSE` file before distributing derivative works.

### Open-Source Stack
Built on [FastAPI](https://fastapi.tiangolo.com/), [Next.js](https://nextjs.org/), [ParadeDB](https://www.paradedb.com/), [pgvector](https://github.com/pgvector/pgvector), [Celery](https://docs.celeryq.dev/), [Redis](https://redis.io/), [MinIO](https://min.io/), [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3), [Sentence-Transformers](https://www.sbert.net/), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR), [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper), [Kokoro ONNX](https://github.com/thewh1teagle/kokoro-onnx), [FFmpeg](https://ffmpeg.org/), [Prometheus](https://prometheus.io/), and [OpenTelemetry](https://opentelemetry.io/).

*Disclaimer: This is an independent open-source project inspired by Google NotebookLM concepts and is not affiliated with, endorsed by, or maintained by Google.*
