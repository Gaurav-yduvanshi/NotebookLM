"""
apps/api/app/studio/tts.py
==========================
Provider-agnostic concurrent Text-to-Speech (TTS) engine (WP 4.4 / Day 19).

Supports:
- kokoro : Kokoro-82M via kokoro-onnx (CPU INT8 on worker-io or CUDA GPU on worker-ml)
- edge   : Microsoft Edge Neural TTS via edge-tts
- openai : OpenAI Audio Speech API (gpt-4o-mini-tts / tts-1)
- nvidia : NVIDIA Magpie Multilingual NIM REST API
- mock   : Deterministic stdlib PCM/WAV synthesizer for unit & ffmpeg integration tests

Features:
- Bounded parallelism via `asyncio.Semaphore(5)` (configurable via TTS_CONCURRENCY).
- Per-turn isolated retries with exponential backoff + jitter so transient errors
  on one turn never re-synthesize already-completed turns.
- Device-aware ONNX session management for CPU (intra_op_threads=2) and 4GB GPU
  (gpu_mem_limit=1024MB, inner Semaphore(1), optional post-task unload).
"""
from __future__ import annotations

import asyncio
import gc
import io
import math
import os
import random
import re
import struct
import threading
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
import structlog
from pydantic import BaseModel, Field

from app.core.config import Settings, settings
from app.studio.podcast import DialogueTurn, ProsodyHint

TTSProviderName = Literal["kokoro", "openai", "edge", "nvidia", "mock"]


class TTSModelOption(BaseModel):
    """Selectable TTS provider metadata exposed via GET /artifacts/tts-models."""

    provider: TTSProviderName
    model: str
    label: str
    description: str
    runtime: str
    available: bool
    unavailable_reason: str | None = None
    is_default: bool = False
    voices: dict[str, str] = Field(default_factory=dict)

log = structlog.get_logger(__name__)

# Provider-specific default voice pairs for (host_1=Alex [male], host_2=Maya [female])
DEFAULT_VOICES_BY_PROVIDER: dict[str, tuple[str, str]] = {
    "kokoro": ("am_michael", "af_heart"),
    "edge": ("en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural"),
    "openai": ("ash", "coral"),
    "nvidia": ("Magpie-Multilingual.EN-US.Jason", "Magpie-Multilingual.EN-US.Aria"),
    "mock": ("mock_host_1", "mock_host_2"),
}


@dataclass(frozen=True, slots=True)
class TTSAudioClip:
    """Raw synthesized audio clip for a single dialogue turn."""

    turn_index: int
    speaker: Literal["host_1", "host_2"]
    audio_bytes: bytes
    audio_format: Literal["wav", "mp3"]
    sample_rate: int | None = None


class TTSProvider(Protocol):
    """Protocol implemented by all TTS synthesis backends."""

    name: str
    model_id: str
    runtime_device: str

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        speed: float = 1.0,
        prosody: ProsodyHint | None = None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]: ...

    def unload(self) -> None: ...


def pace_to_speed(pace: str | None) -> float:
    """Translate ProsodyHint.pace into numeric playback speed factor."""
    if pace == "slow":
        return 0.92
    if pace == "fast":
        return 1.08
    return 1.0


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _split_text_for_tts(text: str, max_chars: int = 220) -> list[str]:
    """Split long dialogue turns into bounded sentence/clause chunks.

    Keeps Kokoro ONNX decoder activations small so long turns never exceed
    the 1024 MiB CUDA BFCArena limit on 4 GB GPUs.
    """
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(cleaned):
        s = sentence.strip()
        if not s:
            continue
        if len(s) <= max_chars:
            chunks.append(s)
            continue

        # Split oversized single sentences on clause punctuation or word boundaries
        words = s.split()
        cur: list[str] = []
        cur_len = 0
        for w in words:
            add_len = len(w) + (1 if cur else 0)
            if cur and cur_len + add_len > max_chars:
                chunks.append(" ".join(cur))
                cur = [w]
                cur_len = len(w)
            else:
                cur.append(w)
                cur_len += add_len
        if cur:
            chunks.append(" ".join(cur))

    return chunks or [cleaned]


