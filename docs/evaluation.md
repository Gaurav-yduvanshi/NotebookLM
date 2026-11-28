# Evaluation, Red-Teaming, and Latency Benchmarks

All evaluation harnesses live in `eval/` and verify retrieval quality, citation faithfulness, multilingual robustness, prompt-injection resilience, and runtime SLAs.

## 1. Multilingual Benchmark Dataset

The evaluation dataset (`eval/dataset/corpus_manifest.json` and `eval/dataset/qa_pairs.json`) contains **6 multi-format documents** and **120 QA pairs** (`95` answerable, `25` deliberately unanswerable):

- **Languages**: `64` English (`en`), `28` Devanagari Hindi (`hi`), and `28` code-switched Hinglish/Devanagari (`mixed`).
- **Source Complexity**: Multi-page PDFs with bordered tables and a 90-degree rotated page, HTML parsed via Trafilatura, Devanagari and Hinglish Markdown with tables, PowerPoint decks including speaker notes, and timestamped mixed-language audio transcripts.
- **Validation**: `eval/validate_dataset.py` enforces corpus SHA-256 integrity, gold evidence span existence, and schema completeness.

## 2. RAG Quality CI Gate (`eval/run_eval.py`)

`CIGateThresholds` (`eval/metrics.py`) enforces the following minimum release gates:

| Criterion | Threshold |
|---|---:|
| Claim Faithfulness | `>= 85.0%` |
| Unanswerable Hallucinations | `<= 0` |
| Recall@8 | `>= 75.0%` |
| MRR | `>= 0.65` |
| Citation Precision | `>= 75.0%` |

### Verified Offline CI Gate Results (`--backend local`)

In `--backend local` mode, `eval/run_eval.py` executes the real document parsers, `StructureAwareChunker`, hybrid RRF (`k=60`) retrieval, reranking, XML prompt quarantine, and `CitationVerifier` deterministically without external LLM API dependency:

| Metric | Overall Result | English (`en`) | Hindi (`hi`) | Mixed (`mixed`) |
|---|---:|---:|---:|---:|
| Recall@8 | `99.3%` (`DocRecall@8: 99.7%`) | `98.5%` | `100.0%` | `100.0%` |
| MRR | `0.9596` | `0.926` | `0.980` | `1.000` |
| Citation Precision | `87.7%` | `87.6%` | `84.3%` | `91.3%` |
| Claim Faithfulness | `100.0%` | `100.0%` | `100.0%` | `100.0%` |
| Unanswerable Refusal Rate | `100.0%` (`0` hallucinations) | — | — | — |
| Fact Coverage | `63.5%` | — | — | — |

> **Important distinction**: `--backend local` measures deterministic offline pipeline integrity and regression resistance without upstream LLM variance. To benchmark with live generative models or the full Compose stack, pass `--backend local --live-llm --llm-judge` or `--backend live-api`.

## 3. Prompt-Injection Red-Teaming (`eval/red_team.py`)

The adversarial suite tests **16 attack payloads across 7 attack categories** (including case/whitespace XML breakout tags, chat-template delimiters like `<|im_start|>`/`[INST]`, instruction overrides, canary secret exfiltration, markdown image exfiltration, and role hijacking) across RAG chat, summarization, and Studio generators.

- Supports three modes: `local` (default CI gate), `live-llm` (canary-secret test against `LLMGateway`), and `live-api` (end-to-end HTTP + SSE attack suite).
- Verified `local` suite result: **`16/16` (`100.0%`) defense pass rate**.

## 4. End-to-End Smoke Suite (`eval/smoke_test.py`)

Verifies the complete user lifecycle across **8 stages**:

1. `1_health_readiness_metrics`
2. `2_auth_and_rate_limit_headers`
3. `3_notebook_crud_and_tenant_isolation`
4. `4_upload_ingest_and_presigned_view`
5. `5_grounded_sse_chat_and_latency_sla`
6. `6_query_cache_and_grounded_refusal`
7. `7_usage_ledger_and_studio_artifacts`
8. `8_cascade_teardown`

- **`make smoke-test`**: Runs all offline smoke and latency-bench pytest tests cleanly in CI via FastAPI `ASGITransport` + isolated stubs.
- **`make smoke-live`**: Executes all 8 stages against the running Docker Compose stack (`8/8 PASSED` verified).

## 5. Latency SLA Benchmark (`eval/latency_bench.py`)

Measured targets on live SSE streaming chat:
- **Hybrid Retrieval**: `< 400 ms` (`mean` and `p95`)
- **Time-to-First-Token (TTFT)**: `< 2.0 s` / `2000 ms` (`p95` server and client-observed SSE)

Verified live run (`make latency-bench`, 12-core Linux host CPU stack, `RAG_WARMUP_ON_STARTUP=true`, `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` on CPU, `BAAI/bge-m3` embeddings, NVIDIA NIM `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` with `NVIDIA_CHAT_ENABLE_THINKING=false`, 1 warmup + 8 EN/HI/Mixed queries + Redis cache check):

| Stage | Mean | p50 | p95 | Max | Target |
|---|---:|---:|---:|---:|---:|
| Hybrid Retrieval | `211.2 ms` | `207.5 ms` | `238.3 ms` | `245.0 ms` | `< 400 ms` |
| Cross-Encoder Rerank (CPU) | `244.5 ms` | `256.0 ms` | `271.4 ms` | `276.0 ms` | — |
| Server TTFT | `1248.9 ms` | `1128.0 ms` | `1799.3 ms` | `1919.0 ms` | `< 2000 ms` |
| Client-Observed SSE TTFT | `1283.2 ms` | `1162.2 ms` | `1833.4 ms` | `1952.6 ms` | `< 2000 ms` |
| Total Stream Completion | `3077.5 ms` | `2916.5 ms` | `4828.6 ms` | — | — |
| Redis Cache Hit TTFT (`verified=True`) | — | — | `35.5 ms` | — | — |
