"""
worker/celery_app.py
=====================
Celery application configuration and queue routing.

Two worker tiers:
  - ingest_io / studio_tts  → worker-io (CPU, lightweight)
  - ingest_ocr_gpu          → worker-ml (GPU/ML, heavyweight)
"""
from __future__ import annotations

import os

from celery import Celery

from worker.telemetry import register_celery_telemetry

BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/1")
RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/2")

register_celery_telemetry()

app = Celery(
    "notebook_clone",
    broker=BROKER_URL,
    backend=RESULT_BACKEND,
    include=[
        "worker.tasks.ingestion_tasks",
        "worker.tasks.ocr_tasks",
        "worker.tasks.studio_tasks",
    ],
)

# ── Celery configuration ──────────────────────────────────────────────────────
app.conf.update(
    # Serialization
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    # Timezone
    timezone="UTC",
    enable_utc=True,
    # Task result expiry (48 hours)
    result_expires=172800,
    # Visibility timeout: must be >= longest task runtime.
    # worker-ml OCR on a 300-page scanned PDF can take ~20 min.
    broker_transport_options={"visibility_timeout": 3600},  # 1 hour
    # Retry settings: tasks declare their own autoretry_for per spec
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # Prevent unbounded chord callback memory growth
    chord_propagates=True,
    # Routing: bind queue names to task prefixes
    task_routes={
        "worker.tasks.ingestion_tasks.*": {"queue": "ingest_io"},
        "worker.tasks.ocr_tasks.*": {"queue": "ingest_ocr_gpu"},
        "worker.tasks.studio_tasks.*": {"queue": "studio_tts"},
    },
    # Default queue fallback
    task_default_queue="ingest_io",
    # Queue definitions
    task_queues={
        "ingest_io": {
            "exchange": "ingest_io",
            "routing_key": "ingest_io",
        },
        "ingest_ocr_gpu": {
            "exchange": "ingest_ocr_gpu",
            "routing_key": "ingest_ocr_gpu",
        },
        "studio_tts": {
            "exchange": "studio_tts",
            "routing_key": "studio_tts",
        },
        "studio_tts_gpu": {
            "exchange": "studio_tts_gpu",
            "routing_key": "studio_tts_gpu",
        },
    },
    # Worker prefetch: 1 for heavy GPU tasks to avoid starving other workers
    worker_prefetch_multiplier=1,
)
