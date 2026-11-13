"""
worker/ingestion/parsers/youtube.py
===================================
YouTube Transcript Ingestion Parser using `youtube-transcript-api`.

Features:
- Robust Video ID Extraction: Handles standard watch URLs, short URLs (youtu.be),
  embed URLs, shorts, live streams, query parameters, and raw 11-char IDs.
- Dual-Version Transcript Fetching: Compatible with both modern `youtube-transcript-api>=1.0`
  (`YouTubeTranscriptApi().fetch(...)` and `.list(...)`) and legacy class-level `get_transcript`.
- Multi-Language & Auto-Caption Fallback: Prefers English ('en', 'en-US', 'en-GB'),
  then auto-generated captions, then falls back to any available transcript language.
- Intelligent Snippet Aggregation: Groups brief (1–5s) caption fragments into coherent
  paragraph blocks (~30–60s) broken along natural punctuation and pause boundaries.
- Second-Level Locators: Computes exact `time_span = (start_sec, end_sec)` and monotonic
  `char_span = (char_start, char_end)` for direct player seek navigation and citations.
"""
from __future__ import annotations

import io
import os
import re
from typing import Any, Sequence
from urllib.parse import parse_qs, urlparse

try:
    import youtube_transcript_api
    from youtube_transcript_api import (
        IpBlocked,
        NoTranscriptFound,
        RequestBlocked,
        TranscriptsDisabled,
        VideoUnavailable,
        YouTubeTranscriptApi,
    )
    YOUTUBE_API_AVAILABLE = True
except ImportError:
    youtube_transcript_api = None  # type: ignore[assignment]
    YouTubeTranscriptApi = None  # type: ignore[assignment]
    IpBlocked = Exception  # type: ignore[assignment, misc]
    NoTranscriptFound = Exception  # type: ignore[assignment, misc]
    RequestBlocked = Exception  # type: ignore[assignment, misc]
    TranscriptsDisabled = Exception  # type: ignore[assignment, misc]
    VideoUnavailable = Exception  # type: ignore[assignment, misc]
    YOUTUBE_API_AVAILABLE = False

import structlog

from worker.ingestion.models import Block
from worker.ingestion.parsers.base import BaseParser, register_parser

log = structlog.get_logger(__name__)

# Regex for standard 11-character YouTube video IDs
YOUTUBE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{11}$")

# Common YouTube URL patterns
WATCH_PATH_PATTERN = re.compile(r"^/(?:watch|v|embed|shorts|live)/([a-zA-Z0-9_-]{11})")


def extract_youtube_video_id(url_or_id: str) -> str:
    """
    Extract an 11-character YouTube video ID from a URL or raw ID string.

    Supported patterns:
    - Raw ID: 'dQw4w9WgXcQ'
    - Watch URL: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
    - Short URL: 'https://youtu.be/dQw4w9WgXcQ'
    - Embed URL: 'https://www.youtube.com/embed/dQw4w9WgXcQ'
    - Shorts URL: 'https://www.youtube.com/shorts/dQw4w9WgXcQ'
    - Live URL: 'https://www.youtube.com/live/dQw4w9WgXcQ'
    - Mobile / with query params: 'https://m.youtube.com/watch?v=dQw4w9WgXcQ&feature=share&t=42s'

    Raises:
        ValueError: If a valid 11-character YouTube video ID cannot be determined.
    """
    clean = (url_or_id or "").strip()
    if not clean:
        raise ValueError("Empty YouTube URL or video ID provided")

    # Direct match for 11-char ID
    if YOUTUBE_ID_PATTERN.match(clean):
        return clean

    # Parse URL
    if not clean.startswith(("http://", "https://")):
        # Could be 'youtube.com/watch?v=...' or 'youtu.be/...'
        clean = "https://" + clean

    parsed = urlparse(clean)
    netloc = parsed.netloc.lower()

    # youtu.be/<id>
    if "youtu.be" in netloc:
        path_parts = parsed.path.strip("/").split("/")
        if path_parts and YOUTUBE_ID_PATTERN.match(path_parts[0]):
            return path_parts[0]

    # youtube.com or m.youtube.com
    if "youtube.com" in netloc:
        # Check query param 'v'
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            vid = qs["v"][0]
            if YOUTUBE_ID_PATTERN.match(vid):
                return vid

        # Check path: /embed/<id>, /v/<id>, /shorts/<id>, /live/<id>
        match = WATCH_PATH_PATTERN.match(parsed.path)
        if match:
            return match.group(1)

        path_parts = parsed.path.strip("/").split("/")
        if len(path_parts) >= 2 and path_parts[0] in ("embed", "v", "shorts", "live"):
            if YOUTUBE_ID_PATTERN.match(path_parts[1]):
                return path_parts[1]

    raise ValueError(f"Unable to extract a valid YouTube video ID from: {url_or_id}")


