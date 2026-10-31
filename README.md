# NotebookLM Clone

A production-grade NotebookLM clone featuring hybrid RAG (HNSW + BM25), two-stage Celery chord ingestion, streaming citation verification, and a two-host podcast overview generator.

## Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15 (App Router) |
| API Gateway | FastAPI + Uvicorn |
| Database | ParadeDB PostgreSQL 16 (`pgvector` 0.8 + `pg_search` BM25) |
| Vector Search | HNSW (iterative scan, cosine distance) |
| Full-Text Search | ParadeDB BM25 with ICU tokenizer + native filter pushdown |
| Task Queue | Celery 5 + Redis 7 Streams |
| Object Storage | MinIO (S3-compatible) |
| OCR (GPU) | PaddleOCR / Tesseract fallback |
| Transcription | faster-whisper |
| Audio Mixing | FFmpeg (EBU R128 −16 LUFS) |

## Quick Start

```bash
# 1. Clone and enter the project
cd notebook-clone

# 2. Create your environment file
cp .env.example .env
# Edit .env — at minimum set OPENAI_API_KEY or COHERE_API_KEY for Week 2+

# 3. Start the full stack
cd infra
docker compose up --build

# 4. Verify extensions loaded in ParadeDB
docker compose exec db psql -U postgres -d notebooklm -c \
  "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_search');"

# 5. Check API health
curl http://localhost:8000/health
curl http://localhost:8000/health/ready

# 6. Open the frontend
open http://localhost:3000

# 7. MinIO console
open http://localhost:9001  # minioadmin / minioadmin123
```

## Development Roadmap

| Week | Theme | Gate |
|---|---|---|
| **Week 1** | Foundation: infrastructure, DB models, auth, 3-panel UI, PDF ingestion | 50-page PDF uploads, renders, and indexes |
| **Week 2** | Hybrid RAG: HNSW + BM25 + RRF + reranking + streaming chat | Citation click → bounding box highlight |
| **Week 3** | Multi-format: DOCX, PPTX, URL, YouTube, audio, GPU OCR fleet | All 8 format types index and cite correctly |
| **Week 4** | Studio: map-reduce artifacts + two-host podcast generator | Audio overview plays with synced transcript |
| **Week 5** | Eval, security hardening, production CI | ≥85% faithfulness, zero cross-tenant leaks |

## Monorepo Structure

```
notebook-clone/
├── apps/
│   ├── web/          # Next.js 15 App Router
│   └── api/          # FastAPI gateway
├── worker/           # Celery worker tasks + ingestion pipelines
├── eval/             # 100+ QA evaluation dataset + metrics
├── infra/
│   ├── docker/       # All Dockerfiles + postgres-init script
│   └── docker-compose.yml
├── .env.example
└── README.md
```

## Day 1 Verification

After `docker compose up`:

```bash
# Extension verification (Gate 1 prerequisite)
docker compose exec db psql -U postgres -d notebooklm -c \
  "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_search');"

# Expected output:
#  extname  | extversion
# ----------+------------
#  vector   | 0.8.0
#  pg_search | ...
```
