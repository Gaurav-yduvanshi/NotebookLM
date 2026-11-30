"""
apps/api/app/core/config.py
===========================
Pydantic BaseSettings — loads from environment variables and .env file.
All application configuration lives here; import `settings` elsewhere.
"""
from __future__ import annotations

from typing import Literal

from pydantic import AnyHttpUrl, Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────────────────────
    APP_ENV: Literal["development", "staging", "production"] = "development"
    LOG_LEVEL: str = "INFO"

    # ── Database (ParadeDB PostgreSQL 16) ────────────────────────────────────
    DATABASE_URL: str = Field(
        default="postgresql+asyncpg://postgres:secretpassword@localhost:5432/notebooklm"
    )

    # ── Redis & Celery ───────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"

    # ── MinIO / S3 ───────────────────────────────────────────────────────────
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    # Endpoint embedded in presigned URLs returned to browser clients.
    # Keep this separate from S3_ENDPOINT_URL when the API runs in Docker.
    S3_PUBLIC_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY_ID: str = "minioadmin"
    S3_SECRET_ACCESS_KEY: str = "minioadmin123"
    S3_BUCKET_UPLOADS: str = "notebook-uploads"
    S3_BUCKET_AUDIO: str = "notebook-audio"
    S3_BUCKET_SCRATCH: str = "notebook-scratch"
    S3_REGION: str = "us-east-1"
    # Presigned URL expiry in seconds (default: 1 hour for uploads, 10 min for view)
    S3_UPLOAD_URL_EXPIRY: int = 3600
    S3_VIEW_URL_EXPIRY: int = 600
    S3_AUDIO_URL_EXPIRY: int = 3600

    # ── JWT ──────────────────────────────────────────────────────────────────
    JWT_SECRET_KEY: str = Field(
        default="REPLACE-ME-with-a-256-bit-random-secret",
    )
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # ── LLM Providers ────────────────────────────────────────────────────────
    LLM_PROVIDER: Literal["nvidia", "openai", "cohere", "ollama"] = "nvidia"
    LLM_MODEL: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    LLM_TIMEOUT_SECONDS: float = 60.0
    LLM_MAX_RETRIES: int = 3
    NVIDIA_API_KEY: str = ""
    NVIDIA_BASE_URL: str = "https://integrate.api.nvidia.com/v1"
    NVIDIA_MAX_TOKENS: int = 16384
    NVIDIA_TEMPERATURE: float = 1.0
    NVIDIA_TOP_P: float = 0.95
    NVIDIA_SEED: int = 42
    NVIDIA_ENABLE_THINKING: bool = True
    NVIDIA_CHAT_ENABLE_THINKING: bool | None = None
    OPENAI_API_KEY: str = ""
    COHERE_API_KEY: str = ""
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    # ── Embeddings ───────────────────────────────────────────────────────────
    EMBEDDING_MODEL_ID: str = "BAAI/bge-m3"
    EMBEDDING_DIM: int = 1024
    RERANKER_MODEL_ID: str = "BAAI/bge-reranker-v2-m3"
    RERANKER_DEVICE: str = "cpu"
    RERANKER_LOCAL_FILES_ONLY: bool = False
    RERANKER_MIN_SCORE: float = Field(default=0.25, ge=0.0, le=1.0)
    RERANKER_TOP_K: int = Field(default=8, ge=1)
    RERANKER_CANDIDATE_LIMIT: int = Field(default=8, ge=1, le=30)
    RERANKER_BATCH_SIZE: int = Field(default=4, ge=1)
    RERANKER_MAX_LENGTH: int = Field(default=512, ge=1)
    RERANKER_FALLBACK_MIN_COVERAGE: float = Field(default=0.5, ge=0.0, le=1.0)
    RAG_WARMUP_ON_STARTUP: bool = False

    # ── CORS ─────────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[AnyHttpUrl] = [AnyHttpUrl("http://localhost:3000")]

    # ── Ingestion ────────────────────────────────────────────────────────────
    # Maximum raw upload size in bytes (default: 200 MB)
    MAX_UPLOAD_SIZE_BYTES: int = 200 * 1024 * 1024
    # Page batch size for Stage 1 extraction chord
    INGESTION_PAGE_BATCH_SIZE: int = 10

    # ── Chat Multimodal Attachments ──────────────────────────────────────────
    CHAT_MAX_IMAGES_PER_MESSAGE: int = Field(default=4, ge=1, le=8)
    CHAT_IMAGE_MAX_BYTES: int = Field(default=15 * 1024 * 1024, ge=1024)
    CHAT_IMAGE_MAX_DIMENSION: int = Field(default=2048, ge=512, le=4096)

    # ── OCR / Scanned PDF Extraction ─────────────────────────────────────────
    OCR_VLM_ENABLED: bool = True
    OCR_VLM_MODEL: str = ""
    OCR_VLM_TIMEOUT_SECONDS: float = Field(default=90.0, gt=0.0)
    OCR_VLM_MAX_TOKENS: int = Field(default=2048, ge=256)
    OCR_VLM_MAX_CONCURRENCY: int = Field(default=3, ge=1, le=8)
    OCR_RENDER_DPI_SCALE: float = Field(default=2.0, ge=1.0, le=4.0)
    PADDLE_OCR_LANG: str = "en"
    PADDLE_ENABLE_MKLDNN: bool = False
    PADDLE_IR_OPTIM: bool = False
    TESSERACT_LANG: str = "eng"
    TESSERACT_MIN_CONFIDENCE: int = Field(default=40, ge=0, le=100)

    # ── Studio Podcast / TTS (Day 19) ────────────────────────────────────────
    TTS_PROVIDER: Literal["kokoro", "openai", "edge", "nvidia", "mock"] = "kokoro"
    TTS_DEVICE: Literal["auto", "cpu", "cuda"] = "auto"
    TTS_GPU_ENABLED: bool = False
    TTS_GPU_MEM_LIMIT_MB: int = Field(default=1024, ge=256)
    TTS_CPU_THREADS: int = Field(default=2, ge=1, le=16)
    TTS_LOCAL_CPU_CONCURRENCY: int = Field(default=2, ge=1, le=8)
    TTS_LOCAL_GPU_CONCURRENCY: int = Field(default=1, ge=1, le=4)
    TTS_UNLOAD_AFTER_TASK: bool = True
    TTS_CONCURRENCY: int = Field(default=5, ge=1, le=16)
    TTS_MAX_RETRIES_PER_TURN: int = Field(default=3, ge=0, le=10)
    TTS_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0)
    TTS_VOICE_HOST_1: str = "am_michael"
    TTS_VOICE_HOST_2: str = "af_heart"
    KOKORO_MODEL_ID: str = "thewh1teagle/kokoro-onnx"
    KOKORO_RELEASE_BASE_URL: str = (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
    )
    KOKORO_MODEL_FILENAME: str = "kokoro-v1.0.int8.onnx"
    KOKORO_VOICES_FILENAME: str = "voices-v1.0.bin"
    KOKORO_CACHE_DIR: str = ""
    KOKORO_MODEL_PATH: str = ""
    KOKORO_VOICES_PATH: str = ""
    OPENAI_TTS_MODEL: str = "gpt-4o-mini-tts"
    NVIDIA_TTS_URL: str = ""
    NVIDIA_TTS_FUNCTION_ID: str = ""
    PODCAST_LLM_PROVIDER: str | None = None
    PODCAST_LLM_MODEL: str | None = None
    PODCAST_DEFAULT_DURATION_MINUTES: float = Field(default=4.0, ge=1.0, le=15.0)
    PODCAST_BASELINE_WPM: float = Field(default=140.0, ge=90.0, le=220.0)
    PODCAST_TARGET_LUFS: float = -16.0
    PODCAST_CROSSFADE_MS: int = Field(default=50, ge=0, le=250)

    # ── Redis Query Cache (Day 20) ───────────────────────────────────────────
    QUERY_CACHE_ENABLED: bool = True
    QUERY_CACHE_TTL_SECONDS: int = Field(default=3600, ge=60)
    QUERY_CACHE_CACHE_REFUSALS: bool = False

    # ── Redis Token-Bucket Rate Limiting (Day 23) ────────────────────────────
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_FAIL_OPEN: bool = True
    RATE_LIMIT_TRUST_PROXY_HEADERS: bool = False
    RATE_LIMIT_AUTH_REGISTER_CAPACITY: int = Field(default=10, ge=1)
    RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_AUTH_LOGIN_CAPACITY: int = Field(default=10, ge=1)
    RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_UPLOAD_CAPACITY: int = Field(default=20, ge=1)
    RATE_LIMIT_UPLOAD_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_CONFIRM_CAPACITY: int = Field(default=15, ge=1)
    RATE_LIMIT_CONFIRM_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_CHAT_CAPACITY: int = Field(default=20, ge=1)
    RATE_LIMIT_CHAT_WINDOW_SECONDS: int = Field(default=60, ge=1)
    RATE_LIMIT_ARTIFACT_CAPACITY: int = Field(default=10, ge=1)
    RATE_LIMIT_ARTIFACT_WINDOW_SECONDS: int = Field(default=60, ge=1)

    # ── Observability: Prometheus Metrics & OpenTelemetry (Day 24) ───────────
    PROMETHEUS_ENABLED: bool = True
    METRICS_AUTH_TOKEN: str = ""
    CELERY_METRICS_PORT: int = Field(default=0, ge=0, le=65535)
    OTEL_ENABLED: bool = True
    OTEL_SERVICE_NAME: str = "notebook-api"
    OTEL_EXPORTER_TYPE: Literal["otlp", "console", "none"] = "none"
    OTEL_EXPORTER_OTLP_ENDPOINT: str = "http://localhost:4318/v1/traces"
    OTEL_TRACES_SAMPLER_RATIO: float = Field(default=1.0, ge=0.0, le=1.0)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"


settings = Settings()
