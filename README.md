# NotebookLM Enterprise Clone

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-black?logo=next.js&logoColor=white)](https://nextjs.org/)
[![ParadeDB](https://img.shields.io/badge/ParadeDB-PostgreSQL_16-336791?logo=postgresql&logoColor=white)](https://www.paradedb.com/)
[![pgvector](https://img.shields.io/badge/pgvector-0.8-blue)](https://github.com/pgvector/pgvector)
[![Celery 5](https://img.shields.io/badge/Celery-5.4-37814A?logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Redis 7](https://img.shields.io/badge/Redis-7.2-DC382D?logo=redis&logoColor=white)](https://redis.io/)
[![Tests](https://img.shields.io/badge/Tests-202%20Passed-brightgreen)](file:///home/gaurav/ml-workspace/NotebookLM/README.md)

A production-grade, open-source clone of **Google NotebookLM**. Features multi-format document ingestion (PDF, DOCX, PPTX, Web), socket-level SSRF protection with DNS pinning, two-stage Celery chord orchestration, hybrid retrieval (ParadeDB BM25 + pgvector HNSW fused via Reciprocal Rank Fusion), cross-encoder reranking, sentence-level streaming citation verification, and a two-host podcast studio.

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
                 │   - python-docx Interleave  - Whisper Audio      │
                 │   - python-pptx Slides      - Cross-Encoders     │
                 │   - Trafilatura Web / SSRF                       │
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
| **Frontend** | Next.js 15, Tailwind CSS, Lucide Icons | 3-panel workspace shell, document viewer, studio panel, citation highlights |
| **API Gateway** | FastAPI, Uvicorn, Pydantic v2 | High-throughput async REST API, SSE streaming, authentication, SSRF guardrail |
| **Relational & Search Engine** | ParadeDB PostgreSQL 16 | ACID transactions, native BM25 full-text search with boolean filter pushdown |
| **Vector Engine** | `pgvector` 0.8 | 1024-dimensional dense vector embeddings with relaxed-order HNSW scan |
| **Task Queue & Events** | Celery 5.4 + Redis 7 Streams | Resumable two-stage fan-out chords, live SSE ingestion progress bridge |
| **Object Storage** | MinIO / AWS S3 | Direct-to-storage presigned uploads, partitioned object layout |
| **Security & Auth** | Argon2id, JWT, Socket SSRF Transport | Cryptographic password hashing, tenant isolation, DNS-pinned SSRF defense |
| **Parsers** | PyMuPDF, pdfplumber, python-docx, python-pptx, trafilatura | Format-agnostic normalization into visual bboxes and character spans |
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
| | **Day 13** | YouTube transcripts & `faster-whisper` audio transcription with timestamp locators | 🔄 Next |
| | **Day 14** | `ingest_ocr_gpu` worker queue with PaddleOCR/Tesseract low-density fallback | ⏳ Upcoming |
| | **Day 15** | Multi-format frontend viewer supporting character-span text highlighting | ⏳ Upcoming |
| **Week 4** | **Days 16–20** | Studio artifacts (Summary, FAQ, Study Guide, Timeline) & Two-Host Podcast Engine | ⏳ Upcoming |
| **Week 5** | **Days 21–25** | 100+ QA evaluation harness, token-bucket rate limiter, OpenTelemetry, container hardening | ⏳ Upcoming |

---

## Core Technical Invariants & Capabilities

### 1. Multi-Format Ingestion Fleet
Every document parser emits unified `Block` objects guaranteeing lossless citation grounding across heterogeneous media:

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

- **PDF (`worker/ingestion/parsers/pdf.py`)**: Rotation-safe visual coordinate transformation (`rect * page.rotation_matrix`) normalized to $[0.0, 1.0]$. Extracts cross-page tables using `pdfplumber` and serializes to GitHub-Flavored Markdown (GFM).
- **DOCX (`worker/ingestion/parsers/docx.py`)**: Interleaved `doc.element.body` traversal preserving visual document sequence. Word XML `outlineLvl` heading tracking, list item detection, dynamic GFM table splitting, and monotonic character spans satisfying `canonical_text[start:end] == block.text`.
- **PPTX (`worker/ingestion/parsers/pptx.py`)**: Visual top-to-bottom reading order. Primary locator is the 1-indexed slide number (`page=slide_idx`). Computes normalized bounding boxes relative to slide dimensions (`prs.slide_width`, `prs.slide_height`). Formats slide tables into GFM, preserves indented bullet lists, extracts speaker notes, and emits monotonic character spans.
- **Web / HTML (`worker/ingestion/parsers/url.py`)**: High-precision content extraction using `trafilatura` while stripping boilerplate, navigation, and ads. Structured markdown conversion, hierarchical heading stacks, and monotonic character spans.

### 2. Socket-Level SSRF Protection Transport (`apps/api/app/core/ssrf_transport.py`)
Protects outbound scraping requests against Server-Side Request Forgery and DNS rebinding (TOCTOU):
- **DNS Resolution & Verification**: Resolves domain names to IP addresses prior to TCP socket establishment. Validates every candidate address against:
  - RFC 1918 Private IPv4 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`)
  - RFC 1122 Loopback (`127.0.0.0/8`, `0.0.0.0/8`)
  - RFC 3927 Link-Local / Cloud Metadata (`169.254.169.254`, `169.254.170.2`, `fd00:ec2::254`)
  - RFC 6598 Carrier-Grade NAT (`100.64.0.0/10`)
  - RFC 4291 & RFC 4193 IPv6 (`::1`, `fe80::/10`, `fc00::/7`, `ff00::/8`)
  - IPv4-Mapped IPv6 (`::ffff:0:0/96` unwrapped and checked against IPv4 rules)
  - Forbidden Hostnames & TLDs (`localhost`, `metadata.google.internal`, `.local`, `.internal`, `.lan`, `.onion`)
- **Socket-Level DNS Pinning**: Connects directly to the verified IP at the socket layer (`connect_tcp`) via custom `httpcore` network backends (`SSRFSafeSyncNetworkBackend` and `SSRFSafeAsyncNetworkBackend`). TLS SNI (`server_hostname`) and HTTP `Host` headers are strictly preserved.
- **Safe Redirect Chains**: Re-evaluates target URL, scheme, and resolved IP on every redirect hop (max 3 hops).
- **Streaming Response Size Cap**: Inspects `Content-Length` headers upfront and streams payloads through an active byte counter, terminating immediately if the stream exceeds 15 MB.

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
- **Two-Tier Verification**: Verifies claims against candidate child chunks using cosine similarity ($\ge 0.72$) and NLI entailment scoring ($\ge 0.65$), attaching interactive `[n]` citation badges with bounding boxes or character spans.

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

### 3. Launch Infrastructure Services
```bash
cd infra
docker compose up --build -d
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

The project includes 202 comprehensive automated tests across the API Gateway and Worker fleets.

### 1. Run Worker Tests (58 tests)
```bash
cd notebook-clone
FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests -v
```

Tests verify:
- Rotation-safe PDF parsing and table extraction (`test_pdf_parser.py`, `test_table_extractor.py`)
- DOCX sequential body traversal and character spans (`test_docx_parser.py`)
- PPTX visual order, slide locators, GFM tables, and speaker notes (`test_pptx_parser.py`)
- Trafilatura web parsing, metadata extraction, and SSRF blocking (`test_url_parser.py`)
- Parser framework registration across type, extension, and MIME (`test_parser_framework.py`)
- Structure-aware parent-child chunking and locator propagation (`test_chunker.py`)
- Resumable two-stage Celery chord execution and Redis scratch keys (`test_ingestion_chord.py`)
- Embedding batcher, cache hits, and deterministic vectors (`test_embedder.py`)
- Redis Streams progress events (`test_events.py`)

### 2. Run API Gateway Tests (144 tests)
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

## Manual Verification & CLI Demos

### 1. Socket-Level SSRF Protection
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

### 2. PPTX Parsing & Slide Locators
```bash
cd notebook-clone
PYTHONPATH=. .venv/bin/python -c "
import io, pptx
prs = pptx.Presentation()
s = prs.slides.add_slide(prs.slide_layouts[0])
s.shapes.title.text = 'Architecture'
bio = io.BytesIO(); prs.save(bio); bio.seek(0)
from worker.ingestion import get_parser_for_source_type
blocks = get_parser_for_source_type('pptx').parse(bio)
print(f'Parsed {len(blocks)} blocks: Slide={blocks[0].page} BBox={blocks[0].bbox}')
"
```

### 3. Trafilatura Web Scraping
```bash
cd notebook-clone
PYTHONPATH=. .venv/bin/python -c "
from worker.ingestion import get_parser_for_source_type
html = '<html><article><h1>NotebookLM</h1><p>Hybrid RAG engine.</p></article></html>'
blocks = get_parser_for_source_type('url').parse(html)
print(f'Parsed {len(blocks)} blocks: text={blocks[0].text!r} span={blocks[0].char_span}')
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
