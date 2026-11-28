# Architecture Reference

This document details the internal engineering pipelines behind **NotebookLM Clone**, expanding on the overview in the root [README](../README.md).

## 1. Two-Stage Document Ingestion

Ingestion is orchestrated as a non-blocking Celery workflow partitioned across I/O workers (`ingest_io`) and OCR/ML workers (`ingest_ocr_gpu`), with live status progress published to clients over Server-Sent Events (`GET /sources/{id}/events`).

```mermaid
flowchart LR
    Upload["Presigned PUT -> MinIO S3"] --> Confirm["POST /sources/{id}/confirm"]
    Confirm --> Dispatch["ingest_io: parse_and_chunk"]
    Dispatch -->|"Text pages >= 50 chars"| Chunk["StructureAwareChunker"]
    Dispatch -->|"Low text density < 50 chars"| OCR["ingest_ocr_gpu: ocr_page_batch\nPaddleOCR -> pytesseract eng+hin"]
    OCR --> Chunk
    Chunk -->|"Parent & child chunks persisted"| EmbedChord["Celery Chord: embed_batch\nBAAI/bge-m3 1024-d"]
    EmbedChord --> Finalize["finalize_source_ingestion\nMapSummary (~400 tokens) + notebook_version++"]
```

- **Format Parsers** (`worker/ingestion/parsers/__init__.py`): Registered extractors include `PyMuPDFParser` (`.pdf`), `DocxParser` (`.docx`/`.doc`), `PptxParser` (`.pptx`/`.ppt` including slide notes), `TrafilaturaWebParser` (`url`/`.html`/`.htm`), `YouTubeTranscriptParser` (`youtube`), and `AudioParser` (`audio` via `faster-whisper` + `ffmpeg`). Plain-text extensions (`.txt`, `.md`, `.csv`, `.json`) are mapped to `source_type="text"` by the API (`app/services/source_service.py`) and fall back to text extraction in `ingestion_tasks.py`.
- **OCR Dispatch**: PDF pages with extracted character density below 50 characters are routed to `worker/tasks/ocr_tasks.py` (`PaddleOCR` with `pytesseract` `eng+hin` fallback).
- **SSRF-Safe URL Fetching**: Web sources use `app/core/ssrf_transport.py` / `worker/ingestion/ssrf_transport.py` with DNS resolution checks, private-network blocking, 15 MB response caps, 5s connect / 15s read timeouts, and max 3 redirects.

## 2. Structure-Aware Parent-Child Chunking

Implemented in `worker/ingestion/chunker.py` (`StructureAwareChunker`), chunking separates **retrieval precision** from **LLM reasoning context**:

- **Parent Chunks (`600–800` tokens)**: Consecutive parsed blocks sharing a `heading_path` are grouped into coherent parent sections with global sequential ordinals, preserving headings with their introductory paragraphs.
- **Child Chunks (`150–200` tokens)**: Each parent chunk is subdivided into smaller retrieval units with a `15%` sliding sentence overlap and clean verbatim `text` (used for ParadeDB BM25 lexical matching and exact quote verification).
- **Contextualized Embeddings**: Child chunks embed an enriched string,
  `[Document: {source_title} | Section: {section_path}] {text}`, and deduplicate via `sha256(f"{model_id}:{embedding_input}")`.
- **Locator Propagation**: Each child chunk retains normalized PDF bounding boxes (`[{"page": page, "rect": [x0, y0, x1, y1]}]`), character spans (`char_start`, `char_end`), or audio/video timestamps (`timestamp_start`, `timestamp_end`) for frontend navigation.

## 3. Hybrid Retrieval, RRF, and Caching

Query execution (`apps/api/app/services/chat_service.py` and `apps/api/app/rag/`) follows a multi-stage grounded pipeline:

1. **Query Intent & Rewriting**: Classifies query intent and resolves coreferences using recent conversation turns (`query_rewriter.py`).
2. **Versioned Cache Check**: `RedisQueryCache` checks `rag:qcache:{notebook_id}:{notebook_version}:{query_hash}`. Whenever a source completes ingestion or is deleted, `notebook_version` increments, invalidating stale notebook query caches in $O(1)$ without scanning keys.
3. **Parallel Hybrid Search**:
   - **Dense Vector Search**: `pgvector` HNSW cosine index (`VECTOR(1024)`, `m=16`, `ef_construction=64`) over `BAAI/bge-m3` embeddings computed via `aget_query_embedding_optional` under `torch.inference_mode()`.
   - **Sparse Lexical Search**: ParadeDB `pg_search` BM25 index with the `icu` tokenizer for multilingual exact-term and numeric precision.