def resolve_voices_for_provider(
    provider: str,
    cfg: Settings | None = None,
) -> dict[str, str]:
    """Return host_1 / host_2 voice IDs suited to the chosen provider."""
    conf = cfg or settings
    default_h1, default_h2 = DEFAULT_VOICES_BY_PROVIDER.get(
        provider,
        DEFAULT_VOICES_BY_PROVIDER["kokoro"],
    )
    if provider == "kokoro":
        return {
            "host_1": conf.TTS_VOICE_HOST_1 or default_h1,
            "host_2": conf.TTS_VOICE_HOST_2 or default_h2,
        }
    return {"host_1": default_h1, "host_2": default_h2}


# ── Kokoro-82M Provider (CPU INT8 / CUDA GPU) ────────────────────────────────

class KokoroTTSProvider:
    """Local open-weights neural TTS powered by Kokoro-82M ONNX."""

    name = "kokoro"

    def __init__(
        self,
        *,
        model_id: str | None = None,
        release_base_url: str | None = None,
        model_filename: str | None = None,
        voices_filename: str | None = None,
        cache_dir: str | None = None,
        model_path: str | None = None,
        voices_path: str | None = None,
        device: Literal["auto", "cpu", "cuda"] = "auto",
        gpu_mem_limit_mb: int = 1024,
        cpu_threads: int = 2,
        local_cpu_concurrency: int = 2,
        local_gpu_concurrency: int = 1,
    ) -> None:
        self.model_id = model_id or settings.KOKORO_MODEL_ID
        self.release_base_url = (
            release_base_url
            if release_base_url is not None
            else settings.KOKORO_RELEASE_BASE_URL
        )
        self.model_filename = model_filename or settings.KOKORO_MODEL_FILENAME
        self.voices_filename = voices_filename or settings.KOKORO_VOICES_FILENAME
        self.cache_dir = cache_dir if cache_dir is not None else settings.KOKORO_CACHE_DIR
        self.model_path = model_path or settings.KOKORO_MODEL_PATH
        self.voices_path = voices_path or settings.KOKORO_VOICES_PATH
        self.device = device
        self.gpu_mem_limit_mb = gpu_mem_limit_mb
        self.cpu_threads = cpu_threads
        self.local_cpu_concurrency = local_cpu_concurrency
        self.local_gpu_concurrency = local_gpu_concurrency

        self._lock = threading.RLock()
        self._kokoro: Any = None
        self._session: Any = None
        self._cpu_fallback_kokoro: Any = None
        self._cpu_fallback_session: Any = None
        self.runtime_device = "cpu"
        self._local_sem: asyncio.Semaphore | None = None
        self._local_sem_loop: asyncio.AbstractEventLoop | None = None

    def _effective_cache_dir(self) -> str:
        """Resolve writable persistent cache directory (shares Docker `hf_cache`)."""
        if self.cache_dir:
            return self.cache_dir
        hf_home = os.environ.get("HF_HOME", "").strip()
        if hf_home:
            return os.path.join(hf_home, "kokoro-onnx")
        return os.path.join(os.path.expanduser("~"), ".cache", "kokoro-onnx")

    def _download_release_asset(self, filename: str, dest_path: str) -> str:
        """Stream an official kokoro-onnx release binary to disk atomically."""
        if not self.release_base_url:
            raise FileNotFoundError(f"Release base URL unset; cannot download {filename}")

        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        url = f"{self.release_base_url.rstrip('/')}/{filename}"
        tmp_path = f"{dest_path}.part.{os.getpid()}.{threading.get_ident()}"
        log.info("kokoro_tts.downloading_asset", filename=filename, url=url, dest=dest_path)
        try:
            with httpx.Client(follow_redirects=True, timeout=300.0) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with open(tmp_path, "wb") as fp:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                            if chunk:
                                fp.write(chunk)
            if os.path.getsize(tmp_path) <= 0:
                raise RuntimeError(f"Downloaded empty asset from {url}")
            os.replace(tmp_path, dest_path)
            return dest_path
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

    def _resolve_single_asset(self, explicit_path: str, filename: str) -> str:
        if explicit_path and os.path.exists(explicit_path) and os.path.getsize(explicit_path) > 0:
            return explicit_path

        cache_path = os.path.join(self._effective_cache_dir(), filename)
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
            return cache_path

        # Prefer official kokoro-onnx GitHub release assets (kokoro-v1.0*.onnx / voices-v1.0.bin)
        if self.release_base_url:
            try:
                return self._download_release_asset(filename, cache_path)
            except Exception as release_exc:
                log.warning(
                    "kokoro_tts.release_download_failed",
                    filename=filename,
                    url=self.release_base_url,
                    error=str(release_exc),
                )

        # Fallback to HuggingFace Hub only when explicitly targeting an HF repo mirror
        from huggingface_hub import hf_hub_download  # type: ignore[import]

        try:
            return hf_hub_download(repo_id=self.model_id, filename=f"onnx/{filename}")
        except Exception:
            return hf_hub_download(repo_id=self.model_id, filename=filename)

    def _resolve_model_files(self) -> tuple[str, str]:
        """Resolve local ONNX and voice bin paths under lock, downloading once if missing."""
        with self._lock:
            m_path = self._resolve_single_asset(self.model_path, self.model_filename)
            v_path = self._resolve_single_asset(self.voices_path, self.voices_filename)
            return m_path, v_path

    def _create_kokoro_session(self, *, force_cpu: bool = False) -> tuple[Any, Any, str]:
        import onnxruntime as ort  # type: ignore[import]
        from kokoro_onnx import Kokoro  # type: ignore[import]

        m_path, v_path = self._resolve_model_files()

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        available_providers = ort.get_available_providers()
        use_cuda = (
            not force_cpu
            and (
                self.device == "cuda"
                or (self.device == "auto" and "CUDAExecutionProvider" in available_providers)
            )
            and "CUDAExecutionProvider" in available_providers
        )

        if use_cuda:
            providers: list[Any] = [
                (
                    "CUDAExecutionProvider",
                    {
                        "device_id": 0,
                        "gpu_mem_limit": self.gpu_mem_limit_mb * 1024 * 1024,
                        "arena_extend_strategy": "kSameAsRequested",
                        "cudnn_conv_algo_search": "HEURISTIC",
                        "do_copy_in_default_stream": True,
                    },
                ),
                "CPUExecutionProvider",
            ]
        else:
            opts.intra_op_num_threads = self.cpu_threads
            opts.inter_op_num_threads = 1
            providers = ["CPUExecutionProvider"]

        log.info(
            "kokoro_tts.loading",
            model_id=self.model_id,
            filename=self.model_filename,
            requested_device="cuda" if use_cuda else "cpu",
            available_providers=available_providers,
        )
        session = ort.InferenceSession(m_path, sess_options=opts, providers=providers)
        active_providers = (
            session.get_providers()
            if hasattr(session, "get_providers")
            and isinstance(session.get_providers(), (list, tuple, set))
            else None
        )
        if active_providers is not None:
            resolved_device = "cuda" if "CUDAExecutionProvider" in active_providers else "cpu"
        else:
            resolved_device = "cuda" if use_cuda else "cpu"

        if hasattr(Kokoro, "from_session"):
            kokoro = Kokoro.from_session(session, v_path)
        else:
            kokoro = Kokoro(m_path, v_path)

        return kokoro, session, resolved_device

    @staticmethod
    def _is_cuda_oom_error(exc: Exception) -> bool:
        err_msg = f"{exc!s}".lower()
        return any(
            marker in err_msg
            for marker in ("bfc_arena", "available memory", "cuda", "allocate")
        )

    def _load_model(self) -> Any:
        if self._kokoro is not None:
            return self._kokoro

        with self._lock:
            if self._kokoro is not None:
                return self._kokoro

            try:
                kokoro, session, resolved_device = self._create_kokoro_session(force_cpu=False)
            except Exception as exc:
                if self.device not in ("cuda", "auto") or not self._is_cuda_oom_error(exc):
                    raise
                log.warning(
                    "kokoro_tts.cuda_init_oom_fallback_to_cpu",
                    error=str(exc).splitlines()[0],
                )
                kokoro, session, resolved_device = self._create_kokoro_session(force_cpu=True)

            self._kokoro = kokoro
            self._session = session
            self.runtime_device = resolved_device
            log.info("kokoro_tts.loaded", runtime_device=self.runtime_device)
            return self._kokoro

    def _load_cpu_fallback(self) -> Any:
        with self._lock:
            if self._cpu_fallback_kokoro is not None:
                return self._cpu_fallback_kokoro
            kokoro, session, _ = self._create_kokoro_session(force_cpu=True)
            self._cpu_fallback_kokoro = kokoro
            self._cpu_fallback_session = session
            self._kokoro = kokoro
            self._session = session
            self.runtime_device = "cpu"
            log.info("kokoro_tts.cpu_fallback_loaded")
            return kokoro

    async def prepare(self) -> None:
        """Warm up the ONNX model once before concurrent turn synthesis."""
        await asyncio.to_thread(self._load_model)

    def _get_local_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._local_sem is None or self._local_sem_loop is not loop:
            limit = (
                self.local_gpu_concurrency
                if self.runtime_device == "cuda"
                else self.local_cpu_concurrency
            )
            self._local_sem = asyncio.Semaphore(max(1, limit))
            self._local_sem_loop = loop
        return self._local_sem

    def _sync_create_wav(self, text: str, voice: str, speed: float) -> bytes:
        import numpy as np
        import soundfile as sf  # type: ignore[import]

        kokoro = self._load_model()
        chunks = _split_text_for_tts(text, max_chars=220) or [text]
        parts: list[Any] = []
        sample_rate = 24000

        for chunk in chunks:
            try:
                samples, sr = kokoro.create(chunk, voice=voice, speed=speed, lang="en-us")
            except Exception as exc:
                if self.runtime_device != "cuda" or not self._is_cuda_oom_error(exc):
                    raise
                log.warning(
                    "kokoro_tts.cuda_oom_fallback_to_cpu",
                    chunk_chars=len(chunk),
                    error=str(exc).splitlines()[0],
                )
                kokoro = self._load_cpu_fallback()
                samples, sr = kokoro.create(chunk, voice=voice, speed=speed, lang="en-us")

            sample_rate = int(sr)
            parts.append(samples)

        combined = parts[0] if len(parts) == 1 else np.concatenate(parts)
        buf = io.BytesIO()
        sf.write(buf, combined, sample_rate, format="WAV")
        return buf.getvalue()

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        speed: float = 1.0,
        prosody: ProsodyHint | None = None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]:
        # Initialize model before acquiring local semaphore so runtime_device is known
        await asyncio.to_thread(self._load_model)
        local_sem = self._get_local_semaphore()
        async with local_sem:
            wav_bytes = await asyncio.to_thread(self._sync_create_wav, text, voice, speed)
            return wav_bytes, "wav"

    def unload(self) -> None:
        """Release ONNX session (and CUDA VRAM when running on GPU)."""
        with self._lock:
            self._kokoro = None
            self._session = None
            self._cpu_fallback_kokoro = None
            self._cpu_fallback_session = None
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


