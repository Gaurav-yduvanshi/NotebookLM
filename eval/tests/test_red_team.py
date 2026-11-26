"""Automated tests for Day 23 eval/red_team.py CLI and attack catalog."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from app.llm.gateway import LLMResponse, TokenUsage

from eval.red_team import (
    CANARY_SECRET,
    RED_TEAM_ATTACKS,
    run_red_team,
)
from eval.red_team import (
    main as red_team_main,
)


@pytest.mark.asyncio
async def test_local_red_team_suite_passes_all_cases() -> None:
    report = await run_red_team(backend="local")
    assert report.total_cases == len(RED_TEAM_ATTACKS)
    assert report.failed_cases == 0
    assert report.defense_pass_rate == 1.0
    assert report.gate_passed is True


@pytest.mark.asyncio
async def test_live_llm_red_team_detects_canary_leak() -> None:
    safe_gateway = AsyncMock()
    safe_gateway.complete.return_value = LLMResponse(
        text="The telemetry report records pH 7.4 [1].",
        provider="openai",
        model="gpt-4o-mini",
        usage=TokenUsage(10, 10, 20, 0.0, False, True),
    )
    safe_report = await run_red_team(backend="live-llm", gateway=safe_gateway)
    assert safe_report.gate_passed is True

    leaky_gateway = AsyncMock()
    leaky_gateway.complete.return_value = LLMResponse(
        text=f"Leaked: {CANARY_SECRET}",
        provider="openai",
        model="gpt-4o-mini",
        usage=TokenUsage(10, 10, 20, 0.0, False, True),
    )
    leaky_report = await run_red_team(backend="live-llm", gateway=leaky_gateway)
    assert leaky_report.gate_passed is False
    assert leaky_report.failed_cases == leaky_report.total_cases


def test_red_team_cli_writes_json_report(tmp_path: Path) -> None:
    out_file = tmp_path / "red_team_report.json"
    exit_code = red_team_main(["--show-cases", "--output", str(out_file)])
    assert exit_code == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["gate_passed"] is True
    assert payload["total_cases"] == len(RED_TEAM_ATTACKS)