4. **Reciprocal Rank Fusion (RRF)**: Combines dense and sparse candidate rankings without score-scale mismatch (`k=60` in eval/retrieval fusion).
5. **Cross-Encoder Reranking & Evidence Gate**: Scores top fused candidates (`cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` on CPU or `BAAI/bge-reranker-v2-m3` on GPU), enforces `RERANKER_MIN_SCORE` and coverage gates (`EvidenceEvaluator`), and returns a grounded refusal (`GROUNDED_REFUSAL_MESSAGE`) when evidence is insufficient rather than fabricating an answer.
6. **Parent Context Expansion**: Expands surviving child hits to their enclosing `ParentChunk` plus neighboring siblings under quarantined `<source_context>` XML tags (`PromptBuilder`).

## 4. Sentence-Level Citation Verification

Instead of trusting inline `[n]` markers blindly during streaming:

- `SentenceBuffer` buffers streamed LLM tokens into complete sentences across English and Devanagari (`।`) punctuation boundaries.
- `CitationVerifier` validates cited spans against retrieved chunk texts and parent contexts, attaching structured locator payloads (source ID, page number, normalized bounding boxes, character offsets, timestamps, and verified quote text) emitted as structured SSE events.
- In the Next.js workspace (`apps/web/components/viewer/`), clicking a `CitationBadge` routes to:
  - `PdfCanvas` + `HighlightLayer` for PDF page jump and bounding-box overlay.
  - `TextViewer` for character-span scroll and highlight.
  - `MediaViewer` for timestamp seek on audio/video transcripts.

## 5. Cached Map-Reduce Studio

To avoid exceeding LLM context windows when generating multi-document artifacts (`summary`, `faq`, `study_guide`, `timeline`):

- **Map Phase (Ingestion Finalizer)**: `worker/ingestion/summarizer.py` computes a Pydantic-validated `MapSummary` (~400 target tokens covering thesis, themes, entities, key points, and executive prose from up to 8,000 input excerpt tokens) and persists it in `sources.map_summary` (JSONB). If the LLM provider is unavailable, an extractive fallback builds the summary deterministically from actual chunks.
- **Reduce Phase (On-Demand Studio)**: `apps/api/app/studio/reducers.py` loads precomputed `map_summary` payloads for selected sources into XML-quarantined prompts, generating structured JSON artifacts with explicit `source_attributions` and fallback extraction if LLM JSON parsing fails.

## 6. Two-Host Podcast Pipeline and Synced Playback

Audio overviews (`kind="audio"`) combine structured dialogue scripting, concurrent TTS synthesis, loudness mastering, and frame-accurate frontend highlighting:

- **Script Generation** (`apps/api/app/studio/podcast.py`): Generates alternating turns between **Alex** (`host_1`) and **Maya** (`host_2`) calibrated around `140` words per minute, honoring custom durations and `<user_command_rules>` extracted either from Studio options or natural-language Chat-to-Audio commands (`app/rag/audio_command.py`).
- **Concurrent Synthesis** (`apps/api/app/studio/tts.py`): Synthesizes per-turn clips under `asyncio.Semaphore(5)` concurrency with per-turn retries across configured providers (`kokoro` ONNX, `edge`, `openai`, `nvidia`, or `mock`).
- **Mastering & Calibration** (`apps/api/app/studio/audio_mixer.py`): Standardizes clips to 44.1 kHz stereo PCM s16le WAV, applies 50 ms crossfades, guards against `> ±25%` duration drift, performs two-pass EBU R128 loudness normalization (`loudnorm=I=-16:TP=-1.5:LRA=11`), encodes 192 kbps MP3 (`libmp3lame`), updates a Redis EMA speaking-rate key (`tts:calibration:wpm:{provider}`), and records sample-accurate turn timestamps (`start_sec`, `end_sec`).
- **60fps Interactive Player** (`apps/web/hooks/useAudioSync.ts`, `apps/web/components/studio/PodcastPlayer.tsx`): Uses a `requestAnimationFrame` loop (`findActiveTurnIndex`) to highlight active dialogue turns in real time and supports click-to-seek navigation and variable playback speeds (`1.0x`, `1.25x`, `1.5x`, `2.0x`).