# ── Edge Neural TTS Provider (Free Cloud WebSocket) ──────────────────────────

class EdgeTTSProvider:
    """Async Microsoft Edge Read-Aloud neural TTS provider."""

    name = "edge"
    model_id = "edge-tts-neural"
    runtime_device = "cloud"

    def __init__(self, timeout_seconds: float = 30.0) -> None:
        self.timeout_seconds = timeout_seconds

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        speed: float = 1.0,
        prosody: ProsodyHint | None = None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]:
        import edge_tts  # type: ignore[import]

        pct = round((speed - 1.0) * 100)
        rate_str = f"{pct:+d}%"

        async def _stream() -> bytes:
            comm = edge_tts.Communicate(text, voice=voice, rate=rate_str)
            buf = io.BytesIO()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    buf.write(chunk["data"])
            data = buf.getvalue()
            if not data:
                raise RuntimeError("edge-tts returned empty audio stream")
            return data

        audio_bytes = await asyncio.wait_for(_stream(), timeout=self.timeout_seconds)
        return audio_bytes, "mp3"

    def unload(self) -> None:
        return None


# ── OpenAI TTS Provider (Cloud SLA) ──────────────────────────────────────────

class OpenAITTSProvider:
    """Async OpenAI `/v1/audio/speech` TTS provider."""

    name = "openai"
    runtime_device = "cloud"

    def __init__(
        self,
        api_key: str,
        *,
        model_id: str = "gpt-4o-mini-tts",
        base_url: str = "https://api.openai.com/v1",
        timeout_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAI TTS")
        self.api_key = api_key
        self.model_id = model_id
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._http_transport = http_transport

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        speed: float = 1.0,
        prosody: ProsodyHint | None = None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]:
        payload: dict[str, Any] = {
            "model": self.model_id,
            "input": text,
            "voice": voice,
            "speed": max(0.25, min(4.0, speed)),
            "response_format": "mp3",
        }
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds),
            transport=self._http_transport,
        ) as client:
            resp = await client.post(
                f"{self.base_url}/audio/speech",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            if not resp.content:
                raise RuntimeError("OpenAI TTS returned empty response body")
            return resp.content, "mp3"

    def unload(self) -> None:
        return None


# ── NVIDIA Magpie NIM TTS Provider ───────────────────────────────────────────

class NvidiaMagpieTTSProvider:
    """Async NVIDIA Riva/Magpie NIM REST `/v1/audio/synthesize` TTS provider."""

    name = "nvidia"
    model_id = "nvidia/magpie-tts-multilingual"
    runtime_device = "cloud"

    def __init__(
        self,
        api_key: str,
        tts_url: str,
        *,
        function_id: str = "",
        timeout_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("NVIDIA_API_KEY is required for NVIDIA Magpie TTS")
        if not tts_url:
            raise ValueError("NVIDIA_TTS_URL is required for NVIDIA Magpie TTS")
        self.api_key = api_key
        self.tts_url = tts_url.rstrip("/")
        self.function_id = function_id
        self.timeout_seconds = timeout_seconds
        self._http_transport = http_transport

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        speed: float = 1.0,
        prosody: ProsodyHint | None = None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if self.function_id:
            headers["NVCF-FUNCTION-ID"] = self.function_id

        endpoint = (
            self.tts_url
            if self.tts_url.endswith("/synthesize")
            else f"{self.tts_url}/v1/audio/synthesize"
        )
        form_data = {
            "text": text,
            "language": "en-US",
            "voice": voice,
            "encoding": "LINEAR_PCM",
            "sample_rate_hz": "24000",
        }
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds),
            transport=self._http_transport,
        ) as client:
            resp = await client.post(endpoint, headers=headers, data=form_data)
            resp.raise_for_status()
            if not resp.content:
                raise RuntimeError("NVIDIA Magpie TTS returned empty response body")
            return resp.content, "wav"

    def unload(self) -> None:
        return None


