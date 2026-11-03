# NotebookLM Clone

A production-grade NotebookLM clone featuring hybrid RAG (HNSW + BM25), two-stage Celery chord ingestion, streaming citation verification, and a two-host podcast overview generator.

## Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15 (App Router, Tailwind CSS, Lucide Icons) |
| API Gateway | FastAPI + Uvicorn + Pydantic v2 |
| Database | ParadeDB PostgreSQL 16 (`pgvector` 0.8 + `pg_search` BM25) |
| Vector Search | HNSW (iterative scan, cosine distance) |
| Full-Text Search | ParadeDB BM25 with ICU tokenizer + native filter pushdown |
| Task Queue | Celery 5 + Redis 7 Streams |
| Object Storage | MinIO / AWS S3 (direct-to-storage presigned uploads) |
| Password Hashing | Argon2id (`argon2-cffi`) |
| Authentication | JWT (`python-jose`) with strict tenant boundary enforcement |
| OCR (GPU) | PaddleOCR / Tesseract fallback |
| Transcription | faster-whisper |
| Audio Mixing | FFmpeg (EBU R128 −16 LUFS) |

---

## Quick Start

```bash
# 1. Clone and enter the project
cd notebook-clone

# 2. Create your environment file
cp .env.example .env

# 3. Start the infrastructure
cd infra
docker compose up --build -d

# 4. Verify ParadeDB extensions
docker compose exec db psql -U postgres -d notebooklm -c \
  "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_search');"

# 5. Check API health
curl http://localhost:8000/health
curl http://localhost:8000/health/ready

# 6. Open the frontend
open http://localhost:3000
```

---

## Development Roadmap & Status

| Milestone | Scope & Deliverables | Status |
|---|---|---|
| **Day 1** | Monorepo skeleton, Docker Compose (ParadeDB, Redis 7, MinIO), workers | ✅ Complete |
| **Day 2** | SQLAlchemy 2.0 ORM models, Alembic migrations, Argon2id, JWT auth | ✅ Complete |
| **Day 3** | Notebook CRUD, S3 presigned upload/confirm, 3-panel workspace shell (`WorkspaceLayout.tsx`) + Upload Modal | ✅ Complete |
| **Day 4** | Rotation-safe PyMuPDF parser, Markdown table extractor, structure chunker, `PdfCanvas.tsx` | Next |
| **Day 5** | Contextualized embedding batcher, two-stage Celery chord, Redis Streams SSE progress bridge | Upcoming |
| **Week 2** | Hybrid RAG (HNSW + BM25 + RRF), Cross-Encoder reranker, verified streaming chat | Upcoming |
| **Week 3** | Multi-format ingestion (DOCX, PPTX, URL, YouTube, Whisper audio) + GPU OCR | Upcoming |
| **Week 4** | Studio artifacts (Executive Summary, Study Guide, FAQ, Timeline) + Two-Host Podcast | Upcoming |
| **Week 5** | Evaluation dataset (100+ QA), faith metrics, token-bucket rate limiter, red-teaming | Upcoming |

---

## Day 3 Features Implemented

### 1. Notebook CRUD Endpoints
- Strict tenant boundary: Every query checks `WHERE user_id = :authenticated_user_id`.
- Optimistic versioning: `notebook_version` increments on rename/update.
- Endpoints:
  - `GET /notebooks`: List all notebooks for authenticated user sorted by `updated_at DESC`.
  - `POST /notebooks`: Create new notebook (`{"title": "..."}`).
  - `GET /notebooks/{id}`: Fetch single notebook by UUID.
  - `PATCH /notebooks/{id}`: Rename notebook (`{"title": "..."}`) and increment `notebook_version`.
  - `DELETE /notebooks/{id}`: Delete notebook and cascade related sources, chunks, and conversations.

