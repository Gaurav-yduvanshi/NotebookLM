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
[![Tests](https://img.shields.io/badge/Tests-256%20Passed-brightgreen)](file:///home/gaurav/ml-workspace/NotebookLM/README.md)

A production-grade, open-source enterprise clone of **Google NotebookLM**. Features multi-format document and media ingestion (PDF, DOCX, PPTX, Web, YouTube transcripts, Audio recordings), socket-level SSRF protection with DNS pinning, two-stage Celery chord orchestration, precomputed ~400-token `map_summary` generation for Studio Map-Reduce artifact synthesis, hybrid retrieval (ParadeDB BM25 + pgvector HNSW fused via Reciprocal Rank Fusion), cross-encoder reranking, sentence-level streaming citation verification, a reactive multi-format viewer supporting character-span text highlighting and second-level media playback seeking, and a two-host podcast studio.

---

## System Architecture

```
                                  ┌───────────────────────────────┐
                                  │   Next.js 15 App Router UI    │
                                  │  (Sources, Chat, Studio/Doc)  │
                                  └───────────────┬───────────────┘
                                                  │ HTTP / SSE
                                                  ▼
                                  ┌───────────────────────────────┐
                                  │      FastAPI API Gateway      │
                                  │  - Argon2id & JWT Auth        │
                                  │  - Socket-Level SSRF Guard    │
                                  │  - Hybrid RAG & Query Rewrite │
                                  │  - Sentence Citation Verifier │
                                  │  - Canonical Content Delivery │
                                  └───────┬───────────────┬───────┘
                                          │               │
                     Direct Presigned S3  │               │ Redis Stream SSE
                     Uploads & Ingestion  │               │ Ingestion Progress
                                          ▼               ▼
                 ┌──────────────────────────────────────────────────┐
                 │                Celery Worker Fleet               │
                 │                                                  │
                 │   [ingest_io Queue]         [worker-ml Queue]    │
                 │   - PyMuPDF / Rotation      - PaddleOCR GPU/CPU  │
                 │   - python-docx Interleave  - faster-whisper INT8│
                 │   - python-pptx Slides      - OpenAI Fallback    │
                 │   - Trafilatura Web / SSRF  - Cross-Encoders     │
                 │   - YouTube Captions API                         │
                 │   - Two-Stage Chords                             │
                 │   - Precomputed map_summary                      │
                 └───────────────┬──────────────────┬───────────────┘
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
| **Security & Auth** | Argon2id, JWT, Socket SSRF Transport | Cryptographic password hashing, tenant isolation, DNS-pinned SSRF defense |
| **Document Parsers** | PyMuPDF, pdfplumber, python-docx, python-pptx, trafilatura | Document normalization into visual bboxes, slide indices, and character spans |
| **Media & Audio Transcription** | `youtube-transcript-api`, `faster-whisper` (CTranslate2 INT8), OpenAI Whisper API | Automatic caption extraction, speech-to-text, and second-level timestamp locators |
| **Map-Reduce Summarizer** | `SourceSummarizer`, `LLMGateway` (NVIDIA/OpenAI/Ollama) | Precomputed 400-token structured summaries on source finalization for sub-second Studio synthesis |
| **Embedding & Reranker** | BAAI/bge-m3, BAAI/bge-reranker-v2-m3 | Multilingual dense representation and cross-encoder relevance scoring |
| **Multi-Format Viewer** | react-pdf, Dynamic Multi-Format Router | Normalized visual bboxes, character-span highlights, and auto-seek media playback |
| **Audio Overview** | FFmpeg, asyncio.Semaphore | Two-host dialogue synthesis, -16 LUFS audio normalization |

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
| | **Days 17–20** | Studio reducers (Summary, FAQ, Study Guide, Timeline) & Two-Host Podcast Engine | ⏳ Upcoming |
| **Week 5** | **Days 21–25** | 100+ QA evaluation harness, token-bucket rate limiter, OpenTelemetry, container hardening | ⏳ Upcoming |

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

The project includes **256 comprehensive automated tests** across the API Gateway, Worker Ingestion Fleets, and Web Frontend.

### 1. Run Complete Backend Test Suite (246 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest apps/api/tests worker/tests -v
```

### 2. Run Worker Ingestion Tests (88 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests -v
```
Tests verify:
- Per-source `map_summary` generation, bounded excerpts, malformed rejection, and fallback (`test_summarizer.py`)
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

### 3. Run API Gateway Tests (158 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest apps/api/tests -v
```
Tests verify:
- Argon2id password hashing, JWT authentication, and token expiry (`test_auth.py`, `test_security.py`)
- Notebook CRUD and optimistic concurrency versioning (`test_notebooks.py`)
- Presigned S3 direct upload URLs, confirmation, quotas, and canonical content delivery (`test_sources.py`)
- Socket-level SSRF transport, private IP blocking, DNS pinning, and size caps (`test_ssrf_transport.py`)
- Hybrid RAG retrieval (HNSW + BM25 + RRF) and cross-encoder reranking (`test_retrieval.py`, `test_reranker.py`)
- Streaming SSE chat, XML-delimited prompts, and citation verification (`test_chat_sse.py`, `test_citation_verifier.py`)

### 4. Run Frontend Web Tests (10 tests)
```bash
cd notebook-clone/apps/web
npm test
```
Verifies Streamdown citation AST plugin, Shiki syntax highlighting, KaTeX math rendering, and 3-state citation badge lifecycle.

### 5. Build Frontend Web Application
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
| `POST` | `/notebooks/{id}/chat` | SSE streaming chat with citations and grounding verification | Bearer |
| `GET` | `/notebooks/{id}/messages` | Retrieve conversation history and persisted citation state | Bearer |

---

## Security & Operational Standards

1. **Strict Tenant Boundary Enforcement**: Every database query on `notebooks`, `sources`, `parent_chunks`, `child_chunks`, and `conversations` enforces `WHERE user_id = :authenticated_user_id` at the repository layer.
2. **SSRF Mitigation**: Custom `httpcore` network backend resolves and validates every IPv4/IPv6 address against RFC 1918, RFC 3927, RFC 6598, loopback, and cloud metadata before socket creation, connecting directly to the validated IP while preserving SNI and HTTP Host headers.
3. **Prompt Injection Quarantine**: Source context is encapsulated inside `<source_context id="...">` XML blocks with strict instructions that retrieved content is passive reference data and must never be interpreted as instructions.
4. **Idempotent Ingestion**: Chords compute `content_hash = sha256(raw_bytes)` before chunking to detect duplicate uploads within the same notebook.

---

## License

This project is licensed under the Apache 2.0 License.
