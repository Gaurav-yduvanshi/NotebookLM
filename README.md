# NotebookLM Enterprise Clone

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-black?logo=next.js&logoColor=white)](https://nextjs.org/)
[![ParadeDB](https://img.shields.io/badge/ParadeDB-PostgreSQL_16-336791?logo=postgresql&logoColor=white)](https://www.paradedb.com/)
[![pgvector](https://img.shields.io/badge/pgvector-0.8-blue)](https://github.com/pgvector/pgvector)
[![Celery 5](https://img.shields.io/badge/Celery-5.4-37814A?logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Redis 7](https://img.shields.io/badge/Redis-7.2-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Tests](https://img.shields.io/badge/Tests-217%20Passed-brightgreen)](file:///home/gaurav/ml-workspace/NotebookLM/README.md)

A production-grade, open-source clone of **Google NotebookLM**. Features multi-format document and media ingestion (PDF, DOCX, PPTX, Web, YouTube transcripts, Audio recordings), socket-level SSRF protection with DNS pinning, two-stage Celery chord orchestration, hybrid retrieval (ParadeDB BM25 + pgvector HNSW fused via Reciprocal Rank Fusion), cross-encoder reranking, sentence-level streaming citation verification, second-level media playback locators, and a two-host podcast studio.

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
                                  └───────┬───────────────┬───────┘
                                          │               │
                     Direct Presigned S3  │               │ Redis Stream SSE
                     Uploads & Ingestion  │               │ Ingestion Progress
                                          ▼               ▼
                 ┌──────────────────────────────────────────────────┐
                 │                Celery Worker Fleet               │
                 │                                                  │
                 │   [ingest_io Queue]         [worker-ml Queue]    │
                 │   - PyMuPDF / Rotation      - PaddleOCR GPU      │
                 │   - python-docx Interleave  - faster-whisper INT8│
                 │   - python-pptx Slides      - OpenAI Fallback    │
                 │   - Trafilatura Web / SSRF  - Cross-Encoders     │
                 │   - YouTube Captions API                         │
                 │   - Two-Stage Chords                             │
                 └───────────────┬──────────────────┬───────────────┘
                                 │                  │
                 Relational Data │                  │ Dense Embeddings
                 & Full-Text FTS │                  │ & Cosine Scan
                                 ▼                  ▼
                 ┌──────────────────────────────────────────────────┐
                 │              ParadeDB PostgreSQL 16              │
                 │  - ParadeDB pg_search (BM25 + ICU Tokenizer)     │
                 │  - pgvector 0.8 (Iterative HNSW Indexing)        │
                 │  - Strict Tenant Boundary Enforcement            │
                 └──────────────────────────────────────────────────┘
```

---

## Technology Stack

| Layer | Technology | Purpose |
|---|---|---|
| **Frontend** | Next.js 15, Tailwind CSS, Lucide Icons | 3-panel workspace shell, document/media viewer, studio panel, citation highlights |
| **API Gateway** | FastAPI, Uvicorn, Pydantic v2 | High-throughput async REST API, SSE streaming, authentication, SSRF guardrail |
| **Relational & Search Engine** | ParadeDB PostgreSQL 16 | ACID transactions, native BM25 full-text search with boolean filter pushdown |
| **Vector Engine** | `pgvector` 0.8 | 1024-dimensional dense vector embeddings with relaxed-order HNSW scan |
| **Task Queue & Events** | Celery 5.4 + Redis 7 Streams | Resumable two-stage fan-out chords, live SSE ingestion progress bridge |
| **Object Storage** | MinIO / AWS S3 | Direct-to-storage presigned uploads, partitioned object layout |
| **Security & Auth** | Argon2id, JWT, Socket SSRF Transport | Cryptographic password hashing, tenant isolation, DNS-pinned SSRF defense |
| **Document Parsers** | PyMuPDF, pdfplumber, python-docx, python-pptx, trafilatura | Document normalization into visual bboxes, slide indices, and character spans |
| **Media & Audio Transcription** | `youtube-transcript-api`, `faster-whisper` (CTranslate2 INT8), OpenAI Whisper API | Automatic caption extraction, speech-to-text, and second-level timestamp locators |
| **Embedding & Reranker** | BAAI/bge-m3, BAAI/bge-reranker-v2-m3 | Multilingual dense representation and cross-encoder relevance scoring |
| **Audio Overview** | FFmpeg, asyncio.Semaphore | Two-host dialogue synthesis, -16 LUFS audio normalization |

---

## Implementation Roadmap & Status

| Phase | Milestone | Deliverables | Status |
|---|---|---|:---:|
| **Week 1** | **Day 1** | Monorepo skeleton, Docker Compose (ParadeDB, Redis 7, MinIO), worker setup | ✅ Complete |
| | **Day 2** | SQLAlchemy 2.0 ORM models, Alembic migrations, Argon2id, JWT auth | ✅ Complete |
| | **Day 3** | Notebook CRUD, direct S3 presigned upload/confirm, 3-panel workspace shell | ✅ Complete |
| | **Day 4** | Rotation-safe PyMuPDF parser, Markdown table extractor, structure chunker | ✅ Complete |
| | **Day 5** | Contextualized embedding batcher, two-stage Celery chord, Redis SSE bridge | ✅ Complete |
| **Week 2** | **Day 6** | Provider-agnostic `LLMGateway` (OpenAI, Cohere, Ollama) with cost tracking | ✅ Complete |
| | **Day 7** | Iterative HNSW vector search, ParadeDB BM25 query, Reciprocal Rank Fusion ($k=60$) | ✅ Complete |
| | **Day 8** | Cross-encoder reranking (`bge-reranker-v2-m3`), parent context preloading, XML builder | ✅ Complete |
| | **Day 9** | Streaming `POST /notebooks/{id}/chat` SSE with pre-allocated message IDs | ✅ Complete |
| | **Day 10** | Async sentence-level citation verifier (cosine + NLI) & PDF highlight layer | ✅ Complete |
| **Week 3** | **Day 11** | Unified parser framework and `python-docx` parser with character-span locators | ✅ Complete |
| | **Day 12** | `python-pptx` parser (slide locators) & hardened `trafilatura` web ingestion with socket SSRF | ✅ Complete |
| | **Day 13** | YouTube transcripts & `faster-whisper` audio transcription with timestamp locators | ✅ Complete |
| | **Day 14** | `ingest_ocr_gpu` worker queue with PaddleOCR/Tesseract low-density fallback | ✅ Complete |
| | **Day 15** | Multi-format frontend viewer supporting character-span text highlighting and media seeking | ⏳ Upcoming |
| **Week 4** | **Days 16–20** | Studio artifacts (Summary, FAQ, Study Guide, Timeline) & Two-Host Podcast Engine | ⏳ Upcoming |
| **Week 5** | **Days 21–25** | 100+ QA evaluation harness, token-bucket rate limiter, OpenTelemetry, container hardening | ⏳ Upcoming |

---

## Multi-Format Ingestion Matrix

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

| Source Type | Extensions / Inputs | Primary Locators | Parser Implementation | Key Features |
|---|---|---|---|---|
| **PDF** | `.pdf` | `page`, `bbox` (normalized $[0,1]$) | `PyMuPDFParser` + `pdfplumber` | Rotation-safe matrix coordinate transformation (`rect * page.rotation_matrix`), cross-page table merge into GFM |
| **DOCX** | `.docx`, `.doc` | `char_start`, `char_end` | `DocxParser` | XML `outlineLvl` heading tracking, interleaved body flow, dynamic table splitting, character spans |
| **PPTX** | `.pptx`, `.ppt` | `page` (slide #), `bbox`, `char_span` | `PptxParser` | Slide geometry normalization, table GFM conversion, speaker note extraction, hierarchical heading paths |
| **Web** | `http://`, `https://`, `.html` | `char_start`, `char_end` | `TrafilaturaWebParser` | Socket-level SSRF transport, DNS pinning, boilerplate stripping, GFM table conversion, canonical spans |
| **YouTube** | URLs (`watch`, `youtu.be`, `shorts`, IDs) | `timestamp_start`, `timestamp_end` | `YouTubeTranscriptParser` | `youtube-transcript-api` dual mode, auto-caption fallback, ~30–60s sentence aggregation, second-level timestamps |
| **Audio** | `.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, `.aac` | `timestamp_start`, `timestamp_end` | `AudioParser` | Local INT8 `faster-whisper` singleton caching, OpenAI Whisper API fallback toggle, speech pause splitting |

---

## Core Technical Invariants & Capabilities

### 1. YouTube & Audio Transcription Fleet
- **YouTube Ingestion (`worker/ingestion/parsers/youtube.py`)**:
  - URL Regex extractor resolving standard watch URLs, `youtu.be`, embeds, shorts, live streams, and 11-char IDs.
  - Compatible with modern `youtube-transcript-api>=1.0` (`YouTubeTranscriptApi().fetch(...)` / `.list(...)`) and legacy `get_transcript()`.
  - Multi-tier language resolution: human-authored English -> auto-generated English -> any available language.
  - Groups granular caption fragments (1–5s) into coherent paragraph blocks (~30–60s) guided by sentence punctuation (`.`, `!`, `?`) and pause thresholds.
- **Audio Transcription (`worker/ingestion/parsers/audio.py`)**:
  - Local speech recognition powered by `faster-whisper` (CTranslate2 INT8 CPU/CUDA) with lazy singleton model caching.
  - Cloud OpenAI Whisper API (`whisper-1`) fallback toggle (`WHISPER_CLOUD_FALLBACK=true` or `cloud_fallback=True` argument) via `httpx` multipart requests with `response_format="verbose_json"` and `timestamp_granularities=["segment"]`.
  - Automatic graceful failover to cloud transcription if local inference fails and `OPENAI_API_KEY` is present.
- **Second-Level Timestamp Locators**:
  - Structure-aware chunker aggregates `time_span` across constitutive blocks:
    $$\text{timestamp\_start} = \min(\{t_{\text{start}}\}), \quad \text{timestamp\_end} = \max(\{t_{\text{end}}\})$$
  - Persisted directly to `child_chunks` table for direct seek-to-timestamp player navigation upon citation click.

### 2. Socket-Level SSRF Protection Transport (`apps/api/app/core/ssrf_transport.py`)
- Outbound scraping protection enforcing DNS resolution before socket creation.
- Blocks RFC 1918, RFC 1122 loopback, RFC 3927 link-local/cloud metadata (`169.254.169.254`, `fd00:ec2::254`), RFC 6598 CGNAT, and IPv4-mapped IPv6 (`::ffff:0:0/96`).
- Socket-level DNS pinning connects directly to verified IP while preserving TLS SNI and HTTP `Host` headers.
- Re-evaluates URLs and resolved IPs on every redirect hop (max 3 hops) with a 15 MB streaming payload cap.

### 3. Structure-Aware Parent-Child Chunker (`worker/ingestion/chunker.py`)
- **Parent Chunks (600–800 tokens)**: Groups blocks sharing the same `heading_path` to preserve complete contextual sections for the LLM synthesis prompt.
- **Child Chunks (150–200 tokens)**: Subdivides parent chunks with a 15% sliding sentence overlap for high-precision dense vector indexing and BM25 scoring.
- **Clean Text vs. Contextualized Embeddings**:
  - `child_chunks.text`: Pure, unprefixed text ensuring clean BM25 scoring and exact citation quotes.
  - `child_chunks.section_path`: Stored separately (`"Chapter 1 > Section 2"`).
  - `embedding_input`: Contextualized prefix prepended only during vector generation:  
    `f"[Document: {source_title} | Section: {section_path}] {child_text}"`.

### 4. Hybrid Retrieval & Reranker Pipeline
- **ParadeDB BM25**: Native PostgreSQL `pg_search` engine with ICU multilingual tokenizer and boolean filter pushdown (`WHERE notebook_id = :id AND source_id IN (...)`).
- **pgvector HNSW**: Filtered iterative vector search (`SET LOCAL hnsw.iterative_scan = 'relaxed_order'`) searching 1024-dimensional BAAI/bge-m3 embeddings.
- **Reciprocal Rank Fusion (RRF)**: Combines top-30 BM25 and top-30 vector results ($k=60$):
  $$RRF(d) = \sum_{m \in \{bm25, vector\}} \frac{1}{k + rank_m(d)}$$
- **Cross-Encoder Reranking**: BAAI/bge-reranker-v2-m3 scores candidates; filters chunks below calibrated threshold ($< 0.25$) to trigger grounded refusals when evidence is insufficient.
- **Parent Deduplication**: Maps top 8 child chunks to distinct parent chunks, preloading sibling child chunks for sub-alignment citation verification.

### 5. Sentence-Level Streaming Citation Verifier
- **Pre-Allocated Message IDs**: `POST /notebooks/{id}/chat` emits `stream_start` with pre-allocated UUID for resumability.
- **Sentence Buffer**: Buffers streamed tokens into complete grammatical sentences before emitting to client.
- **Two-Tier Verification**: Verifies claims against candidate child chunks using cosine similarity ($\ge 0.72$) and NLI entailment scoring ($\ge 0.65$), attaching interactive `[n]` citation badges with bounding boxes, character spans, or audio timestamps.

---

## Quick Start

### 1. Prerequisites
- Docker & Docker Compose v2+
- Python 3.12+
- Node.js 20+ & pnpm (for frontend development)

### 2. Environment Configuration
```bash
cd notebook-clone
cp .env.example .env
```

### 3. Launch Services (Single Command for CPU or GPU)

All commands are run from the project root directory (`notebook-clone/`).

#### Option A: Run on CPU (Default)
Starts the stack using the lightweight CPU-based ML worker:
```bash
docker compose up -d
# Or: make up-cpu
```

#### Option B: Run on NVIDIA GPU
Starts the stack with NVIDIA CUDA acceleration enabled for `worker-ml` (PaddleOCR, faster-whisper):
```bash
docker compose -f docker-compose.gpu.yml up -d
# Or: make up-gpu
```

> **Note:**
> - Initial container startup will automatically build missing images.
> - To rebuild images after changing dependencies, run `make build` or `make build-gpu`.
> - Source code directories (`worker/`, `apps/api/`) are volume-mounted with hot-reload, so code changes take effect immediately without rebuilding.
> - Downloaded model weights (SentenceTransformers, faster-whisper, PaddleOCR) are automatically cached in persistent Docker volumes (`hf_cache`, `paddle_cache`).
> - Both commands use the exact same service names and volumes. To stop the stack, simply run:
> ```bash
> docker compose down
> # Or: make down
> ```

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

The project includes **217 comprehensive automated tests** across the API Gateway and Worker fleets.

### 1. Run All Tests (217 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests apps/api/tests -v
```

### 2. Run Worker Ingestion Tests (73 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests -v
```

Tests verify:
- YouTube transcript fetching, snippet aggregation, and fallback (`test_youtube_parser.py`)
- Audio transcription via `faster-whisper` and OpenAI Whisper API fallback (`test_audio_parser.py`)
- Second-level timestamp propagation in structure-aware chunker (`test_chunker.py`)
- Rotation-safe PDF parsing and table extraction (`test_pdf_parser.py`, `test_table_extractor.py`)
- DOCX sequential body traversal and character spans (`test_docx_parser.py`)
- PPTX visual order, slide locators, GFM tables, and speaker notes (`test_pptx_parser.py`)
- Trafilatura web parsing, metadata extraction, and SSRF blocking (`test_url_parser.py`)
- Parser framework registration across type, extension, and MIME (`test_parser_framework.py`)
- Resumable two-stage Celery chord execution and Redis scratch keys (`test_ingestion_chord.py`)
- Embedding batcher, cache hits, and deterministic vectors (`test_embedder.py`)
- Redis Streams progress events (`test_events.py`)

### 3. Run API Gateway Tests (144 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest apps/api/tests -v
```

Tests verify:
- Argon2id password hashing, JWT authentication, and token expiry (`test_auth.py`, `test_security.py`)
- Notebook CRUD and optimistic concurrency versioning (`test_notebooks.py`)
- Presigned S3 direct upload URLs, confirmation, and quotas (`test_sources.py`)
- Socket-level SSRF transport, private IP blocking, DNS pinning, and size caps (`test_ssrf_transport.py`)
- Hybrid RAG retrieval (HNSW + BM25 + RRF) and cross-encoder reranking (`test_retrieval.py`, `test_reranker.py`)
- Streaming SSE chat, XML-delimited prompts, and citation verification (`test_chat_sse.py`, `test_citation_verifier.py`)

---

## Interactive Verification & CLI Demos

### 1. YouTube Caption Extraction Demo
```bash
cd notebook-clone
.venv/bin/python -c "
from worker.ingestion import get_parser_for_source_type
from unittest.mock import MagicMock, patch

parser = get_parser_for_source_type('youtube')
mock_fetched = MagicMock()
mock_fetched.to_raw_data.return_value = [
    {'text': 'Welcome to the deep learning tutorial.', 'start': 0.0, 'duration': 4.5},
    {'text': 'Today we explore self-attention in transformers.', 'start': 4.5, 'duration': 5.5},
]
with patch('worker.ingestion.parsers.youtube.YouTubeTranscriptApi') as mock_api:
    mock_api.return_value.fetch.return_value = mock_fetched
    blocks = parser.parse('https://www.youtube.com/watch?v=dQw4w9WgXcQ', source_title='Transformer Lecture')
    print(f'Parsed {len(blocks)} block(s):')
    for b in blocks:
        print(f'  time_span={b.time_span} text={b.text!r}')
"
```

### 2. Audio Transcription Demo (Local & Cloud Fallback)
```bash
cd notebook-clone
.venv/bin/python -c "
from worker.ingestion import get_parser_for_source_type
from unittest.mock import MagicMock, patch
import io

parser = get_parser_for_source_type('audio')
seg = MagicMock(start=0.0, end=4.2, text='Transcribed audio segment.')
mock_model = MagicMock()
mock_model.transcribe.return_value = ([seg], MagicMock())

with patch('worker.ingestion.parsers.audio.get_cached_whisper_model', return_value=mock_model):
    blocks = parser.parse(io.BytesIO(b'audio-bytes'), source_title='Recorded Meeting')
    print(f'Parsed {len(blocks)} block(s):')
    for b in blocks:
        print(f'  time_span={b.time_span} text={b.text!r}')
"
```

### 3. Socket-Level SSRF Protection Demo
```bash
cd notebook-clone
PYTHONPATH=. .venv/bin/python -c "
from app.core.ssrf_transport import safe_fetch_url, SSRFProtectionError
for url in ['http://127.0.0.1:8000', 'http://169.254.169.254/latest/meta-data/', 'http://localhost']:
    try:
        safe_fetch_url(url)
    except SSRFProtectionError as exc:
        print(f'[BLOCKED] {url} -> {exc}')
"
```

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
| `GET` | `/notebooks/{id}/sources` | List all sources with processing units and status badges | Bearer |
| `GET` | `/sources/{id}` | Get processing progress and unit counters | Bearer |
| `DELETE` | `/sources/{id}` | Remove source, delete S3 object, cascade chunks | Bearer |
| `GET` | `/sources/{id}/events` | Resumable Redis Stream SSE progress stream (`Last-Event-ID`) | Bearer |
| `GET` | `/sources/{id}/view-url` | Generate short-lived presigned GET URL for source viewing | Bearer |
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
