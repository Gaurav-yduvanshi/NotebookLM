# Day 14: OCR worker and low-text PDF fallback

## Implementation

The `ingest_ocr_gpu` queue was already declared and routed to `worker-ml` in
`worker/celery_app.py`; both worker-ml Docker images already install PaddleOCR
and Tesseract and start a worker listening to that queue. The previously
placeholder OCR task now loads rendered pages from the scratch bucket, runs
PaddleOCR, falls back to Tesseract when PaddleOCR fails or returns no text, and
writes normalized page blocks to a dedicated Redis scratch key.
The Docker dependencies constrain PaddleOCR/PaddlePaddle to the 2.x APIs used
by the worker.

Stage 1 now checks each PDF page's extracted text length. Pages with fewer than
50 characters are rendered and sent to `ingest_ocr_gpu`; recognized blocks are
merged into the batch while pages with sufficient native text continue through
the existing PyMuPDF path. Tables are retained, and character spans are
recomputed after OCR blocks are merged.

The changes are kept separable for commits:

- **OCR worker:** `worker/tasks/ocr_tasks.py` and
  `worker/tests/test_ocr_tasks.py`, plus the compatible PaddleOCR 2.x bounds in
  both worker-ml Dockerfiles
- **Stage 1 fallback:** `worker/tasks/ingestion_tasks.py` and
  `worker/tests/test_ingestion_chord.py`
- **Progress notes:** `worked.md` and the Day 14 row in `README.md`

Commit each feature independently, in this order:

```bash
git add worker/tasks/ocr_tasks.py worker/tests/test_ocr_tasks.py \
  infra/docker/Dockerfile.worker-ml infra/docker/Dockerfile.worker-ml.cpu
git commit -m "Implement OCR worker on ML queue"

git add worker/tasks/ingestion_tasks.py worker/tests/test_ingestion_chord.py
git commit -m "Route low-text PDF pages to OCR"

git add worked.md README.md
git commit -m "Document Day 14 OCR implementation"
```

## Tests

Run the focused unit tests from the repository root:

```bash
cd notebook-clone
./.venv/bin/pytest worker/tests/test_ocr_tasks.py worker/tests/test_ingestion_chord.py -q
```

For an end-to-end smoke test, start the local stack and upload a scanned,
image-only PDF and a text-based PDF:

```bash
docker compose up --build -d
docker compose exec worker-ml celery -A worker.celery_app inspect active_queues
docker compose logs -f worker-io worker-ml
```

Verify that `worker-ml` consumes `ingest_ocr_gpu`, the scanned PDF's page text
appears in the completed source, and the text-based PDF is extracted without an
OCR dispatch. The first PaddleOCR run may download model weights; use the GPU
Compose override when validating GPU execution.

# RAG retrieval, reranking, and generation

## Diagnosis and changes

The API previously generated deterministic pseudo-vectors when its embedding
model was unavailable, then searched rows labeled as `BAAI/bge-m3`. Those vectors
were not comparable to the stored embeddings. The API image also omitted
`sentence-transformers`, so its local cross-encoder could not load; its heuristic
fallback score was then compared with a cross-encoder confidence threshold.

The API runtime now installs `sentence-transformers` with CPU PyTorch by default.
Real query embeddings are used when available; if embedding inference fails, the
chat path explicitly falls back to filtered ParadeDB BM25 rather than querying
pgvector with fabricated vectors. Worker ingestion likewise refuses to store
synthetic embeddings under the production model ID.

Reranker loading is lazy and process-cached, configurable for device, model,
offline mode, batch size, max length, and threshold. The lexical fallback is
ranked independently, and evidence evaluation uses lexical support rather than
the cross-encoder threshold. Overview/summarization requests retrieve
representative, notebook- and source-filtered chunks across pages. Hybrid
retrieval continues to use vector/BM25 rank fusion and preserves citation
metadata. Query-stage logs record retrieval counts, reranker/evidence decisions,
context size, LLM invocation/latency/usage, citations, and final status without
logging document text.

The cross-encoder and embedding weights are not baked into the API image. They
are loaded lazily into the persistent Hugging Face cache (`hf_cache`); the first
online query may download them. For offline deployments, populate that cache
before enabling `RERANKER_LOCAL_FILES_ONLY=true`. If the reranker weights cannot
be loaded, the API logs the failure and continues with the lexical fallback.

## Tests and deployment checks

Run all API and worker tests:

```bash
cd notebook-clone
./.venv/bin/pytest -q apps/api/tests worker/tests
```

Build the API image and confirm its runtime dependencies:

```bash
docker compose build api
docker compose run --rm --no-deps --entrypoint python api -c \
  'import sentence_transformers, torch; print(sentence_transformers.__version__, torch.__version__)'
```

To smoke-test a cached local reranker without triggering a model download:

```bash
docker compose run --rm --no-deps -e RERANKER_LOCAL_FILES_ONLY=true \
  --entrypoint python api -c \
  'import asyncio; from app.rag.reranker import LocalCrossEncoderBackend; b=LocalCrossEncoderBackend(local_files_only=True); print(b.active_backend_name, asyncio.run(b.score_pairs("Explain BFS", ["BFS explores graph nodes."])))'
```

The full API and worker suites pass in the development environment. The API image
build and package import were verified. This environment did not have
`BAAI/bge-reranker-v2-m3` weights cached and could not reach Hugging Face, so the
offline smoke test exercised and confirmed the lexical fallback; actual
cross-encoder weight loading and live-provider generation remain deployment
checks.

## Runtime log follow-up

The `make logs` output exposed three additional runtime issues:

- Empty extraction batches passed a nested list to the ingestion finalizer, so
  `sum(batch_counts)` raised `TypeError`. The empty path now sends an empty list,
  and a regression test covers it.
- The BM25 query used `paradedb.parse` for raw natural-language text, which
  generated parser errors for ordinary questions. It now uses `paradedb.match`
  against the indexed `text` field. Source filtering explicitly casts the
  `term_set` field argument to resolve ParadeDB's overloaded function.
- PaddleOCR import failed because the minimal worker image lacked `setuptools`.
  Both CPU and GPU ML worker images now install it; Tesseract remains the
  fallback if PaddleOCR itself fails.

Validate these fixes with:

```bash
cd notebook-clone
./.venv/bin/pytest -q apps/api/tests/test_retrieval.py \
  worker/tests/test_ingestion_chord.py worker/tests/test_ocr_tasks.py
docker compose up -d --build --no-deps api worker-io worker-ml
docker compose logs --since=2m api worker-io worker-ml
```

After rebuilding the active CPU stack, all three services reported healthy,
`setuptools` and the PaddleOCR package imported successfully, the live BM25
expression resolved against ParadeDB, and the API/worker suite passed 238 tests.
No new error/traceback entries appeared in the restarted API or worker logs.
