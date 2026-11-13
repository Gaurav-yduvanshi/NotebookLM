"""
worker/ingestion/parsers/audio.py
=================================
Audio Transcription Parser using `faster-whisper` with Cloud OpenAI Whisper Fallback.

Features:
- Multi-Format Audio Support: Ingests MP3, WAV, M4A, OGG, FLAC, and AAC audio files.
- Local High-Performance Transcription: Uses `faster-whisper` (CTranslate2 INT8 CPU/CUDA)
  with lazy singleton model caching to avoid reloading model weights on every Celery task.
- Cloud OpenAI Whisper API Fallback Toggle:
  - Enabled via `WHISPER_CLOUD_FALLBACK=true`, `WHISPER_USE_CLOUD=true`, or `cloud_fallback=True`.
  - Automatic graceful failover to OpenAI `whisper-1` (verbose_json with segment timestamps)
    if local model loading or inference fails and `OPENAI_API_KEY` is present.
- Natural Transcript Chunking: Aggregates granular speech segments into coherent paragraph
  blocks (~30–60s) guided by sentence boundaries and speech pauses.
- Second-Level Locators: Annotates each block with exact `time_span = (start_sec, end_sec)`
  and monotonic document-level `char_span = (char_start, char_end)`.
"""
from __future__ import annotations

import io
import mimetypes
import os
import re
import tempfile
import threading
from typing import Any, Sequence

import httpx
import structlog

try:
    import faster_whisper
    from faster_whisper import WhisperModel
    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    faster_whisper = None  # type: ignore[assignment]
    WhisperModel = None  # type: ignore[assignment]
    FASTER_WHISPER_AVAILABLE = False


def _ensure_av_open_compat() -> None:
    """
    Compatibility fix for faster-whisper with PyAV >= 18:
    PyAV 18+ removed `metadata_errors` from `av.open()`, which faster-whisper 1.2.1 still passes.
    """
    try:
        import av

        if getattr(av.open, "_is_compat_av_open", False):
            return

        _orig_av_open = av.open

        def _compat_av_open(*args: Any, **kwargs: Any) -> Any:
            try:
                return _orig_av_open(*args, **kwargs)
            except TypeError as err:
                if "metadata_errors" in str(err) and "metadata_errors" in kwargs:
                    kwargs.pop("metadata_errors", None)
                    return _orig_av_open(*args, **kwargs)
                raise

        _compat_av_open._is_compat_av_open = True  # type: ignore[attr-defined]
        av.open = _compat_av_open  # type: ignore[assignment]
    except Exception:
        pass


_ensure_av_open_compat()

from worker.ingestion.models import Block
from worker.ingestion.parsers.base import BaseParser, register_parser

log = structlog.get_logger(__name__)

AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")

AUDIO_MIME_TYPES = (
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/wave",
    "audio/x-wav",
    "audio/x-pn-wav",
    "audio/m4a",
    "audio/x-m4a",
    "audio/mp4",
    "audio/ogg",
    "audio/vorbis",
    "audio/flac",
    "audio/x-flac",
    "audio/aac",
    "audio/x-aac",
)

# Global lock & singleton cache for the local faster-whisper model
_model_lock = threading.Lock()
_cached_whisper_model: Any | None = None
_cached_model_key: tuple[str, str, str] | None = None


def get_cached_whisper_model(
    model_size: str = "base",
    device: str = "cpu",
    compute_type: str = "int8",
) -> Any:
    """
    Get or initialize a thread-safe cached instance of WhisperModel.
    Avoids re-allocating CTranslate2 model memory on every Celery ingestion job.
    """
    global _cached_whisper_model, _cached_model_key

    if not FASTER_WHISPER_AVAILABLE:
        raise RuntimeError("faster-whisper is not installed. Install via `pip install faster-whisper`.")

    key = (model_size, device, compute_type)
    if _cached_whisper_model is not None and _cached_model_key == key:
        return _cached_whisper_model

    with _model_lock:
        if _cached_whisper_model is not None and _cached_model_key == key:
            return _cached_whisper_model

        log.info(
            "whisper_model.loading",
            model_size=model_size,
            device=device,
            compute_type=compute_type,
        )
        model = WhisperModel(
            model_size_or_path=model_size,
            device=device,
            compute_type=compute_type,
        )
        _cached_whisper_model = model
        _cached_model_key = key
        log.info("whisper_model.loaded", key=key)
        return _cached_whisper_model