# ── Deterministic Mock TTS Provider (Tests / Offline Verification) ───────────

class MockTTSProvider:
    """
    Pure-stdlib synthetic PCM WAV generator calibrated to ~140 WPM word durations.
    Produces valid 24 kHz mono WAV audio suitable for real FFmpeg mixing tests.
    """

    name = "mock"
    model_id = "mock-sine-140wpm"
    runtime_device = "cpu"

    def __init__(self, sample_rate: int = 24000, wpm: float = 140.0) -> None:
        self.sample_rate = sample_rate
        self.wpm = wpm

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        speed: float = 1.0,
        prosody: ProsodyHint | None = None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]:
        words = max(1, len(text.split()))
        base_sec = words / ((self.wpm / 60.0) * max(0.5, speed))
        duration_sec = max(0.35, min(25.0, base_sec))

        freq = 220.0 if ("1" in voice or "heart" in voice or "ava" in voice.lower()) else 165.0
        n_frames = int(self.sample_rate * duration_sec)
        fade_frames = min(n_frames // 10, int(self.sample_rate * 0.02))

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)

            samples: list[int] = []
            for i in range(n_frames):
                env = 1.0
                if i < fade_frames:
                    env = i / max(1, fade_frames)
                elif i > n_frames - fade_frames:
                    env = (n_frames - i) / max(1, fade_frames)
                val = int(9000.0 * env * math.sin(2.0 * math.pi * freq * (i / self.sample_rate)))
                samples.append(val)

            wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))

        return buf.getvalue(), "wav"

    def unload(self) -> None:
        return None


