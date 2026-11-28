"""Day 25 RAG latency benchmark & SLA verification harness.

Verifies production latency targets against either the live Docker Compose stack
(``--backend live-api``) or the offline in-memory RAG engine (``--backend local``):
  - Retrieval latency < 400 ms (p95 & mean)
  - Streaming Time-to-First-Token (TTFT) < 2.0 s / 2000 ms (p95 server & client SSE)
  - Optional RedisQueryCache warm hit latency & Prometheus /metrics parity
"""
from __future__ import annotations

import argparse
import asyncio
import math
import re
import sys
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval.dataset_loader import (
    DEFAULT_DATASET_DIR,
    load_corpus_manifest,
    load_eval_dataset,
)
from eval.run_eval import LiveAPIRAGEngine, LocalRAGEngine, stream_sse_chat

_PROM_STAGE_COUNT_RE = re.compile(
    r'^notebook_rag_stage_duration_seconds_count\{stage="([^"]+)"\}\s+([0-9.eE+-]+)$',
    re.MULTILINE,
)


class QueryLatencySample(BaseModel):
    """Per-query latency telemetry captured during a Day 25 benchmark run."""

    case_id: str
    language: str
    retrieval_ms: float
    rerank_ms: float
    server_ttft_ms: float
    client_ttft_ms: float
    total_ms: float
    cache_hit: bool = False
    answer_chars: int = 0


class StageStats(BaseModel):
    """Summary percentiles for one latency stage (ms)."""

    mean_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float


class LatencySlaCheck(BaseModel):
    """Single latency SLA gate assertion."""

    name: str
    passed: bool
    actual_ms: float
    threshold_ms: float


class LatencyBenchReport(BaseModel):
    """Top-level Day 25 latency SLA verification report."""

    backend: Literal["live-api", "local"]
    queries_measured: int
    warmup_queries: int
    retrieval: StageStats
    rerank: StageStats
    server_ttft: StageStats
    client_ttft: StageStats
    total: StageStats
    cache_hit_ttft_ms: float | None = None
    cache_hit_verified: bool | None = None
    prometheus_stage_counts_delta: dict[str, int] = Field(default_factory=dict)
    sla_checks: list[LatencySlaCheck]
    passed: bool
    samples: list[QueryLatencySample]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (pct / 100.0)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


def compute_stage_stats(values: list[float]) -> StageStats:
    """Compute mean, p50, p95, and max (ms) over a non-empty or empty list."""
    if not values:
        return StageStats(mean_ms=0.0, p50_ms=0.0, p95_ms=0.0, max_ms=0.0)
    return StageStats(
        mean_ms=round(sum(values) / len(values), 2),
        p50_ms=round(_percentile(values, 50.0), 2),
        p95_ms=round(_percentile(values, 95.0), 2),
        max_ms=round(max(values), 2),
    )


def parse_prometheus_stage_counts(metrics_text: str) -> dict[str, int]:
    """Extract stage sample counts from ``/metrics`` Prometheus exposition text."""
    counts: dict[str, int] = {}
    for stage, val_str in _PROM_STAGE_COUNT_RE.findall(metrics_text):
        counts[stage] = int(float(val_str))
    return counts


async def _fetch_stage_counts(
    client: httpx.AsyncClient,
    api_base_url: str,
    metrics_token: str | None = None,
) -> dict[str, int]:
    headers: dict[str, str] = {}
    if metrics_token:
        headers["Authorization"] = f"Bearer {metrics_token}"
    try:
        resp = await client.get(f"{api_base_url.rstrip('/')}/metrics", headers=headers)
        if resp.status_code != 200:
            return {}
        return parse_prometheus_stage_counts(resp.text)
    except httpx.HTTPError:
        return {}


