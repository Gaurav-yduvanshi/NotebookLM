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
    RERANKER_BATCH_SIZE: int = Field(default=4, ge=1)
    RERANKER_MAX_LENGTH: int = Field(default=512, ge=1)
    RERANKER_FALLBACK_MIN_COVERAGE: float = Field(default=0.5, ge=0.0, le=1.0)

    # ── CORS ─────────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[AnyHttpUrl] = ["http://localhost:3000"]

    # ── Ingestion ────────────────────────────────────────────────────────────
    # Maximum raw upload size in bytes (default: 200 MB)
    MAX_UPLOAD_SIZE_BYTES: int = 200 * 1024 * 1024
    # Page batch size for Stage 1 extraction chord
    INGESTION_PAGE_BATCH_SIZE: int = 10

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"


settings = Settings()