@register_parser("youtube")
class YouTubeTranscriptParser(BaseParser):
    """
    Parser for YouTube video transcripts.

    Extracts timestamped captions via `youtube-transcript-api` and groups them
    into coherent paragraph blocks with exact `time_span` (seconds) and monotonic
    `char_span` locators.
    """

    name = "youtube"
    supported_types = ("youtube",)
    supported_extensions = (".youtube",)
    supported_mime_types = ("text/vnd.youtube.transcript",)

    def __init__(
        self,
        default_languages: Sequence[str] = ("en", "en-US", "en-GB"),
        target_group_duration: float = 30.0,
        max_group_duration: float = 60.0,
        max_pause_gap: float = 2.5,
    ) -> None:
        self.default_languages = tuple(default_languages)
        self.target_group_duration = target_group_duration
        self.max_group_duration = max_group_duration
        self.max_pause_gap = max_pause_gap

    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """
        Fetch and parse YouTube transcript into structured Blocks with second-level locators.

        Args:
            source: YouTube video URL, 11-char video ID, or bytes containing URL/ID.
            **kwargs:
                video_id: Optional explicit video ID.
                source_title: Optional title of the video / source for heading paths.
                languages: Sequence of language codes to try (default: en, en-US, en-GB).

        Returns:
            list[Block]: Extracted paragraph blocks with `time_span=(start, end)` and `char_span`.
        """
        if not YOUTUBE_API_AVAILABLE:
            raise RuntimeError(
                "youtube-transcript-api is not installed. Install via `pip install youtube-transcript-api`."
            )

        # Resolve raw source string
        if isinstance(source, bytes):
            source_str = source.decode("utf-8", errors="replace").strip()
        elif isinstance(source, io.BytesIO):
            source_str = source.getvalue().decode("utf-8", errors="replace").strip()
        else:
            source_str = str(source).strip()

        video_id = kwargs.get("video_id") or extract_youtube_video_id(source_str)
        source_title = kwargs.get("source_title") or f"YouTube Video ({video_id})"
        languages = tuple(kwargs.get("languages") or self.default_languages)

        log.info("youtube_transcript.fetching", video_id=video_id, languages=languages)
        snippets = self._fetch_snippets(video_id=video_id, languages=languages)

        if not snippets:
            log.warning("youtube_transcript.empty", video_id=video_id)
            return []

        blocks = self._aggregate_snippets(
            snippets=snippets,
            source_title=source_title,
            video_id=video_id,
        )
        log.info("youtube_transcript.parsed", video_id=video_id, block_count=len(blocks))
        return blocks

    def _fetch_snippets(
        self,
        video_id: str,
        languages: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        """
        Fetch transcript snippets using YouTubeTranscriptApi.
        Supports both modern (v1.0+) and legacy interfaces, with robust fallback.
        """
        proxy_url = os.getenv("YOUTUBE_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
        proxy_config = None
        if proxy_url:
            try:
                from youtube_transcript_api.proxies import GenericProxyConfig
                proxy_config = GenericProxyConfig(http_url=proxy_url, https_url=proxy_url)
                log.info("youtube_proxy_configured", proxy=proxy_url)
            except Exception as pe:
                log.warning("youtube_proxy_config_failed", error=str(pe))

        api_obj = (
            YouTubeTranscriptApi(proxy_config=proxy_config)
            if callable(YouTubeTranscriptApi)
            else None
        )

        ip_blocked_exc: Exception | None = None

        # 1. Try modern instance .fetch() or legacy class .get_transcript()
        try:
            if api_obj and hasattr(api_obj, "fetch"):
                fetched = api_obj.fetch(video_id, languages=languages)
                if hasattr(fetched, "to_raw_data"):
                    return fetched.to_raw_data()
                return [
                    {"text": s.text, "start": s.start, "duration": s.duration}
                    for s in fetched
                ]
            elif hasattr(YouTubeTranscriptApi, "get_transcript"):
                return YouTubeTranscriptApi.get_transcript(video_id, languages=list(languages))
        except (IpBlocked, RequestBlocked) as exc:
            log.warning("direct_transcript_fetch_ip_blocked", video_id=video_id, error=str(exc))
            ip_blocked_exc = exc
        except (NoTranscriptFound, TranscriptsDisabled, VideoUnavailable) as exc:
            log.info("direct_transcript_fetch_miss", video_id=video_id, error=str(exc))
        except Exception as exc:
            log.warning("direct_transcript_fetch_error", video_id=video_id, error=str(exc))

        # 2. Try listing transcripts to find auto-generated or alternative language
        try:
            transcript_list = None
            if api_obj and hasattr(api_obj, "list"):
                transcript_list = api_obj.list(video_id)
            elif hasattr(YouTubeTranscriptApi, "list_transcripts"):
                transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)

            if transcript_list:
                # Try finding manually created or generated transcript matching languages
                selected_transcript = None
                try:
                    selected_transcript = transcript_list.find_transcript(list(languages))
                except Exception:
                    pass

                # If not found, try finding any generated transcript
                if not selected_transcript:
                    try:
                        selected_transcript = transcript_list.find_generated_transcript(list(languages))
                    except Exception:
                        pass

                # If still not found, take the first available transcript
                if not selected_transcript:
                    for t in transcript_list:
                        selected_transcript = t
                        break

                if selected_transcript:
                    fetched = selected_transcript.fetch()
                    if hasattr(fetched, "to_raw_data"):
                        return fetched.to_raw_data()
                    elif isinstance(fetched, list):
                        return fetched
                    return [
                        {"text": s.text, "start": s.start, "duration": s.duration}
                        for s in fetched
                    ]
        except (IpBlocked, RequestBlocked) as exc:
            log.warning("list_transcripts_ip_blocked", video_id=video_id, error=str(exc))
            ip_blocked_exc = exc
        except Exception as exc:
            log.warning("list_transcripts_failed", video_id=video_id, error=str(exc))

        if ip_blocked_exc is not None:
            raise RuntimeError(
                f"YouTube is blocking requests from this IP (datacenter/rate-limit detection). "
                f"To ingest this video, set YOUTUBE_PROXY in your .env, or upload the audio directly "
                f"(.mp3/.wav/.m4a) to transcribe with local faster-whisper."
            ) from ip_blocked_exc

        raise RuntimeError(f"Could not retrieve any transcript for YouTube video {video_id}")

    def _aggregate_snippets(
        self,
        snippets: list[dict[str, Any]],
        source_title: str,
        video_id: str,
    ) -> list[Block]:
        """
        Aggregate raw caption snippets into natural paragraph blocks with second-level locators.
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
            # Clean up YouTube transcript artifact characters (newlines, multiple spaces)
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

            running_char_offset += text_len + 2  # Account for double newline separator
            curr_texts = []
            curr_start = None
            curr_end = None

        terminal_punctuation = (".", "!", "?", "...", "。", "！", "？")

        for snip in snippets:
            raw_text = (snip.get("text") or "").strip()
            if not raw_text:
                continue

            s_start = float(snip.get("start", 0.0))
            s_dur = float(snip.get("duration", 0.0))
            s_end = s_start + s_dur

            if curr_start is None:
                curr_start = s_start
                curr_end = s_end
                curr_texts.append(raw_text)
                continue

            # Calculate time gap and duration
            gap = s_start - (curr_end if curr_end is not None else s_start)
            accum_duration = s_end - curr_start

            # Check if previous snippet ended with sentence-ending punctuation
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
                curr_texts.append(raw_text)
            else:
                curr_end = max(curr_end, s_end)
                curr_texts.append(raw_text)

        _flush_group()
        return blocks
