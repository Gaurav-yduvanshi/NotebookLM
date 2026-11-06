"""
worker/tests/test_events.py
===========================
Tests for Redis Stream event publishing and progress calculations.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from worker.ingestion.events import publish_source_event


def test_publish_source_event_progress() -> None:
    """Verify source.progress event format, percentage calculation, and Redis xadd call."""
    mock_redis = MagicMock()
    mock_redis.xadd.return_value = "1717148000-0"

    with patch("worker.ingestion.events.get_redis_client", return_value=mock_redis):
        event_id = publish_source_event(
            source_id="test-source-123",
            event="source.progress",
            status="parsing",
            processed_units=25,
            total_units=100,
        )

        assert event_id == "1717148000-0"
        mock_redis.xadd.assert_called_once()
        args, kwargs = mock_redis.xadd.call_args
        stream_key = args[0]
        fields = args[1]

        assert stream_key == "source:events:test-source-123"
        assert fields["event"] == "source.progress"

        data = json.loads(fields["data"])
        assert data["source_id"] == "test-source-123"
        assert data["status"] == "parsing"
        assert data["processed_units"] == 25
        assert data["total_units"] == 100
        assert data["percent"] == 25.0

        # Check 24-hour expiration was set
        mock_redis.expire.assert_called_once_with(stream_key, 86400)


def test_publish_source_event_ready() -> None:
    """Verify source.ready terminal event format."""
    mock_redis = MagicMock()
    mock_redis.xadd.return_value = "1717148025-0"

    with patch("worker.ingestion.events.get_redis_client", return_value=mock_redis):
        event_id = publish_source_event(
            source_id="test-source-123",
            event="source.ready",
            total_chunks=142,
        )

        assert event_id == "1717148025-0"
        data = json.loads(mock_redis.xadd.call_args[0][1]["data"])
        assert data["status"] == "ready"
        assert data["total_chunks"] == 142


def test_publish_source_event_failed() -> None:
    """Verify source.failed terminal event format."""
    mock_redis = MagicMock()
    mock_redis.xadd.return_value = "1717148030-0"

    with patch("worker.ingestion.events.get_redis_client", return_value=mock_redis):
        event_id = publish_source_event(
            source_id="test-source-123",
            event="source.failed",
            error="Password-protected PDF cannot be parsed.",
        )

        assert event_id == "1717148030-0"
        data = json.loads(mock_redis.xadd.call_args[0][1]["data"])
        assert data["status"] == "failed"
        assert "Password-protected PDF" in data["error"]