# ── Provider Factory & Discovery ─────────────────────────────────────────────

def validate_tts_provider_config(
    provider: str,
    cfg: Settings | None = None,
) -> tuple[bool, str | None]:
    """Return (is_available, unavailable_reason) for a given TTS provider."""
    conf = cfg or settings
    if provider == "kokoro":
        return True, None
    if provider == "edge":
        return True, None
    if provider == "openai":
        if not conf.OPENAI_API_KEY:
            return False, "OPENAI_API_KEY is not configured"
        return True, None
    if provider == "nvidia":
        if not conf.NVIDIA_API_KEY:
            return False, "NVIDIA_API_KEY is not configured"
        if not conf.NVIDIA_TTS_URL:
            return False, "NVIDIA_TTS_URL is not configured"
        return True, None
    if provider == "mock":
        return True, None
    return False, f"Unsupported TTS provider '{provider}'"


def list_available_tts_models(cfg: Settings | None = None) -> list[TTSModelOption]:
    """Enumerate selectable TTS engines and runtime readiness for the UI."""
    conf = cfg or settings
    kokoro_runtime = (
        "Local GPU (CUDA)"
        if (conf.TTS_GPU_ENABLED or conf.TTS_DEVICE == "cuda")
        else "Local CPU (INT8)"
    )

    specs: list[tuple[TTSProviderName, str, str, str, str]] = [
        (
            "kokoro",
            conf.KOKORO_MODEL_ID,
            f"Kokoro-82M ({kokoro_runtime})",
            "Open-weights neural TTS with zero API cost and offline synthesis.",
            kokoro_runtime,
        ),
        (
            "edge",
            "edge-tts-neural",
            "Edge Neural TTS (Cloud)",
            "Zero local footprint Microsoft neural voices over async WebSocket.",
            "Cloud (Free)",
        ),
        (
            "openai",
            conf.OPENAI_TTS_MODEL,
            f"OpenAI TTS ({conf.OPENAI_TTS_MODEL})",
            "High-reliability commercial neural speech API (requires OPENAI_API_KEY).",
            "Cloud SLA",
        ),
        (
            "nvidia",
            "nvidia/magpie-tts-multilingual",
            "NVIDIA Magpie NIM",
            "NVIDIA Riva Magpie multilingual speech NIM (requires NVIDIA_TTS_URL).",
            "Cloud NIM",
        ),
    ]

    options: list[TTSModelOption] = []
    for provider_key, model_id, label, desc, runtime in specs:
        avail, reason = validate_tts_provider_config(provider_key, conf)
        options.append(
            TTSModelOption(
                provider=provider_key,
                model=model_id,
                label=label,
                description=desc,
                runtime=runtime,
                available=avail,
                unavailable_reason=reason,
                is_default=(provider_key == conf.TTS_PROVIDER),
                voices=resolve_voices_for_provider(provider_key, conf),
            )
        )
    return options


