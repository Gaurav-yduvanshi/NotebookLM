"""
worker/tests/test_worker_telemetry.py
=====================================
Day 24 tests for Celery OpenTelemetry W3C TraceContext propagation and worker
Prometheus metrics emission.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from app.core.tracing import (
    configure_tracing,
    inject_trace_headers,
    reset_tracing_for_tests,
    start_span,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import REGISTRY

from worker import telemetry as worker_telemetry


def _sample(name: str, labels: dict[str, str]) -> float:
    val = REGISTRY.get_sample_value(name, labels)
    return float(val) if val is not None else 0.0


@pytest.fixture()
def worker_spans() -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    configure_tracing(service_name="notebook-worker-test", span_exporter=exporter, force=True)
    yield exporter
    exporter.clear()
    reset_tracing_for_tests()


def test_celery_signal_hooks_propagate_traceparent_across_worker_boundary(
    worker_spans: InMemorySpanExporter,
) -> None:
    worker_telemetry.register_celery_telemetry()

    # 1. Simulate API request publishing Celery task -> before_task_publish injects traceparent
    #    without mutating structured Celery headers like timelimit, retries, or stamps.
    published_headers: dict[str, Any] = {
        "timelimit": [None, None],
        "retries": 0,
        "stamps": {},
    }
    with start_span("api.upload.confirm") as api_span:
        assert api_span is not None
        api_trace_id = api_span.get_span_context().trace_id
        api_span_id = api_span.get_span_context().span_id
        worker_telemetry.on_before_task_publish(
            sender="worker.tasks.ingestion_tasks.orchestrate_source_ingestion",
            headers=published_headers,
        )
        preserved = inject_trace_headers({"timelimit": [None, None], "retries": 0})
        assert preserved["timelimit"] == [None, None]
        assert preserved["retries"] == 0
        assert "traceparent" in preserved

    assert "traceparent" in published_headers
    assert published_headers["timelimit"] == [None, None]
    assert published_headers["retries"] == 0
    assert published_headers["stamps"] == {}

    # 2. Simulate worker consuming task -> task_prerun extracts parent & publishes nested chord
    fake_req = SimpleNamespace(
        headers=published_headers,
        delivery_info={"routing_key": "ingest_io"},
    )
    fake_task = SimpleNamespace(
        name="worker.tasks.ingestion_tasks.orchestrate_source_ingestion",
        request=fake_req,
    )
    worker_telemetry.on_task_prerun(
        sender=fake_task,
        task_id="celery-task-1",
        task=fake_task,
    )
    nested_headers: dict[str, str] = {}
    worker_telemetry.on_before_task_publish(
        sender="worker.tasks.ocr_tasks.ocr_page_batch",
        headers=nested_headers,
    )
    worker_telemetry.on_task_postrun(
        sender=fake_task,
        task_id="celery-task-1",
        task=fake_task,
        state="SUCCESS",
    )

    spans = worker_spans.get_finished_spans()
    by_name = {s.name: s for s in spans}
    assert "api.upload.confirm" in by_name
    worker_span = by_name[
        "celery.task/worker.tasks.ingestion_tasks.orchestrate_source_ingestion"
    ]
    assert worker_span.context.trace_id == api_trace_id
    assert worker_span.parent is not None
    assert worker_span.parent.span_id == api_span_id

    # Downstream subtask header carries the worker span as its parent under the same trace_id
    worker_span_hex = f"{worker_span.context.span_id:016x}"
    trace_hex = f"{api_trace_id:032x}"
    assert nested_headers["traceparent"].startswith(f"00-{trace_hex}-{worker_span_hex}-")


def test_track_celery_task_decorator_records_prometheus_metrics() -> None:
    from app.core.metrics import instrument_celery_task

    before_ok = _sample(
        "notebook_celery_tasks_total",
        {"task_name": "unit_test_task", "queue": "ingest_io", "status": "ok"},
    )
    before_err = _sample(
        "notebook_celery_tasks_total",
        {"task_name": "unit_test_task", "queue": "ingest_io", "status": "error"},
    )

    @instrument_celery_task("unit_test_task", "ingest_io")
    def _sample_task(fail: bool = False) -> str:
        if fail:
            raise RuntimeError("boom")
        return "done"

    assert _sample_task(False) == "done"
    with pytest.raises(RuntimeError):
        _sample_task(True)

    assert (
        _sample(
            "notebook_celery_tasks_total",
            {"task_name": "unit_test_task", "queue": "ingest_io", "status": "ok"},
        )
        == before_ok + 1.0
    )
    assert (
        _sample(
            "notebook_celery_tasks_total",
            {"task_name": "unit_test_task", "queue": "ingest_io", "status": "error"},
        )
        == before_err + 1.0
    )