@register_parser(
    "audio",
    extensions=list(AUDIO_EXTENSIONS),
    mime_types=list(AUDIO_MIME_TYPES),
)
class AudioParser(BaseParser):
    """
    Parser for audio files using local faster-whisper or cloud OpenAI Whisper API.
    Extracts timestamped speech segments into structured Blocks.
    """

    name = "audio"
    supported_types = ("audio",)
    supported_extensions = AUDIO_EXTENSIONS
    supported_mime_types = AUDIO_MIME_TYPES

    def __init__(
        self,
        model_size: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
        cloud_fallback: bool | None = None,
        target_group_duration: float = 30.0,
        max_group_duration: float = 60.0,
        max_pause_gap: float = 2.5,
    ) -> None:
        self.model_size = model_size or os.getenv("WHISPER_MODEL_SIZE", "base")
        self.device = device or os.getenv("WHISPER_DEVICE", "cpu")
        self.compute_type = compute_type or os.getenv("WHISPER_COMPUTE_TYPE", "int8")

        # Cloud fallback toggle from env or param
        env_fallback = os.getenv("WHISPER_CLOUD_FALLBACK", "").lower() in ("true", "1", "yes")
        env_use_cloud = os.getenv("WHISPER_USE_CLOUD", "").lower() in ("true", "1", "yes")
        self.cloud_fallback_enabled = (
            cloud_fallback if cloud_fallback is not None else (env_fallback or env_use_cloud)
        )

        self.target_group_duration = target_group_duration
        self.max_group_duration = max_group_duration
        self.max_pause_gap = max_pause_gap

    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """
        Transcribe audio source into an ordered sequence of timestamped Blocks.

        Args:
            source: Local filesystem path, raw audio bytes, or BytesIO stream.
            **kwargs:
                source_title: Document title to anchor section headings.
                cloud_fallback: Override instance cloud fallback toggle.
                language: Optional BCP-47 / ISO language code (e.g. 'en', 'es').
                beam_size: Beam search width for faster-whisper (default 5).

        Returns:
            list[Block]: Extracted paragraph blocks with `time_span=(start, end)` and `char_span`.
        """
        source_title = kwargs.get("source_title") or "Audio Recording"
        use_cloud = kwargs.get("cloud_fallback", self.cloud_fallback_enabled)
        language = kwargs.get("language")

        # If source is bytes or BytesIO, save to a temporary file
        temp_audio_file = None
        if isinstance(source, (bytes, io.BytesIO)):
            raw_bytes = self.coerce_to_bytes(source)
            suffix = kwargs.get("file_ext", ".mp3")
            temp_file = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
            temp_file.write(raw_bytes)
            temp_file.flush()
            temp_file.close()
            audio_path = temp_file.name
            temp_audio_file = audio_path
        elif isinstance(source, str):
            if not os.path.exists(source):
                raise FileNotFoundError(f"Audio file not found: {source}")
            audio_path = source
        else:
            raise TypeError(f"Unsupported audio source type: {type(source)!r}")

        try:
            segments: list[dict[str, Any]] = []

            # Check if cloud transcription is explicitly forced
            force_cloud = os.getenv("WHISPER_FORCE_CLOUD", "").lower() in ("true", "1", "yes")
            if force_cloud or (use_cloud and not FASTER_WHISPER_AVAILABLE):
                log.info("audio_transcription.using_cloud_direct", audio_path=audio_path)
                segments = self._transcribe_cloud(audio_path, language=language)
            else:
                try:
                    # Attempt local faster-whisper transcription
                    log.info("audio_transcription.using_local", audio_path=audio_path, model_size=self.model_size)
                    segments = self._transcribe_local(
                        audio_path=audio_path,
                        language=language,
                        beam_size=kwargs.get("beam_size", 5),
                    )
                except Exception as local_err:
                    log.warning(
                        "audio_transcription.local_failed",
                        error=str(local_err),
                        fallback_enabled=use_cloud,
                    )
                    # Attempt cloud fallback if enabled or if OPENAI_API_KEY is present
                    api_key = os.getenv("OPENAI_API_KEY")
                    if use_cloud or api_key:
                        log.info("audio_transcription.falling_back_to_cloud", audio_path=audio_path)
                        segments = self._transcribe_cloud(audio_path, language=language)
                    else:
                        raise RuntimeError(
                            f"Local audio transcription failed and cloud fallback is disabled: {local_err}"
                        ) from local_err

            if not segments:
                log.warning("audio_transcription.empty_transcript", audio_path=audio_path)
                return []

            blocks = self._aggregate_segments(
                segments=segments,
                source_title=source_title,
            )
            log.info("audio_transcription.parsed", audio_path=audio_path, block_count=len(blocks))
            return blocks

        finally:
            if temp_audio_file and os.path.exists(temp_audio_file):
                try:
                    os.remove(temp_audio_file)
                except Exception:
                    pass

    def _transcribe_local(
        self,
        audio_path: str,
        language: str | None = None,
        beam_size: int = 5,
    ) -> list[dict[str, Any]]:
        """Run speech recognition locally using faster-whisper."""
        _ensure_av_open_compat()
        model = get_cached_whisper_model(
            model_size=self.model_size,
            device=self.device,
            compute_type=self.compute_type,
        )

        segments_iter, info = model.transcribe(
            audio=audio_path,
            language=language,
            beam_size=beam_size,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=500),
        )

        results: list[dict[str, Any]] = []
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if text:
                results.append(
                    {
                        "start": float(seg.start),
                        "end": float(seg.end),
                        "text": text,
                    }
                )
        return results

    def _transcribe_cloud(
        self,
        audio_path: str,
        language: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Transcribe audio via OpenAI Whisper API (`whisper-1`) using HTTP multipart request.
        Requests `response_format='verbose_json'` to extract second-level segment timestamps.
        """
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError(
                "OPENAI_API_KEY environment variable is required for cloud Whisper transcription."
            )

        api_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/audio/transcriptions"
        filename = os.path.basename(audio_path)

        data: dict[str, Any] = {
            "model": "whisper-1",
            "response_format": "verbose_json",
            "timestamp_granularities[]": "segment",
        }
        if language:
            data["language"] = language

        with open(audio_path, "rb") as f:
            file_bytes = f.read()

        mime_type = mimetypes.guess_type(filename)[0] or "audio/mpeg"
        files = {
            "file": (filename, file_bytes, mime_type),
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
        }

        with httpx.Client(timeout=120.0) as client:
            resp = client.post(api_url, headers=headers, data=data, files=files)
            resp.raise_for_status()
            payload = resp.json()

        segments = payload.get("segments") or []
        results: list[dict[str, Any]] = []
        for s in segments:
            text = (s.get("text") or "").strip()
            if text:
                results.append(
                    {
                        "start": float(s.get("start", 0.0)),
                        "end": float(s.get("end", 0.0)),
                        "text": text,
                    }
                )

        # Fallback if verbose_json didn't return segments but returned full text
        if not results and payload.get("text"):
            results.append(
                {
                    "start": 0.0,
                    "end": 0.0,
                    "text": payload["text"].strip(),
                }
            )

        return results

    def _aggregate_segments(
        self,
        segments: list[dict[str, Any]],
        source_title: str,
    ) -> list[Block]:
        """
        Aggregate fine-grained speech segments into structured Blocks with second-level
        time spans and monotonic character spans.
        """
        heading_path = [source_title]
        blocks: list[Block] = []

        curr_texts: list[str] = []
        curr_start: float | None = None
        curr_end: float | None = None

        running_char_offset = 0

        def _flush_group() -> None:
            nonlocal running_char_offset, curr_texts, curr_start, curr_end
            if not curr_texts or curr_start is None or curr_end is None:
                return

            block_text = " ".join(curr_texts).strip()
            block_text = re.sub(r"\s+", " ", block_text)
            if not block_text:
                curr_texts = []
                curr_start = None
                curr_end = None
                return

            text_len = len(block_text)
            char_span = (running_char_offset, running_char_offset + text_len)
            time_span = (round(curr_start, 2), round(curr_end, 2))

            blocks.append(
                Block(
                    text=block_text,
                    kind="transcript",
                    heading_path=heading_path,
                    char_span=char_span,
                    time_span=time_span,
                )
            )

            running_char_offset += text_len + 2  # Double newline separator between blocks
            curr_texts = []
            curr_start = None
            curr_end = None

        terminal_punctuation = (".", "!", "?", "...", "。", "！", "？")

        for s in segments:
            text = (s.get("text") or "").strip()
            if not text:
                continue

            s_start = float(s.get("start", 0.0))
            s_end = float(s.get("end", s_start))

            if curr_start is None:
                curr_start = s_start
                curr_end = s_end
                curr_texts.append(text)
                continue

            gap = s_start - (curr_end if curr_end is not None else s_start)
            accum_duration = s_end - curr_start
            prev_ended_sentence = curr_texts[-1].endswith(terminal_punctuation) if curr_texts else False

            should_break = (
                accum_duration >= self.max_group_duration
                or (accum_duration >= self.target_group_duration and prev_ended_sentence)
                or (gap >= self.max_pause_gap and accum_duration >= 10.0)
            )

            if should_break:
                _flush_group()
                curr_start = s_start
                curr_end = s_end
                curr_texts.append(text)
            else:
                curr_end = max(curr_end, s_end)
                curr_texts.append(text)

        _flush_group()
        return blocks