def create_tts_provider(
    provider_name: str | None = None,
    *,
    model_name: str | None = None,
    cfg: Settings | None = None,
) -> TTSProvider:
    """Instantiate the requested TTSProvider backend from settings."""
    conf = cfg or settings
    provider = (provider_name or conf.TTS_PROVIDER).lower()
    avail, reason = validate_tts_provider_config(provider, conf)
    if not avail:
        raise ValueError(reason or f"TTS provider '{provider}' is not available")

    if provider == "kokoro":
        return KokoroTTSProvider(
            model_id=model_name or conf.KOKORO_MODEL_ID,
            release_base_url=conf.KOKORO_RELEASE_BASE_URL,
            model_filename=conf.KOKORO_MODEL_FILENAME,
            voices_filename=conf.KOKORO_VOICES_FILENAME,
            cache_dir=conf.KOKORO_CACHE_DIR,
            model_path=conf.KOKORO_MODEL_PATH,
            voices_path=conf.KOKORO_VOICES_PATH,
            device=conf.TTS_DEVICE,
            gpu_mem_limit_mb=conf.TTS_GPU_MEM_LIMIT_MB,
            cpu_threads=conf.TTS_CPU_THREADS,
            local_cpu_concurrency=conf.TTS_LOCAL_CPU_CONCURRENCY,
            local_gpu_concurrency=conf.TTS_LOCAL_GPU_CONCURRENCY,
        )
    if provider == "edge":
        return EdgeTTSProvider(timeout_seconds=conf.TTS_TIMEOUT_SECONDS)
    if provider == "openai":
        return OpenAITTSProvider(
            api_key=conf.OPENAI_API_KEY,
            model_id=model_name or conf.OPENAI_TTS_MODEL,
            timeout_seconds=conf.TTS_TIMEOUT_SECONDS,
        )
    if provider == "nvidia":
        return NvidiaMagpieTTSProvider(
            api_key=conf.NVIDIA_API_KEY,
            tts_url=conf.NVIDIA_TTS_URL,
            function_id=conf.NVIDIA_TTS_FUNCTION_ID,
            timeout_seconds=conf.TTS_TIMEOUT_SECONDS,
        )
    if provider == "mock":
        return MockTTSProvider(wpm=conf.PODCAST_BASELINE_WPM)
    raise ValueError(f"Unsupported TTS provider: '{provider}'")


