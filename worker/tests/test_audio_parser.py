"""
worker/tests/test_audio_parser.py
=================================
Tests for Audio Transcription Parser (faster-whisper and OpenAI Whisper fallback).
"""
from __future__ import annotations

import io
import os
import tempfile
from unittest.mock import MagicMock, patch
import pytest

from worker.ingestion.parsers.audio import AudioParser


def test_audio_parser_local_faster_whisper() -> None:
    """Test local faster-whisper transcription with mocked WhisperModel."""
    seg1 = MagicMock()
    seg1.start = 0.0
    seg1.end = 4.2
    seg1.text = " Welcome to the audio presentation on machine learning."

    seg2 = MagicMock()
    seg2.start = 4.2
    seg2.end = 9.8
    seg2.text = " Today we will analyze convolutional neural networks."

    mock_model = MagicMock()
    mock_model.transcribe.return_value = ([seg1, seg2], MagicMock())

    parser = AudioParser(cloud_fallback=False)

    with patch("worker.ingestion.parsers.audio.get_cached_whisper_model", return_value=mock_model):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            tf.write(b"fake-mp3-bytes")
            tf_path = tf.name

        try:
            blocks = parser.parse(tf_path, source_title="ML Lecture")
            assert len(blocks) == 1
            b = blocks[0]
            assert b.kind == "transcript"
            assert b.heading_path == ["ML Lecture"]
            assert "Welcome to the audio presentation" in b.text
            assert "convolutional neural networks." in b.text
            assert b.time_span == (0.0, 9.8)
            assert b.char_span == (0, len(b.text))
        finally:
            if os.path.exists(tf_path):
                os.remove(tf_path)


def test_audio_parser_segment_aggregation() -> None:
    """Test that long audio segments split into multiple blocks on sentence/duration bounds."""
    segments = []
    for i in range(6):
        seg = MagicMock()
        seg.start = float(i * 12)
        seg.end = float((i + 1) * 12)
        seg.text = f" Speech segment number {i} covering distributed architectures."
        segments.append(seg)

    mock_model = MagicMock()
    mock_model.transcribe.return_value = (segments, MagicMock())

    parser = AudioParser(target_group_duration=20.0, max_group_duration=35.0, cloud_fallback=False)

    with patch("worker.ingestion.parsers.audio.get_cached_whisper_model", return_value=mock_model):
        blocks = parser.parse(io.BytesIO(b"audio-data"), source_title="Distributed Systems")

        assert len(blocks) >= 2
        for idx, block in enumerate(blocks):
            assert block.kind == "transcript"
            assert block.time_span is not None
            assert block.time_span[0] < block.time_span[1]
            if idx > 0:
                prev = blocks[idx - 1]
                assert block.time_span[0] >= prev.time_span[0]
                assert block.char_span[0] >= prev.char_span[1] + 2


def test_audio_parser_cloud_fallback_when_local_fails() -> None:
    """Test automatic failover to OpenAI Whisper API when local transcription fails."""
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "text": "Full cloud transcript.",
        "segments": [
            {"start": 0.0, "end": 6.5, "text": "Cloud OpenAI Whisper transcription succeeded."},
            {"start": 6.5, "end": 14.0, "text": "All timestamp locators preserved accurately."},
        ],
    }
    mock_response.raise_for_status = MagicMock()

    mock_client_instance = MagicMock()
    mock_client_instance.post.return_value = mock_response

    mock_client_cls = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client_instance

    parser = AudioParser(cloud_fallback=True)

    with patch("worker.ingestion.parsers.audio.get_cached_whisper_model", side_effect=RuntimeError("CUDA OOM")), \
         patch("httpx.Client", mock_client_cls), \
         patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-key-audio"}):

        blocks = parser.parse(io.BytesIO(b"mock-audio-stream"), source_title="Podcast Episode")

        assert len(blocks) == 1
        b = blocks[0]
        assert b.kind == "transcript"
        assert "Cloud OpenAI Whisper transcription succeeded" in b.text
        assert b.time_span == (0.0, 14.0)
        # Verify httpx client was called with multipart form data targeting whisper-1
        mock_client_instance.post.assert_called_once()
        args, kwargs = mock_client_instance.post.call_args
        assert "audio/transcriptions" in args[0]
        assert kwargs["data"]["model"] == "whisper-1"
        assert kwargs["data"]["response_format"] == "verbose_json"
        assert kwargs["headers"]["Authorization"] == "Bearer sk-test-key-audio"


def test_audio_parser_cloud_fallback_toggle_via_kwarg() -> None:
    """Test explicit cloud_fallback=True forcing cloud path directly."""
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "segments": [
            {"start": 1.5, "end": 7.2, "text": "Forced cloud transcription output."}
        ]
    }
    mock_response.raise_for_status = MagicMock()

    mock_client_instance = MagicMock()
    mock_client_instance.post.return_value = mock_response
    mock_client_cls = MagicMock()
    mock_client_cls.return_value.__enter__.return_value = mock_client_instance

    parser = AudioParser(cloud_fallback=False)  # default is false

    with patch("httpx.Client", mock_client_cls), \
         patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-key", "WHISPER_FORCE_CLOUD": "true"}):

        blocks = parser.parse(b"audio-bytes", source_title="Forced Cloud")
        assert len(blocks) == 1
        assert "Forced cloud transcription" in blocks[0].text
        assert blocks[0].time_span == (1.5, 7.2)


def test_audio_parser_local_failure_without_cloud_key_raises() -> None:
    """When local fails and no cloud key is provided, parser must raise RuntimeError."""
    parser = AudioParser(cloud_fallback=False)

    with patch("worker.ingestion.parsers.audio.get_cached_whisper_model", side_effect=RuntimeError("Model error")), \
         patch.dict(os.environ, {}, clear=True):

        with pytest.raises(RuntimeError, match="Local audio transcription failed"):
            parser.parse(b"dummy-bytes")


def test_audio_parser_av_open_metadata_errors_compat() -> None:
    """Verify _ensure_av_open_compat strips unsupported metadata_errors kwarg on PyAV >= 18."""
    import types
    from worker.ingestion.parsers.audio import _ensure_av_open_compat

    def fake_av18_open(path, mode="r", **kwargs):
        if "metadata_errors" in kwargs:
            raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
        return ("opened", path, mode, kwargs)

    fake_av = types.SimpleNamespace(open=fake_av18_open)
    with patch.dict("sys.modules", {"av": fake_av}):
        _ensure_av_open_compat()
        result = fake_av.open("test.mp3", mode="r", metadata_errors="ignore")
        assert result == ("opened", "test.mp3", "r", {})