### 2. Direct S3 Presigned Upload Pipeline
- High-throughput direct-to-storage upload bypassing API worker starvation.
- Endpoints:
  - `POST /notebooks/{id}/sources/upload-url`:
    - Validates file size (up to 200MB limit).
    - Infers type (`pdf`, `docx`, `pptx`, `audio`, `image`, `url`, `text`).
    - Generates AWS SigV4 presigned `PUT` URL with partitioned key `uploads/{notebook_id}/{source_id}/{filename}`.
    - Creates source record with status `pending_upload`.
  - `POST /sources/{id}/confirm`:
    - Confirms direct S3 upload or external URL link.
    - Transitions source status from `pending_upload` to `queued`.
    - Dispatches Celery chord background ingestion task `orchestrate_source_ingestion`.
  - `GET /notebooks/{id}/sources`: List all sources within a notebook with processing units and status badges.
  - `GET /sources/{id}`: Get source details and status.
  - `DELETE /sources/{id}`: Remove source record, cascade chunks, and delete S3 object.
  - `GET /sources/{id}/view-url`: Generate short-lived presigned GET URL for viewing or streaming.

### 3. Next.js 3-Panel Workspace Shell (`WorkspaceLayout.tsx`)
- **Panel 1 (Left - Sources)**:
  - Header with source count badge (`Sources (X)`).
  - "+ Add Source" primary button triggering `UploadModal`.
  - "Select all" toggle and individual grounding checkboxes (controls which sources ground the RAG chat).
  - `SourceList` component with type-specific icons (PDF, Word, Audio, Web, Text), title, file size, status badges (`ready`, `queued`, `parsing`, `failed`), and delete action.
  - Collapsible to a compact icon sidebar for distraction-free reading.
- **Panel 2 (Center - Chat Workspace)**:
  - Status indicator displaying active grounded sources (`Grounded in X sources`).
  - Welcome state with starter synthesis prompts (*"Summarize the key arguments"*, *"What are the main findings?"*, *"Generate an FAQ"*).
  - Chat message stream ready for Day 9 streaming SSE responses.
  - Conversational input bar with send button.
- **Panel 3 (Right - Studio & Document Viewer)**:
  - Tabbed interface between **Studio** and **Source Viewer**.
  - **Studio Tab**:
    - Two-host Audio Overview podcast generator card.
    - Quick synthesis reducer triggers: *Study Guide*, *FAQ*, *Timeline*, *Briefing Doc*.
  - **Source Viewer Tab**:
    - Active source preview container prepared for Day 4 `react-pdf` / `PdfCanvas.tsx` canvas and bounding-box highlight overlays.
  - Collapsible to mini sidebar.
- **Header (`Header.tsx`)**:
  - Live editable notebook title with inline rename and version tracking.
  - Back navigation to the Notebooks dashboard.
  - Grounding summary badge and quick action buttons.
- **Upload Modal (`UploadModal.tsx`)**:
  - Drag-and-drop file dropzone with support for PDF, DOCX, PPTX, TXT, MD, CSV, Audio (MP3/WAV), Images.
  - Real-time progress bar tracking direct S3 PUT upload progress via `XMLHttpRequest` before calling `/confirm`.
  - Alternate tabs for Web Page / YouTube links and direct Paste Text notes.
- **Notebooks Dashboard (`/notebooks`)**:
  - Grid view of all user notebooks.
  - Fast creation modal, inline rename, and delete actions.

---

## How to Test

### 1. Automated Backend Tests (Pytest)

Run the full pytest suite (auth, security, notebook CRUD, direct S3 upload-url, confirm, and tenant isolation):

```bash
cd apps/api
pytest -v
```

Expected result:
```text
tests/test_auth.py ..........                                            [ 25%]
tests/test_notebooks.py ...........                                      [ 52%]
tests/test_security.py .........                                         [ 75%]
tests/test_sources.py ..........                                         [100%]
============================== 40 passed in ~3.8s ==============================
```

#### What the tests verify:
- **Notebook CRUD (`test_notebooks.py`)**:
  - Listing notebooks returns 200 with user's notebooks.
  - Creating a notebook generates UUID, title, version 1, timestamps.
  - Renaming increments `notebook_version` to 2.
  - Deleting removes the notebook and cascades.
  - **Tenant Isolation**: User B cannot view, modify, or delete User A's notebooks (returns 404).
- **Sources & Presigned S3 Upload (`test_sources.py`)**:
  - Generating upload URL returns valid AWS SigV4 signed URL and sets status `pending_upload`.
  - Files exceeding 200MB are rejected with HTTP 413.
  - Confirming upload transitions status from `pending_upload` to `queued` and enqueues Celery task.
  - Web URLs update source metadata and change type to `url` or `youtube`.
  - **Tenant Isolation**: User B cannot generate upload URLs, confirm, or delete User A's sources.
  - Presigned GET view URLs are generated with short-lived expiration.