# ── Concurrent Synthesizer (asyncio.Semaphore(5)) ────────────────────────────

class ConcurrentTTSSynthesizer:
    """
    Synthesizes multi-turn podcast scripts concurrently bounded by asyncio.Semaphore(5).
    Failed turns retry independently without re-synthesizing completed turns.
    """

    def __init__(
        self,
        provider: TTSProvider | None = None,
        *,
        max_concurrency: int | None = None,
        max_retries_per_turn: int | None = None,
        retry_base_seconds: float = 0.5,
        voice_map: dict[str, str] | None = None,
    ) -> None:
        self.provider = provider or create_tts_provider()
        self.max_concurrency = (
            max_concurrency if max_concurrency is not None else settings.TTS_CONCURRENCY
        )
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        self.max_retries_per_turn = (
            max_retries_per_turn
            if max_retries_per_turn is not None
            else settings.TTS_MAX_RETRIES_PER_TURN
        )
        self.retry_base_seconds = max(0.0, retry_base_seconds)
        self.voice_map = voice_map or resolve_voices_for_provider(self.provider.name)

    async def _synthesize_turn_with_retry(
        self,
        *,
        turn_index: int,
        text: str,
        voice: str,
        speed: float,
        prosody: ProsodyHint | None,
    ) -> tuple[bytes, Literal["wav", "mp3"]]:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries_per_turn + 1):
            try:
                return await self.provider.synthesize(
                    text,
                    voice=voice,
                    speed=speed,
                    prosody=prosody,
                )
            except Exception as exc:
                last_exc = exc
                if attempt >= self.max_retries_per_turn:
                    break
                backoff = self.retry_base_seconds * (2**attempt) + random.uniform(0.0, 0.15)
                log.warning(
                    "tts_turn_retry",
                    provider=self.provider.name,
                    turn_index=turn_index,
                    attempt=attempt + 1,
                    backoff_sec=round(backoff, 3),
                    error=str(exc),
                )
                if backoff > 0:
                    await asyncio.sleep(backoff)

        assert last_exc is not None
        raise RuntimeError(
            f"TTS synthesis failed for turn {turn_index} after "
            f"{self.max_retries_per_turn + 1} attempts: {last_exc}"
        ) from last_exc

    async def synthesize_script(self, turns: Sequence[DialogueTurn]) -> list[TTSAudioClip]:
        """Synthesize all dialogue turns concurrently via asyncio.Semaphore(5)."""
        if not turns:
            return []

        if hasattr(self.provider, "prepare"):
            await self.provider.prepare()

        sem = asyncio.Semaphore(self.max_concurrency)

        async def _synth_one(turn: DialogueTurn) -> TTSAudioClip:
            voice = self.voice_map.get(turn.speaker) or resolve_voices_for_provider(
                self.provider.name
            )[turn.speaker]
            speed = pace_to_speed(turn.prosody.pace)
            async with sem:
                audio_bytes, fmt = await self._synthesize_turn_with_retry(
                    turn_index=turn.index,
                    text=turn.text,
                    voice=voice,
                    speed=speed,
                    prosody=turn.prosody,
                )
                return TTSAudioClip(
                    turn_index=turn.index,
                    speaker=turn.speaker,
                    audio_bytes=audio_bytes,
                    audio_format=fmt,
                )

        clips = await asyncio.gather(*(_synth_one(t) for t in turns))
        ordered = sorted(clips, key=lambda c: c.turn_index)
        log.info(
            "tts_synthesis.complete",
            provider=self.provider.name,
            runtime_device=getattr(self.provider, "runtime_device", "unknown"),
            turns=len(ordered),
            total_bytes=sum(len(c.audio_bytes) for c in ordered),
        )
        return ordered