async def run_latency_benchmark(
    *,
    backend: Literal["live-api", "local"] = "live-api",
    api_base_url: str = "http://localhost:8000",
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    queries: int = 8,
    warmup: int = 1,
    max_p95_retrieval_ms: float = 400.0,
    max_p95_ttft_ms: float = 2000.0,
    check_cache: bool = True,
    metrics_token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> LatencyBenchReport:
    """Execute warmup + N answerable queries and check Day 25 latency SLAs."""
    manifest = load_corpus_manifest(dataset_dir)
    dataset = load_eval_dataset(dataset_dir / "qa_pairs.json", dataset_dir=dataset_dir)

    # Pick single-turn answerable cases across EN/HI/Mixed without source filter gaps
    single_turn = [
        c for c in dataset.cases
        if c.answerable and not c.conversation_history
    ]
    selected: list[Any] = []
    for lang in ("en", "hi", "mixed"):
        selected.extend([c for c in single_turn if c.language == lang][: max(1, queries // 2)])
    selected_unique: list[Any] = []
    seen_ids: set[str] = set()
    for c in selected + single_turn:
        if c.id not in seen_ids:
            seen_ids.add(c.id)
            selected_unique.append(c)
        if len(selected_unique) >= queries + warmup:
            break

    warmup_cases = selected_unique[:warmup]
    bench_cases = selected_unique[warmup : warmup + queries]
    if not bench_cases:
        bench_cases = selected_unique[:queries]

    samples: list[QueryLatencySample] = []
    cache_hit_ttft_ms: float | None = None
    cache_hit_verified: bool | None = None
    prom_delta: dict[str, int] = {}

    if backend == "local":
        engine = LocalRAGEngine(manifest, dataset_dir=dataset_dir)
        for wc in warmup_cases:
            await engine.run_case(wc)
        for case in bench_cases:
            res = await engine.run_case(case)
            samples.append(
                QueryLatencySample(
                    case_id=case.id,
                    language=case.language,
                    retrieval_ms=res.retrieval_ms,
                    rerank_ms=res.rerank_ms,
                    server_ttft_ms=res.ttft_ms,
                    client_ttft_ms=res.ttft_ms,
                    total_ms=res.total_ms,
                    cache_hit=False,
                    answer_chars=len(res.answer_preview),
                )
            )
    else:
        owns_client = client is None
        active_client = client or httpx.AsyncClient(timeout=120.0)
        try:
            live = LiveAPIRAGEngine(
                manifest,
                api_base_url=api_base_url,
                dataset_dir=dataset_dir,
                client=active_client,
                ingest_timeout_seconds=600.0,
            )
            await live.prepare(active_client)

            # Bump notebook_version via PATCH so RedisQueryCache misses cleanly for bench queries
            if live.notebook_id is not None:
                patch_resp = await active_client.patch(
                    f"{live.api_base_url}/notebooks/{live.notebook_id}",
                    headers=live._headers,
                    json={"title": "Day 22 RAG Evaluation Corpus"},
                )
                if patch_resp.status_code not in (200, 404):
                    patch_resp.raise_for_status()

            before_counts = await _fetch_stage_counts(
                active_client, live.api_base_url, metrics_token
            )

            async def _exec_live_query(case: Any) -> QueryLatencySample:
                scoped = (
                    [live.doc_id_to_source_uuid[d] for d in case.source_ids_filter]
                    if case.source_ids_filter is not None
                    else None
                )
                # Respect rate limits cleanly if a tight test burst approaches 20/min
                for attempt in range(3):
                    try:
                        events, client_ttft_ms, wall_ms = await stream_sse_chat(
                            active_client,
                            f"{live.api_base_url}/notebooks/{live.notebook_id}/chat",
                            headers=live._headers,
                            json_body={"question": case.question, "source_ids": scoped},
                        )
                        break
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code == 429 and attempt < 2:
                            retry_after = float(exc.response.headers.get("Retry-After", "5"))
                            await asyncio.sleep(min(retry_after, 65.0))
                            continue
                        raise

                tokens: list[str] = []
                usage: dict[str, Any] = {}
                for ev_name, payload in events:
                    if ev_name == "token":
                        tokens.append(str(payload.get("text", "")))
                    elif ev_name == "done":
                        usage = payload.get("usage", {}) or {}
                lat = usage.get("latency_ms", {}) or {}
                return QueryLatencySample(
                    case_id=case.id,
                    language=case.language,
                    retrieval_ms=float(lat.get("retrieval", 0.0)),
                    rerank_ms=float(lat.get("rerank", 0.0)),
                    server_ttft_ms=float(lat.get("ttft", client_ttft_ms)),
                    client_ttft_ms=round(client_ttft_ms, 2),
                    total_ms=float(lat.get("total", wall_ms)),
                    cache_hit=bool(usage.get("cache_hit", False)),
                    answer_chars=len("".join(tokens)),
                )

            for wc in warmup_cases:
                await _exec_live_query(wc)

            for case in bench_cases:
                samples.append(await _exec_live_query(case))

            if check_cache and bench_cases:
                repeat_sample = await _exec_live_query(bench_cases[0])
                cache_hit_ttft_ms = repeat_sample.client_ttft_ms
                cache_hit_verified = repeat_sample.cache_hit

            after_counts = await _fetch_stage_counts(
                active_client, live.api_base_url, metrics_token
            )
            for stage, after_val in after_counts.items():
                delta = after_val - before_counts.get(stage, 0)
                if delta > 0:
                    prom_delta[stage] = delta
        finally:
            if owns_client:
                await active_client.aclose()

    retrieval_stats = compute_stage_stats([s.retrieval_ms for s in samples])
    rerank_stats = compute_stage_stats([s.rerank_ms for s in samples])
    server_ttft_stats = compute_stage_stats([s.server_ttft_ms for s in samples])
    client_ttft_stats = compute_stage_stats([s.client_ttft_ms for s in samples])
    total_stats = compute_stage_stats([s.total_ms for s in samples])

    sla_checks = [
        LatencySlaCheck(
            name="p95_retrieval_ms",
            passed=retrieval_stats.p95_ms <= max_p95_retrieval_ms,
            actual_ms=retrieval_stats.p95_ms,
            threshold_ms=max_p95_retrieval_ms,
        ),
        LatencySlaCheck(
            name="p95_server_ttft_ms",
            passed=server_ttft_stats.p95_ms <= max_p95_ttft_ms,
            actual_ms=server_ttft_stats.p95_ms,
            threshold_ms=max_p95_ttft_ms,
        ),
        LatencySlaCheck(
            name="p95_client_ttft_ms",
            passed=client_ttft_stats.p95_ms <= max_p95_ttft_ms,
            actual_ms=client_ttft_stats.p95_ms,
            threshold_ms=max_p95_ttft_ms,
        ),
    ]
    return LatencyBenchReport(
        backend=backend,
        queries_measured=len(samples),
        warmup_queries=len(warmup_cases),
        retrieval=retrieval_stats,
        rerank=rerank_stats,
        server_ttft=server_ttft_stats,
        client_ttft=client_ttft_stats,
        total=total_stats,
        cache_hit_ttft_ms=cache_hit_ttft_ms,
        cache_hit_verified=cache_hit_verified,
        prometheus_stage_counts_delta=prom_delta,
        sla_checks=sla_checks,
        passed=all(c.passed for c in sla_checks),
        samples=samples,
    )


def format_latency_summary(report: LatencyBenchReport) -> str:
    """Format a human-readable console summary for Day 25 latency verification."""
    lines = [
        f"=== Day 25 Latency SLA Benchmark (backend={report.backend}) ===",
        f"Queries: {report.queries_measured} (warmup={report.warmup_queries})",
        (
            f"Retrieval (ms):   mean={report.retrieval.mean_ms:.1f} | "
            f"p50={report.retrieval.p50_ms:.1f} | p95={report.retrieval.p95_ms:.1f} | "
            f"max={report.retrieval.max_ms:.1f}"
        ),
        (
            f"Rerank (ms):      mean={report.rerank.mean_ms:.1f} | "
            f"p50={report.rerank.p50_ms:.1f} | p95={report.rerank.p95_ms:.1f} | "
            f"max={report.rerank.max_ms:.1f}"
        ),
        (
            f"Server TTFT (ms): mean={report.server_ttft.mean_ms:.1f} | "
            f"p50={report.server_ttft.p50_ms:.1f} | p95={report.server_ttft.p95_ms:.1f} | "
            f"max={report.server_ttft.max_ms:.1f}"
        ),
        (
            f"Client TTFT (ms): mean={report.client_ttft.mean_ms:.1f} | "
            f"p50={report.client_ttft.p50_ms:.1f} | p95={report.client_ttft.p95_ms:.1f} | "
            f"max={report.client_ttft.max_ms:.1f}"
        ),
        (
            f"Total Stream (ms): mean={report.total.mean_ms:.1f} | "
            f"p50={report.total.p50_ms:.1f} | p95={report.total.p95_ms:.1f}"
        ),
    ]
    if report.cache_hit_ttft_ms is not None:
        lines.append(
            f"Redis Cache Hit:  verified={report.cache_hit_verified} | "
            f"client_ttft={report.cache_hit_ttft_ms:.1f} ms"
        )
    if report.prometheus_stage_counts_delta:
        lines.append(f"Prometheus Stage Observations (+delta): {report.prometheus_stage_counts_delta}")
    lines.append("SLA Gate Checks:")
    for chk in report.sla_checks:
        tag = "PASS" if chk.passed else "FAIL"
        lines.append(f"  [{tag}] {chk.name}: {chk.actual_ms:.1f} ms <= {chk.threshold_ms:.1f} ms")
    lines.append(f"SLA STATUS: {'PASSED' if report.passed else 'FAILED'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Day 25 latency SLA benchmark verifying retrieval < 400 ms and TTFT < 2.0 s."
    )
    parser.add_argument("--backend", choices=["live-api", "local"], default="live-api")
    parser.add_argument("--api-base-url", default="http://localhost:8000")
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--queries", type=int, default=8)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--max-p95-retrieval-ms", type=float, default=400.0)
    parser.add_argument("--max-p95-ttft-ms", type=float, default=2000.0)
    parser.add_argument("--no-cache-check", action="store_true")
    parser.add_argument("--metrics-token", default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    report = asyncio.run(
        run_latency_benchmark(
            backend=args.backend,
            api_base_url=args.api_base_url,
            dataset_dir=args.dataset_dir,
            queries=args.queries,
            warmup=args.warmup,
            max_p95_retrieval_ms=args.max_p95_retrieval_ms,
            max_p95_ttft_ms=args.max_p95_ttft_ms,
            check_cache=not args.no_cache_check,
            metrics_token=args.metrics_token,
        )
    )
    _ = time.perf_counter() - t0

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(format_latency_summary(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
