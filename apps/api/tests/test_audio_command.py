"""
apps/api/tests/test_audio_command.py
=====================================
Tests for Day 20 Chat-to-Audio Command Parser and SSE artifact dispatch:
- Distinguishes explicit podcast/audio creation commands from Q&A about audio files
- Extracts TTS provider, duration, style, and user rules
- POST /notebooks/{id}/chat emits `artifact_created` SSE event and dispatches audio job
- Refuses cleanly when user explicitly asks for an unconfigured provider (no silent switch)
"""
from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from app.core.config import settings
from app.main import app
from app.models.orm import Message, Source
from app.rag.audio_command import AudioCommandParser, is_audio_generation_command
from app.routers.chat import get_chat_service
from app.services.chat_service import ChatService
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    current_event = "message"
    for line in raw_body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("event:"):
            current_event = line.replace("event:", "").strip()
        elif line.startswith("data:"):
            data_str = line.replace("data:", "").strip()
            events.append((current_event, json.loads(data_str)))
            current_event = "message"
    return events


def test_audio_command_detection_precision():
    # Positive commands
    assert is_audio_generation_command("Generate a 3 minute podcast on coastal aquifers")
    assert is_audio_generation_command("Create an audio overview using Edge TTS in debate style")
    assert is_audio_generation_command("Make a short audio briefing for beginners")
    assert is_audio_generation_command("Podcast focusing on Chapter 2 tradeoffs")

    # Negative: regular questions about uploaded audio / podcast topics
    assert not is_audio_generation_command("What does the audio file say about coastal aquifers?")
    assert not is_audio_generation_command("How does TTS synthesis work in this document?")
    assert not is_audio_generation_command("Summarize the key findings")


def test_audio_command_deterministic_rule_and_provider_extraction():
    parser = AudioCommandParser()
    cmd = parser.parse_deterministic(
        "Generate a 3 minute podcast using Edge TTS in debate style focusing on "
        "salinization risks and explain for beginners",
        default_provider="kokoro",
    )

    assert cmd.is_audio_command is True
    assert cmd.tts_provider == "edge"
    assert cmd.explicit_provider_requested is True
    assert cmd.target_duration_minutes == 3.0
    assert cmd.style is not None and "Debate" in cmd.style
    assert "Beginner-friendly" in cmd.style
    assert len(cmd.rules) >= 1


@pytest.mark.asyncio
async def test_chat_endpoint_triggers_audio_overview_with_rules(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
):
    nb_resp = await client.post(
        "/notebooks", headers=auth_headers, json={"title": "Chat Podcast NB"}
    )
    nb_id = nb_resp.json()["id"]

    src = Source(
        notebook_id=uuid.UUID(nb_id),
        type="pdf",
        title="Aquifer Report.pdf",
        status="ready",
    )
    db_session.add(src)
    await db_session.commit()

    # Deterministic service (no external LLM calls needed)
    mock_gw = MagicMock()
    mock_gw.complete = MagicMock(side_effect=RuntimeError("skip optional llm refine"))
    mock_gw.provider_name = "nvidia"
    mock_gw.model = "test"
    service = ChatService(llm_gateway=mock_gw)
    app.dependency_overrides[get_chat_service] = lambda: service

    mock_celery = MagicMock()
    try:
        with patch("celery.Celery", return_value=mock_celery):
            resp = await client.post(
                f"/notebooks/{nb_id}/chat",
                headers=auth_headers,
                json={
                    "question": (
                        "Generate a 3 minute podcast using Edge TTS "
                        "focusing on injection barriers for beginners"
                    ),
                    "source_ids": [str(src.id)],
                },
            )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        event_names = [e[0] for e in events]
        assert "stream_start" in event_names
        assert "artifact_created" in event_names
        assert "token" in event_names
        assert "done" in event_names

        art_evt = [d for name, d in events if name == "artifact_created"][0]
        assert art_evt["kind"] == "audio"
        assert art_evt["status"] == "queued"
        assert art_evt["options"]["tts_provider"] == "edge"
        assert art_evt["options"]["target_duration_minutes"] == 3.0

        # Celery task received exact options & rules
        mock_celery.send_task.assert_called_once()
        sent_opts = mock_celery.send_task.call_args.kwargs["kwargs"]["options"]
        assert sent_opts["tts_provider"] == "edge"
        assert sent_opts["target_duration_minutes"] == 3.0
        assert len(sent_opts["rules"]) >= 1

        # Verify assistant message persisted with artifact_id in usage
        done_evt = [d for name, d in events if name == "done"][0]
        assert done_evt["usage"]["artifact_id"] == art_evt["artifact_id"]
        msg = await db_session.get(Message, uuid.UUID(done_evt["message_id"]))
        assert msg is not None
        assert msg.usage["artifact_id"] == art_evt["artifact_id"]
    finally:
        app.dependency_overrides.pop(get_chat_service, None)


@pytest.mark.asyncio
async def test_chat_command_refuses_unconfigured_provider_without_silent_fallback(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")

    nb_resp = await client.post(
        "/notebooks", headers=auth_headers, json={"title": "Missing Key NB"}
    )
    nb_id = nb_resp.json()["id"]
    src = Source(
        notebook_id=uuid.UUID(nb_id),
        type="pdf",
        title="Report.pdf",
        status="ready",
    )
    db_session.add(src)
    await db_session.commit()

    mock_gw = MagicMock()
    mock_gw.provider_name = "nvidia"
    mock_gw.model = "test"
    service = ChatService(llm_gateway=mock_gw)
    app.dependency_overrides[get_chat_service] = lambda: service

    try:
        resp = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=auth_headers,
            json={"question": "Generate a podcast using OpenAI TTS"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        event_names = [e[0] for e in events]
        assert "artifact_created" not in event_names
        tokens = "".join(d["text"] for name, d in events if name == "token")
        assert "OPENAI_API_KEY" in tokens
        assert "openai" in tokens.lower()
    finally:
        app.dependency_overrides.pop(get_chat_service, None)
