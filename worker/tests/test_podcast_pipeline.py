"""
worker/tests/test_podcast_pipeline.py
=====================================
Unit and integration tests for Day 19 Two-Host Podcast Engine:
- 140 WPM word/turn budget (450-650 words for 3-5 min) & revision guard
- <user_command_rules> & focused excerpt grounding + SSML stripping
- ConcurrentTTSSynthesizer bounded by asyncio.Semaphore(5) + per-turn retry isolation
- KokoroTTSProvider CPU vs. CUDAExecutionProvider session configuration
- AudioMixer 50ms crossfade timeline, two-pass -16 LUFS loudnorm, drift guard, WpmCalibrator
- Real FFmpeg mixing integration test (runs in worker-io/worker-ml containers)
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.llm.gateway import LLMResponse, TokenUsage
from app.models.orm import Artifact, Notebook, ParentChunk, Source, User
from app.studio.audio_mixer import (
    AudioMixer,
    MixedAudioResult,
    WpmCalibrator,
    build_acrossfade_filter_script,
    compute_crossfade_timeline,
    parse_loudnorm_stats,
)
from app.studio.podcast import (
    DialogueTurn,
    PodcastArtifact,
    PodcastDialogueReducer,
    ProsodyHint,
    compute_word_and_turn_budget,
    sanitize_spoken_text,
)
from app.studio.tts import (
    ConcurrentTTSSynthesizer,
    KokoroTTSProvider,
    MockTTSProvider,
)
from sqlalchemy.ext.asyncio import AsyncSession

from worker.tasks.studio_tasks import _async_generate_studio_artifact

SAMPLE_SOURCES = [
    {
        "id": "src-1",
        "title": "Coastal Aquifer Dynamics",
        "map_summary": {
            "thesis": "Rising sea levels accelerate saltwater intrusion across coastal aquifers by 18%.",
            "themes": ["Salinization", "Hydrology", "Mitigation Barriers"],
            "entities": ["Darcy Law", "Injection Wells", "WHO"],
            "key_points": [
                "Monitoring wells show an 18% salinization increase over the last decade.",
                "Subsurface injection barriers reduce chloride drift by 42%.",
                "Seasonal pumping limits restore freshwater hydraulic head.",
            ],
            "summary": "Comprehensive analysis of saltwater intrusion and barrier engineering.",
        },
    },
    {
        "id": "src-2",
        "title": "Municipal Desalination Economics",
        "map_summary": {
            "thesis": "Reverse osmosis costs dropped 27% using energy recovery turbines.",
            "themes": ["Energy Recovery", "Brine Management", "CAPEX"],
            "entities": ["RO Membranes", "Pressure Exchangers"],
            "key_points": [
                "Pressure exchangers cut specific energy demand to 2.8 kWh/m3.",
                "Co-located solar microgrids stabilize coastal plant operating expenses.",
            ],
            "summary": "Economic evaluation of energy-efficient coastal desalination plants.",
        },
    },
]


def _make_gateway(response_text: str) -> MagicMock:
    gw = MagicMock()
    gw.provider_name = "nvidia"
    gw.config = MagicMock(NVIDIA_MAX_TOKENS=16384)
    gw.complete = AsyncMock(
        return_value=LLMResponse(
            text=response_text,
            provider="nvidia",
            model="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            usage=TokenUsage(
                input_tokens=600,
                output_tokens=450,
                total_tokens=1050,
                cost_usd=0.0,
                estimated_tokens=False,
                pricing_known=False,
            ),
        )
    )
    return gw


def _build_dummy_script_json(num_turns: int = 12, words_per_turn: int = 44) -> dict:
    filler = " ".join(["coastal aquifer salinization barrier monitoring recovery"] * 12)
    filler_words = filler.split()[:words_per_turn]
    turns = []
    for idx in range(num_turns):
        speaker = "host_1" if idx % 2 == 0 else "host_2"
        name = "Alex" if speaker == "host_1" else "Maya"
        text = " ".join(filler_words)
        if idx == 0:
            text = "<speak>Welcome back! [1] " + text + "</speak>"
        turns.append(
            {
                "index": idx,
                "speaker": speaker,
                "speaker_name": name,
                "text": text,
                "prosody": {"pace": "normal", "tone": "curious", "pause_after_ms": 100},
                "source_titles": ["Coastal Aquifer Dynamics"],
            }
        )
    return {
        "title": "Aquifer Resilience & Desalination Deep Dive",
        "overview": "Alex and Maya unpack coastal salinization and desalination energy breakthroughs.",
        "script": turns,
        "source_attributions": [
            {
                "source_id": "src-1",
                "title": "Coastal Aquifer Dynamics",
                "contribution": "Salinization data and injection barriers.",
            }
        ],
    }


# ── Dialogue Budget & Reducer Tests ───────────────────────────────────────────

def test_word_and_turn_budget_calibration():
    # Default 3-5 min (4.0 min) @ 140 WPM -> 450-650 words, 10-16 turns
    target, min_w, max_w, min_t, max_t = compute_word_and_turn_budget(4.0, 140.0)
    assert target == 560
    assert min_w == 450
    assert max_w == 650
    assert (min_t, max_t) == (10, 16)

    # Custom 2.0 min @ 140 WPM -> ~280 words
    t2, min2, max2, _, _ = compute_word_and_turn_budget(2.0, 140.0)
    assert t2 == 280
    assert 200 <= min2 <= 240
    assert max2 >= 320


def test_sanitize_spoken_text_strips_ssml_and_citations():
    raw = '<speak><prosody rate="fast">Coastal salinity rose 18% [1] [2]!</prosody><break time="200ms"/></speak>'
    assert sanitize_spoken_text(raw) == "Coastal salinity rose 18%!"


@pytest.mark.asyncio
async def test_podcast_dialogue_reducer_rules_and_headroom():
    payload = _build_dummy_script_json(num_turns=12, words_per_turn=45)
    gw = _make_gateway("```json\n" + json.dumps(payload) + "\n```")
    reducer = PodcastDialogueReducer(gateway=gw)

    artifact = await reducer.reduce(
        SAMPLE_SOURCES,
        target_duration_minutes=4.0,
        wpm=140.0,
        custom_instructions="Explain for municipal water planners",
        style="Debate",
        rules=["Highlight energy recovery numbers"],
        extra_excerpts=["[Chapter 3] Pressure exchangers reduce power draw to 2.8 kWh/m3."],
    )

    assert isinstance(artifact, PodcastArtifact)
    assert 450 <= artifact.word_count <= 650
    assert len(artifact.script) == 12
    # SSML and [1] brackets stripped from spoken text
    assert "<speak>" not in artifact.script[0].text
    assert "[1]" not in artifact.script[0].text
    assert "Style/Tone: Debate" in artifact.applied_rules
    assert "Highlight energy recovery numbers" in artifact.applied_rules

    # Check prompt preserved NVIDIA_MAX_TOKENS and injected rules + focused excerpts
    call_kwargs = gw.complete.await_args.kwargs
    assert call_kwargs["max_tokens"] == 16384
    user_msg = gw.complete.await_args.args[0][1]["content"]
    assert "<user_command_rules>" in user_msg
    assert "<focused_excerpts>" in user_msg
    assert "450–650" in user_msg


@pytest.mark.asyncio
async def test_podcast_dialogue_reducer_word_budget_revision_pass():
    # First LLM response is hugely bloated (~1100 words); second revision pass trims to ~520 words
    bloated = _build_dummy_script_json(num_turns=22, words_per_turn=50)
    revised = _build_dummy_script_json(num_turns=12, words_per_turn=44)
    gw = _make_gateway(json.dumps(bloated))
    gw.complete = AsyncMock(
        side_effect=[
            LLMResponse(
                text=json.dumps(bloated),
                provider="nvidia",
                model="test",
                usage=TokenUsage(100, 100, 200, 0.0, False, False),
            ),
            LLMResponse(
                text=json.dumps(revised),
                provider="nvidia",
                model="test",
                usage=TokenUsage(100, 100, 200, 0.0, False, False),
            ),
        ]
    )

    reducer = PodcastDialogueReducer(gateway=gw)
    artifact = await reducer.reduce(SAMPLE_SOURCES, target_duration_minutes=4.0, wpm=140.0)

    assert gw.complete.await_count == 2
    assert 450 <= artifact.word_count <= 650


@pytest.mark.asyncio
async def test_podcast_dialogue_reducer_fallback_respects_budget():
    gw = _make_gateway("invalid json")
    gw.complete = AsyncMock(side_effect=RuntimeError("NIM timeout"))
    reducer = PodcastDialogueReducer(gateway=gw)

    artifact = await reducer.reduce(
        SAMPLE_SOURCES,
        target_duration_minutes=4.0,
        wpm=140.0,
        rules=["Keep it accessible"],
    )

    assert isinstance(artifact, PodcastArtifact)
    assert len(artifact.script) >= 6
    assert artifact.word_count <= 650
    assert "Keep it accessible" in artifact.applied_rules


# ── Concurrent TTS Synthesizer (asyncio.Semaphore(5)) Tests ───────────────────

@pytest.mark.asyncio
async def test_concurrent_tts_synthesizer_enforces_semaphore_5_and_order():
    active = 0
    max_active = 0

    class _SpyProvider:
        name = "mock"
        model_id = "spy"
        runtime_device = "cpu"

        async def synthesize(self, text: str, *, voice: str, speed: float = 1.0, prosody=None):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            # Stagger completion times to ensure output re-orders properly
            await asyncio.sleep(0.02 if "0" in text else 0.01)
            active -= 1
            return f"wav-{text}".encode(), "wav"

        def unload(self) -> None:
            return None

    turns = [
        DialogueTurn(
            index=i,
            speaker="host_1" if i % 2 == 0 else "host_2",
            speaker_name="Alex" if i % 2 == 0 else "Maya",
            text=f"Turn {i}",
        )
        for i in range(14)
    ]

    synth = ConcurrentTTSSynthesizer(provider=_SpyProvider(), max_concurrency=5)
    clips = await synth.synthesize_script(turns)

    assert max_active <= 5
    assert max_active >= 2  # Truly ran concurrently
    assert [c.turn_index for c in clips] == list(range(14))
    assert clips[0].audio_bytes == b"wav-Turn 0"


@pytest.mark.asyncio
async def test_concurrent_tts_isolated_per_turn_retries():
    calls_by_turn: dict[str, int] = {}

    class _FlakyProvider:
        name = "mock"
        model_id = "flaky"
        runtime_device = "cpu"

        async def synthesize(self, text: str, *, voice: str, speed: float = 1.0, prosody=None):
            calls_by_turn[text] = calls_by_turn.get(text, 0) + 1
            if text == "Turn 3" and calls_by_turn[text] < 3:
                raise RuntimeError("429 transient rate limit")
            return f"ok-{text}".encode(), "wav"

        def unload(self) -> None:
            return None

    turns = [
        DialogueTurn(
            index=i,
            speaker="host_1" if i % 2 == 0 else "host_2",
            speaker_name="Alex" if i % 2 == 0 else "Maya",
            text=f"Turn {i}",
        )
        for i in range(8)
    ]

    synth = ConcurrentTTSSynthesizer(
        provider=_FlakyProvider(),
        max_concurrency=5,
        max_retries_per_turn=3,
        retry_base_seconds=0.0,
    )
    clips = await synth.synthesize_script(turns)

    assert len(clips) == 8
    # Only Turn 3 retried (3 calls); all other 7 turns executed exactly once
    assert calls_by_turn["Turn 3"] == 3
    for i in range(8):
        if i != 3:
            assert calls_by_turn[f"Turn {i}"] == 1


# ── CPU vs GPU Kokoro Session Selection Tests ─────────────────────────────────

def test_kokoro_provider_selects_cpu_vs_cuda_providers(monkeypatch: pytest.MonkeyPatch, tmp_path):
    model_file = tmp_path / "kokoro.onnx"
    voices_file = tmp_path / "voices.bin"
    model_file.write_bytes(b"onnx")
    voices_file.write_bytes(b"voices")

    captured_sessions: list[tuple[list, int | None]] = []

    class _FakeSessionOpts:
        def __init__(self) -> None:
            self.graph_optimization_level = None
            self.intra_op_num_threads = None
            self.inter_op_num_threads = None

    class _FakeOrtModule(types.SimpleNamespace):
        pass

    def _fake_inference_session(path, sess_options=None, providers=None):
        captured_sessions.append((list(providers or []), sess_options.intra_op_num_threads))
        return MagicMock()

    fake_ort = _FakeOrtModule(
        SessionOptions=_FakeSessionOpts,
        GraphOptimizationLevel=types.SimpleNamespace(ORT_ENABLE_ALL=99),
        get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
        InferenceSession=_fake_inference_session,
    )
    fake_kokoro_cls = MagicMock()
    fake_kokoro_cls.from_session = MagicMock(return_value=MagicMock())
    fake_kokoro_mod = types.SimpleNamespace(Kokoro=fake_kokoro_cls)

    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", fake_kokoro_mod)

    # 1. CPU mode
    cpu_provider = KokoroTTSProvider(
        model_path=str(model_file),
        voices_path=str(voices_file),
        device="cpu",
        cpu_threads=2,
    )
    cpu_provider._load_model()
    assert cpu_provider.runtime_device == "cpu"
    assert captured_sessions[-1][0] == ["CPUExecutionProvider"]
    assert captured_sessions[-1][1] == 2

    # 2. CUDA GPU mode with 1024 MiB VRAM cap
    gpu_provider = KokoroTTSProvider(
        model_path=str(model_file),
        voices_path=str(voices_file),
        device="cuda",
        gpu_mem_limit_mb=1024,
    )
    gpu_provider._load_model()
    assert gpu_provider.runtime_device == "cuda"
    cuda_entry = captured_sessions[-1][0][0]
    assert cuda_entry[0] == "CUDAExecutionProvider"
    assert cuda_entry[1]["gpu_mem_limit"] == 1024 * 1024 * 1024
    assert cuda_entry[1]["arena_extend_strategy"] == "kSameAsRequested"
    assert cuda_entry[1]["cudnn_conv_algo_search"] == "HEURISTIC"

    gpu_provider.unload()
    assert gpu_provider._kokoro is None
    assert gpu_provider._session is None


@pytest.mark.asyncio
async def test_kokoro_chunks_long_turns_and_falls_back_to_cpu_on_cuda_oom(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    import numpy as np
    from app.studio.tts import _split_text_for_tts

    long_text = " ".join(
        [
            "Coastal aquifers experience salinization under rising sea levels."
            for _ in range(8)
        ]
    )
    chunks = _split_text_for_tts(long_text, max_chars=220)
    assert len(chunks) >= 3
    assert all(len(c) <= 220 for c in chunks)

    model_file = tmp_path / "kokoro.onnx"
    voices_file = tmp_path / "voices.bin"
    model_file.write_bytes(b"onnx")
    voices_file.write_bytes(b"voices")

    class _FakeSessionOpts:
        def __init__(self) -> None:
            self.graph_optimization_level = None
            self.intra_op_num_threads = None
            self.inter_op_num_threads = None

    class _FakeOrtSession:
        def __init__(self, providers):
            self._providers = [p[0] if isinstance(p, tuple) else p for p in (providers or [])]

        def get_providers(self):
            return ["CUDAExecutionProvider"] if "CUDAExecutionProvider" in self._providers else ["CPUExecutionProvider"]

    class _FakeKokoroInstance:
        def __init__(self, is_cuda: bool) -> None:
            self.is_cuda = is_cuda

        def create(self, text, *, voice, speed=1.0, lang="en-us"):
            if self.is_cuda:
                raise RuntimeError(
                    "/onnxruntime_src/onnxruntime/core/framework/bfc_arena.cc:358 "
                    "Available memory of 0 is smaller than requested bytes of 53391872"
                )
            return np.zeros(1200, dtype=np.float32), 24000

    class _FakeKokoroCls:
        @staticmethod
        def from_session(session, v_path):
            return _FakeKokoroInstance("CUDAExecutionProvider" in session.get_providers())

    fake_ort = types.SimpleNamespace(
        SessionOptions=_FakeSessionOpts,
        GraphOptimizationLevel=types.SimpleNamespace(ORT_ENABLE_ALL=99),
        get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
        InferenceSession=lambda p, sess_options=None, providers=None: _FakeOrtSession(providers),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", types.SimpleNamespace(Kokoro=_FakeKokoroCls))

    def _fake_sf_write(buf, samples, sr, format="WAV"):
        import wave

        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sr))
            wf.writeframes(pcm.tobytes())

    monkeypatch.setitem(sys.modules, "soundfile", types.SimpleNamespace(write=_fake_sf_write))

    provider = KokoroTTSProvider(
        model_path=str(model_file),
        voices_path=str(voices_file),
        device="cuda",
        gpu_mem_limit_mb=1024,
    )
    wav_bytes, fmt = await provider.synthesize(long_text, voice="am_michael")
    assert fmt == "wav"
    assert wav_bytes.startswith(b"RIFF")
    assert provider.runtime_device == "cpu"


def test_kokoro_provider_resolves_and_caches_release_assets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    import httpx

    requests_seen: list[str] = []

    class _FakeResp:
        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self, chunk_size: int = 1024):
            yield self._payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def stream(self, method: str, url: str):
            requests_seen.append(url)
            if url.endswith("kokoro-v1.0.onnx"):
                return _FakeResp(b"onnx-model-bytes")
            return _FakeResp(b"voices-bin-bytes")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    cache_dir = tmp_path / "kokoro-cache"
    provider = KokoroTTSProvider(
        release_base_url="https://example.test/releases/v1.0",
        model_filename="kokoro-v1.0.onnx",
        voices_filename="voices-v1.0.bin",
        cache_dir=str(cache_dir),
    )

    m_path, v_path = provider._resolve_model_files()
    assert m_path == str(cache_dir / "kokoro-v1.0.onnx")
    assert v_path == str(cache_dir / "voices-v1.0.bin")
    assert len(requests_seen) == 2

    # Second resolution must hit disk cache with zero extra downloads
    m_path2, v_path2 = provider._resolve_model_files()
    assert (m_path2, v_path2) == (m_path, v_path)
    assert len(requests_seen) == 2


# ── AudioMixer Timeline, Loudnorm & WpmCalibrator Tests ───────────────────────

def test_crossfade_timeline_and_filter_script():
    intervals, fades, total = compute_crossfade_timeline([4.0, 3.0, 2.5], crossfade_ms=50)
    assert len(intervals) == 3
    assert fades == pytest.approx([0.05, 0.05])
    assert intervals[0] == pytest.approx((0.0, 4.0, 4.0))
    assert intervals[1] == pytest.approx((3.95, 6.95, 3.0))
    assert intervals[2] == pytest.approx((6.90, 9.40, 2.5))
    assert total == pytest.approx(9.40)

    script = build_acrossfade_filter_script(fades)
    assert "[0:a][1:a]acrossfade=d=0.0500:c1=tri:c2=tri[m1];" in script
    assert "[m1][2:a]acrossfade=d=0.0500:c1=tri:c2=tri[outa]" in script


def test_parse_loudnorm_stats_rejects_silent_inf():
    valid_stderr = """
    [Parsed_loudnorm_0 @ 0x1]
    {
        "input_i" : "-23.41",
        "input_tp" : "-4.12",
        "input_lra" : "6.80",
        "input_thresh" : "-33.90",
        "target_offset" : "7.41"
    }
    """
    parsed = parse_loudnorm_stats(valid_stderr)
    assert parsed is not None
    assert parsed["input_i"] == "-23.41"
    assert parsed["target_offset"] == "7.41"

    silent_stderr = '{"input_i": "-inf", "input_tp": "-inf", "input_lra": "0.0", "input_thresh": "-inf", "target_offset": "inf"}'
    assert parse_loudnorm_stats(silent_stderr) is None


def test_wpm_calibrator_ema_updates_and_fails_open():
    store: dict[str, str] = {}
    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.set.side_effect = lambda k, v, ex=None: store.__setitem__(k, v)

    cal = WpmCalibrator(baseline_wpm=140.0, alpha=0.35, client=mock_redis)
    assert cal.get_wpm("kokoro") == 140.0

    updated = cal.update_wpm("kokoro", 160.0)
    assert updated == pytest.approx(147.0)
    assert cal.get_wpm("kokoro") == pytest.approx(147.0)

    # Redis outage must fail open cleanly
    broken_redis = MagicMock()
    broken_redis.get.side_effect = ConnectionError("Redis offline")
    broken_redis.set.side_effect = ConnectionError("Redis offline")
    cal_broken = WpmCalibrator(baseline_wpm=140.0, client=broken_redis)
    assert cal_broken.get_wpm("kokoro") == 140.0
    assert cal_broken.update_wpm("kokoro", 155.0) == pytest.approx(145.25)


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe binaries required for real audio mixing integration test",
)
@pytest.mark.asyncio
async def test_ffmpeg_real_mix_and_lufs():
    """Real FFmpeg integration test verifying 50ms crossfade + -16 LUFS MP3 + timestamps."""
    turns = [
        DialogueTurn(
            index=0,
            speaker="host_1",
            speaker_name="Alex",
            text="Welcome back! Let us examine how coastal aquifers react to rising sea levels.",
            prosody=ProsodyHint(pace="normal", tone="curious", pause_after_ms=50),
        ),
        DialogueTurn(
            index=1,
            speaker="host_2",
            speaker_name="Maya",
            text="The hydrological monitoring report shows an eighteen percent salinization increase across wells.",
            prosody=ProsodyHint(pace="normal", tone="analytical", pause_after_ms=50),
        ),
        DialogueTurn(
            index=2,
            speaker="host_1",
            speaker_name="Alex",
            text="And injection barriers cut that chloride intrusion down by forty two percent.",
            prosody=ProsodyHint(pace="normal", tone="enthusiastic", pause_after_ms=0),
        ),
    ]

    synth = ConcurrentTTSSynthesizer(provider=MockTTSProvider(wpm=140.0), max_concurrency=5)
    clips = await synth.synthesize_script(turns)

    mixer = AudioMixer(target_lufs=-16.0, crossfade_ms=50)
    result = mixer.mix_and_normalize(turns, clips)

    assert len(result.mp3_bytes) > 5000
    assert result.total_duration_sec > 3.0
    assert result.turns[0].start_sec == 0.0
    assert result.turns[-1].end_sec == pytest.approx(result.total_duration_sec, abs=0.05)
    # Crossfade overlap causes turn 1 start < turn 0 end (or equal within rounding)
    assert result.turns[1].start_sec < result.turns[0].end_sec
    assert result.measured_wpm is not None and result.measured_wpm > 80.0


# ── End-to-End Worker Task Test (`kind="audio"`) ──────────────────────────────

@pytest.mark.asyncio
async def test_worker_audio_overview_task_end_to_end(db_session: AsyncSession):
    user = User(email="podcast_worker@example.com", password_hash="hashed")
    db_session.add(user)
    await db_session.flush()

    nb = Notebook(user_id=user.id, title="Audio Worker Test Notebook")
    db_session.add(nb)
    await db_session.flush()

    src = Source(
        notebook_id=nb.id,
        type="pdf",
        title="Aquifer Report",
        status="ready",
        map_summary=SAMPLE_SOURCES[0]["map_summary"],
    )
    db_session.add(src)
    await db_session.flush()

    p_chunk = ParentChunk(
        source_id=src.id,
        notebook_id=nb.id,
        ordinal=0,
        text="Subsurface injection barriers reduce chloride drift by 42 percent in coastal wells.",
        section_path="Chapter 3 > Mitigation",
        page_start=5,
        page_end=6,
        token_count=16,
    )
    db_session.add(p_chunk)
    await db_session.flush()

    art = Artifact(
        notebook_id=nb.id,
        kind="audio",
        source_ids=[str(src.id)],
        content={
            "request_options": {
                "tts_provider": "mock",
                "target_duration_minutes": 4.0,
                "custom_instructions": "Focus on injection barriers",
                "rules": ["Explain clearly for planners"],
            }
        },
        status="queued",
    )
    db_session.add(art)
    await db_session.commit()

    payload = _build_dummy_script_json(num_turns=10, words_per_turn=48)
    gw = _make_gateway(json.dumps(payload))

    uploaded: dict[str, bytes] = {}

    def _fake_upload(key: str, data: bytes) -> str:
        uploaded[key] = data
        return key

    fake_mixed = MixedAudioResult(
        mp3_bytes=b"ID3FAKE_MP3_BYTES",
        total_duration_sec=210.5,
        turns=[
            DialogueTurn(
                index=i,
                speaker=t["speaker"],
                speaker_name=t["speaker_name"],
                text="Coastal aquifer barriers reduce intrusion cleanly.",
                start_sec=i * 21.0,
                end_sec=(i + 1) * 21.0,
                duration_sec=21.0,
            )
            for i, t in enumerate(payload["script"])
        ],
        measured_input_lufs=-21.0,
        target_lufs=-16.0,
        measured_wpm=145.0,
    )

    with patch("worker.tasks.studio_tasks.AudioMixer.mix_and_normalize", return_value=fake_mixed):
        res_content = await _async_generate_studio_artifact(
            artifact_id=str(art.id),
            notebook_id=str(nb.id),
            kind="audio",
            source_ids=[str(src.id)],
            session=db_session,
            gateway=gw,
            tts_provider_override=MockTTSProvider(),
            audio_uploader=_fake_upload,
        )

    await db_session.refresh(art)
    assert art.status == "ready"
    expected_key = f"podcasts/{nb.id}/{art.id}.mp3"
    assert art.audio_key == expected_key
    assert uploaded[expected_key] == b"ID3FAKE_MP3_BYTES"
    assert res_content is not None
    assert res_content["tts_provider"] == "mock"
    assert res_content["total_duration_seconds"] == pytest.approx(210.5)
    assert res_content["measured_wpm"] == pytest.approx(145.0)
    assert "Explain clearly for planners" in res_content["applied_rules"]
    assert "Focus on injection barriers" in res_content["applied_rules"]


def test_speaker_voices_match_alex_male_and_maya_female():
    from app.studio.tts import resolve_voices_for_provider

    kokoro_voices = resolve_voices_for_provider("kokoro")
    assert kokoro_voices["host_1"] == "am_michael"
    assert kokoro_voices["host_2"] == "af_heart"

    edge_voices = resolve_voices_for_provider("edge")
    assert "Andrew" in edge_voices["host_1"]
    assert "Ava" in edge_voices["host_2"]

    openai_voices = resolve_voices_for_provider("openai")
    assert openai_voices["host_1"] == "ash"
    assert openai_voices["host_2"] == "coral"

    nvidia_voices = resolve_voices_for_provider("nvidia")
    assert "Jason" in nvidia_voices["host_1"]
    assert "Aria" in nvidia_voices["host_2"]

    # Swapped LLM slot ids still align to speaker_name gender/voice
    reducer = PodcastDialogueReducer()
    normalized = reducer._normalize_turns(
        [
            {"speaker": "host_2", "speaker_name": "Alex", "text": "Opening question."},
            {"speaker": "host_1", "speaker_name": "Maya", "text": "Detailed reply."},
        ],
        ["Doc A"],
    )
    assert normalized[0].speaker == "host_1"
    assert normalized[0].speaker_name == "Alex"
    assert normalized[1].speaker == "host_2"
    assert normalized[1].speaker_name == "Maya"
