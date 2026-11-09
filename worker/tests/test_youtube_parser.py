"""
worker/tests/test_youtube_parser.py
===================================
Tests for YouTube Transcript Parser and Video ID Extractor.
"""
from __future__ import annotations

import io
from unittest.mock import MagicMock, patch
import pytest

from worker.ingestion.parsers.youtube import (
    YouTubeTranscriptParser,
    extract_youtube_video_id,
)


def test_extract_youtube_video_id_valid_formats() -> None:
    """Test extracting video IDs across diverse URL variations and raw IDs."""
    expected_id = "dQw4w9WgXcQ"

    test_cases = [
        "dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "http://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/watch?v=dQw4w9WgXcQ&feature=share",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
        "https://youtu.be/dQw4w9WgXcQ",
        "http://youtu.be/dQw4w9WgXcQ?si=abcdef123",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://www.youtube.com/v/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ",
        "youtube.com/watch?v=dQw4w9WgXcQ",
        "youtu.be/dQw4w9WgXcQ",
    ]

    for tc in test_cases:
        extracted = extract_youtube_video_id(tc)
        assert extracted == expected_id, f"Failed for test case: {tc}"


def test_extract_youtube_video_id_invalid() -> None:
    """Invalid URLs or malformed IDs must raise ValueError."""
    invalid_cases = [
        "",
        "   ",
        "https://example.com/video.mp4",
        "https://youtube.com/watch?v=short",  # Not 11 chars
        "https://vimeo.com/12345678",
    ]
    for ic in invalid_cases:
        with pytest.raises(ValueError):
            extract_youtube_video_id(ic)


def test_youtube_parser_parse_with_modern_api() -> None:
    """Test transcript parsing and snippet aggregation using modern fetch() method."""
    mock_snippets = [
        {"text": "Welcome to our video tutorial on artificial intelligence.", "start": 0.0, "duration": 4.5},
        {"text": "Today we will explore neural networks and deep learning.", "start": 4.5, "duration": 5.0},
        {"text": "Let us start with perception.", "start": 9.5, "duration": 3.0},
    ]

    mock_fetched = MagicMock()
    mock_fetched.to_raw_data.return_value = mock_snippets

    parser = YouTubeTranscriptParser(target_group_duration=20.0, max_group_duration=40.0)

    with patch("worker.ingestion.parsers.youtube.YouTubeTranscriptApi") as mock_api_cls:
        mock_instance = MagicMock()
        mock_instance.fetch.return_value = mock_fetched
        mock_api_cls.return_value = mock_instance

        blocks = parser.parse(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            source_title="AI Tutorial",
        )

        assert len(blocks) == 1
        block = blocks[0]
        assert block.kind == "transcript"
        assert block.heading_path == ["AI Tutorial"]
        assert "Welcome to our video tutorial" in block.text
        assert "perception." in block.text
        assert block.time_span == (0.0, 12.5)
        assert block.char_span == (0, len(block.text))


def test_youtube_parser_snippet_aggregation_and_locators() -> None:
    """Verify snippets exceeding group duration split into multiple blocks with monotonic char_spans."""
    # Create 8 snippets, 10s each = 80s total
    mock_snippets = [
        {"text": f"Caption snippet number {i}.", "start": float(i * 10), "duration": 8.0}
        for i in range(8)
    ]

    mock_fetched = MagicMock()
    mock_fetched.to_raw_data.return_value = mock_snippets

    parser = YouTubeTranscriptParser(target_group_duration=25.0, max_group_duration=35.0)

    with patch("worker.ingestion.parsers.youtube.YouTubeTranscriptApi") as mock_api_cls:
        mock_instance = MagicMock()
        mock_instance.fetch.return_value = mock_fetched
        mock_api_cls.return_value = mock_instance

        blocks = parser.parse("dQw4w9WgXcQ", source_title="Long Video")

        assert len(blocks) >= 2
        for i, b in enumerate(blocks):
            assert b.kind == "transcript"
            assert b.time_span is not None
            assert b.time_span[0] < b.time_span[1]
            assert b.char_span is not None
            assert b.char_span[0] < b.char_span[1]
            if i > 0:
                prev_b = blocks[i - 1]
                assert b.time_span[0] >= prev_b.time_span[0]
                # Character offset must be strictly monotonic accounting for \n\n
                assert b.char_span[0] >= prev_b.char_span[1] + 2


def test_youtube_parser_fallback_to_list() -> None:
    """Test fallback to transcript list when direct fetch raises an exception."""
    mock_snippets = [
        {"text": "Auto-generated captions retrieved via listing.", "start": 1.0, "duration": 4.0}
    ]

    mock_fetched = MagicMock()
    mock_fetched.to_raw_data.return_value = mock_snippets

    mock_transcript = MagicMock()
    mock_transcript.fetch.return_value = mock_fetched

    mock_transcript_list = MagicMock()
    mock_transcript_list.find_transcript.side_effect = Exception("Not found")
    mock_transcript_list.find_generated_transcript.return_value = mock_transcript

    parser = YouTubeTranscriptParser()

    with patch("worker.ingestion.parsers.youtube.YouTubeTranscriptApi") as mock_api_cls:
        mock_instance = MagicMock()
        # First direct fetch fails
        mock_instance.fetch.side_effect = Exception("No direct transcript")
        mock_instance.list.return_value = mock_transcript_list
        mock_api_cls.return_value = mock_instance

        blocks = parser.parse("https://youtu.be/dQw4w9WgXcQ")
        assert len(blocks) == 1
        assert "Auto-generated captions" in blocks[0].text
        assert blocks[0].time_span == (1.0, 5.0)


def test_youtube_parser_bytes_input() -> None:
    """Test accepting raw bytes containing the YouTube URL or video ID."""
    mock_snippets = [
        {"text": "Testing bytes stream input parsing.", "start": 0.0, "duration": 3.0}
    ]

    mock_fetched = MagicMock()
    mock_fetched.to_raw_data.return_value = mock_snippets

    parser = YouTubeTranscriptParser()

    with patch("worker.ingestion.parsers.youtube.YouTubeTranscriptApi") as mock_api_cls:
        mock_instance = MagicMock()
        mock_instance.fetch.return_value = mock_fetched
        mock_api_cls.return_value = mock_instance

        raw_bytes = b"https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        blocks = parser.parse(raw_bytes)
        assert len(blocks) == 1
        assert blocks[0].text == "Testing bytes stream input parsing."