---

### 2. Manual API Verification (cURL)

#### Step 1: Register and login to obtain a JWT token
```bash
# Register
TOKEN=$(curl -s -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "researcher@example.com", "password": "password123"}' \
  | jq -r .token)

echo "JWT: $TOKEN"
```

#### Step 2: Create a new notebook
```bash
NOTEBOOK_ID=$(curl -s -X POST http://localhost:8000/notebooks \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title": "Climate Science Review 2026"}' \
  | jq -r .id)

echo "Notebook ID: $NOTEBOOK_ID"
```

#### Step 3: Request a direct S3 presigned upload URL
```bash
UPLOAD_RES=$(curl -s -X POST http://localhost:8000/notebooks/$NOTEBOOK_ID/sources/upload-url \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"filename": "climate_report.pdf", "size": 1024, "mime_type": "application/pdf"}')

SOURCE_ID=$(echo $UPLOAD_RES | jq -r .source_id)
PUT_URL=$(echo $UPLOAD_RES | jq -r .put_url)

echo "Source ID: $SOURCE_ID"
echo "Presigned S3 PUT URL: $PUT_URL"
```

#### Step 4: Upload file directly to S3 / MinIO (bypassing API)
```bash
# Upload dummy or real PDF directly using presigned PUT URL
curl -X PUT "$PUT_URL" \
  -H "Content-Type: application/pdf" \
  --data-binary "Dummy PDF content for testing direct S3 upload"
```

#### Step 5: Confirm upload and queue ingestion
```bash
curl -s -X POST http://localhost:8000/sources/$SOURCE_ID/confirm \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{}'
```
Response:
```json
{"status": "queued"}
```

#### Step 6: List sources for notebook
```bash
curl -s -X GET http://localhost:8000/notebooks/$NOTEBOOK_ID/sources \
  -H "Authorization: Bearer $TOKEN" | jq .
```

#### Step 7: Rename notebook
```bash
curl -s -X PATCH http://localhost:8000/notebooks/$NOTEBOOK_ID \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title": "Global Climate Science Review 2026"}' | jq .
```

---

### 3. Frontend Verification (Next.js 15 App)

#### Build Check
```bash
cd apps/web
npm run build
```
Verify all static and dynamic routes compile cleanly (`/`, `/notebooks`, `/notebooks/[id]`, `/api/health`).

#### Interactive Browser Testing
```bash
# Start frontend dev server
npm run dev
```

1. Open [http://localhost:3000](http://localhost:3000) in your browser.
2. Click **"Launch Notebooks Dashboard"** or navigate to [http://localhost:3000/notebooks](http://localhost:3000/notebooks).
3. Click **"New Notebook"**, enter a title (e.g. *"Quantum Computing Notes"*), and click **Create**.
4. Click on the created notebook card to open the **3-Panel Main Workspace** (`/notebooks/[id]`):
   - **Left Panel (Sources)**: Click **"+ Add Source"** to launch `UploadModal`.
     - Drag and drop any `.pdf`, `.docx`, `.txt`, or `.mp3` file.
     - Observe the progress bar upload directly to S3/MinIO and confirm ingestion.
     - The source will appear in the source list with its type icon and status badge.
     - Test the source selection checkboxes and delete action.
     - Click the collapse icon to test left panel collapsing.
   - **Center Panel (Chat Workspace)**:
     - Check the top grounding counter (`Grounded in X of Y sources`).
     - Click any starter prompt card (*"Summarize the key arguments"*) or type a message in the input box and hit Enter.
   - **Right Panel (Studio & Document Viewer)**:
     - Toggle between **Studio** and **Source Viewer** tabs.
     - In Studio: view the Audio Overview card and quick study cards.
     - In Viewer: click on any source in the left panel to preview it in the viewer shell.
     - Click the collapse icon to test right panel collapsing.
   - **Header**:
     - Click the notebook title to test inline renaming and saving.
     - Click the back arrow (`<`) to return to the Notebooks dashboard.
