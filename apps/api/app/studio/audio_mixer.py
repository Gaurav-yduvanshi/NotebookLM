"""
apps/api/app/studio/audio_mixer.py
==================================
FFmpeg audio stitcher, two-pass EBU R128 (-16 LUFS) normalizer, drift guard,
and Redis WPM speaking-rate calibrator (WP 4.4 / Day 19).

Pipeline:
1. Standardize every turn clip to homogeneous 44.1 kHz stereo PCM s16le WAV.
2. Measure sample-accurate clip durations via Python `wave.open()`.
3. Compute sequential 50ms crossfade timestamps and stitch via `-filter_complex_script`.
4. Guard against > ±25% duration drift (zero-extra-TTS turn trim / micro-atempo).
5. Run two-pass EBU R128 loudness normalization (`loudnorm=I=-16:TP=-1.5:LRA=11`)
   and encode 192 kbps MP3 (`libmp3lame`).
6. Probe final duration via `ffprobe`, calibrate final turn timestamps, and
   update Redis EMA speaking rate (`tts:calibration:wpm:{provider}`).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import structlog

from app.core.config import settings
from app.studio.podcast import DialogueTurn
from app.studio.tts import TTSAudioClip

log = structlog.get_logger(__name__)

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


@dataclass(frozen=True, slots=True)
class MixedAudioResult:
    """Output artifact from AudioMixer."""

    mp3_bytes: bytes
    total_duration_sec: float
    turns: list[DialogueTurn]
    measured_input_lufs: float | None
    target_lufs: float
    measured_wpm: float | None
    applied_atempo: float = 1.0
    trimmed_turns: int = 0


# ── Subprocess & Probe Utilities ──────────────────────────────────────────────

def _ensure_ffmpeg_binaries() -> tuple[str, str]:
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg binary not found in PATH")
    if not ffprobe_bin:
        raise RuntimeError("ffprobe binary not found in PATH")
    return ffmpeg_bin, ffprobe_bin


def _run_subprocess(cmd: list[str], *, timeout: float = 300.0) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command {' '.join(cmd[:4])} failed (exit={proc.returncode}): "
            f"{proc.stderr.strip()[-600:]}"
        )
    return proc


def read_wav_duration_seconds(wav_path: str) -> float:
    """Return exact PCM WAV duration in seconds using sample frames."""
    with wave.open(wav_path, "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        if rate <= 0:
            return 0.0
        return frames / float(rate)


def probe_media_duration_seconds(ffprobe_bin: str, media_path: str) -> float:
    """Probe exact encoded media duration via ffprobe."""
    proc = _run_subprocess(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            media_path,
        ],
        timeout=30.0,
    )
    raw = proc.stdout.strip()
    val = float(raw)
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"Invalid ffprobe duration: {raw!r}")
    return val


def parse_loudnorm_stats(stderr_text: str) -> dict[str, str] | None:
    """Extract EBU R128 Pass 1 JSON block from ffmpeg stderr."""
    match = _LOUDNORM_JSON_RE.search(stderr_text)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None

    required = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(k in data for k in required):
        return None

    # Guard against silent clips reporting "-inf" or "inf"
    for k in required:
        val_str = str(data[k]).strip().lower()
        if "inf" in val_str or "nan" in val_str:
            return None
    return {k: str(data[k]) for k in required}


def compute_crossfade_timeline(
    durations: Sequence[float],
    crossfade_ms: int = 50,
) -> tuple[list[tuple[float, float, float]], list[float], float]:
    """
    Compute (start_sec, end_sec, duration_sec) per turn and per-boundary fade_sec.

    Returns (intervals, fade_durations, expected_total_duration).
    """
    if not durations:
        return [], [], 0.0

    fade_s = max(0.0, crossfade_ms / 1000.0)
    intervals: list[tuple[float, float, float]] = []
    fades: list[float] = []

    d0 = max(0.0, float(durations[0]))
    intervals.append((0.0, d0, d0))

    for idx in range(1, len(durations)):
        prev_d = max(0.0, float(durations[idx - 1]))
        curr_d = max(0.0, float(durations[idx]))
        f_i = min(fade_s, 0.25 * prev_d, 0.25 * curr_d)
        fades.append(f_i)
        prev_end = intervals[-1][1]
        start = max(0.0, prev_end - f_i)
        end = start + curr_d
        intervals.append((start, end, curr_d))

    total = intervals[-1][1]
    return intervals, fades, total


def build_acrossfade_filter_script(fades: Sequence[float]) -> str:
    """Build an FFmpeg `-filter_complex_script` string chaining `acrossfade`."""
    if not fades:
        return ""
    lines: list[str] = []
    total_inputs = len(fades) + 1
    prev_label = "[0:a]"
    for idx, f_sec in enumerate(fades, start=1):
        out_label = "[outa]" if idx == total_inputs - 1 else f"[m{idx}]"
        f_clamped = max(0.001, round(f_sec, 4))
        lines.append(
            f"{prev_label}[{idx}:a]acrossfade=d={f_clamped:.4f}:c1=tri:c2=tri{out_label}"
        )
        prev_label = out_label
    return ";\n".join(lines) + "\n"


# ── Redis Speaking-Rate Calibrator ────────────────────────────────────────────

class WpmCalibrator:
    """
    Maintains an Exponential Moving Average (EMA) speaking rate (WPM) per TTS
    provider in Redis so word budgets adapt automatically to actual durations.
    Fails open gracefully when Redis is unavailable.
    """

    KEY_PREFIX = "tts:calibration:wpm"

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        baseline_wpm: float = 140.0,
        alpha: float = 0.35,
        client: Any | None = None,
    ) -> None:
        self.redis_url = redis_url or settings.REDIS_URL
        self.baseline_wpm = baseline_wpm
        self.alpha = alpha
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        import redis

        self._client = redis.from_url(self.redis_url, decode_responses=True, socket_timeout=2)
        return self._client

    def key_for(self, provider: str) -> str:
        return f"{self.KEY_PREFIX}:{provider.lower()}"

    def get_wpm(self, provider: str) -> float:
        try:
            raw = self._get_client().get(self.key_for(provider))
            if raw is not None:
                val = float(raw)
                if 90.0 <= val <= 220.0:
                    return val
        except Exception as exc:
            log.debug("wpm_calibrator.get_failed", provider=provider, error=str(exc))
        return self.baseline_wpm

    def update_wpm(self, provider: str, measured_wpm: float) -> float:
        clamped = max(95.0, min(210.0, float(measured_wpm)))
        prev = self.get_wpm(provider)
        ema = round((1.0 - self.alpha) * prev + self.alpha * clamped, 2)
        try:
            self._get_client().set(self.key_for(provider), str(ema), ex=30 * 86400)
        except Exception as exc:
            log.debug("wpm_calibrator.set_failed", provider=provider, error=str(exc))
        return ema


# ── FFmpeg Audio Mixer ────────────────────────────────────────────────────────

class AudioMixer:
    """Stitches turn clips with 50ms crossfade and two-pass -16 LUFS loudnorm."""

    def __init__(
        self,
        *,
        target_lufs: float | None = None,
        crossfade_ms: int | None = None,
        mp3_bitrate: str = "192k",
    ) -> None:
        self.target_lufs = target_lufs if target_lufs is not None else settings.PODCAST_TARGET_LUFS
        self.crossfade_ms = (
            crossfade_ms if crossfade_ms is not None else settings.PODCAST_CROSSFADE_MS
        )
        self.mp3_bitrate = mp3_bitrate

    def _standardize_clips(
        self,
        ffmpeg_bin: str,
        work_dir: str,
        turns: Sequence[DialogueTurn],
        clips: Sequence[TTSAudioClip],
    ) -> tuple[list[str], list[float]]:
        clip_by_idx = {c.turn_index: c for c in clips}
        wav_paths: list[str] = []
        durations: list[float] = []

        for turn in turns:
            clip = clip_by_idx.get(turn.index)
            if clip is None:
                raise ValueError(f"Missing synthesized audio clip for turn {turn.index}")

            raw_path = os.path.join(work_dir, f"raw_{turn.index}.{clip.audio_format}")
            norm_path = os.path.join(work_dir, f"norm_{turn.index}.wav")
            with open(raw_path, "wb") as f:
                f.write(clip.audio_bytes)

            cmd = [ffmpeg_bin, "-y", "-i", raw_path]
            pause_ms = min(1000, max(0, int(turn.prosody.pause_after_ms)))
            if pause_ms > 0 and turn.index < len(turns) - 1:
                cmd.extend(["-af", f"apad=pad_dur={pause_ms}ms"])
            cmd.extend(["-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", norm_path])
            _run_subprocess(cmd, timeout=60.0)

            wav_paths.append(norm_path)
            durations.append(read_wav_duration_seconds(norm_path))

        return wav_paths, durations

    def _stitch_wavs(
        self,
        ffmpeg_bin: str,
        work_dir: str,
        wav_paths: Sequence[str],
        fades: Sequence[float],
        out_name: str = "stitched.wav",
    ) -> str:
        stitched_path = os.path.join(work_dir, out_name)
        if len(wav_paths) == 1:
            shutil.copyfile(wav_paths[0], stitched_path)
            return stitched_path

        script_text = build_acrossfade_filter_script(fades)
        script_path = os.path.join(work_dir, "crossfade_filter.txt")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(script_text)

        cmd = [ffmpeg_bin, "-y"]
        for wp in wav_paths:
            cmd.extend(["-i", wp])
        cmd.extend(
            [
                "-filter_complex_script",
                script_path,
                "-map",
                "[outa]",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                stitched_path,
            ]
        )
        _run_subprocess(cmd, timeout=240.0)
        return stitched_path

    def _apply_loudnorm_and_encode(
        self,
        ffmpeg_bin: str,
        work_dir: str,
        stitched_wav: str,
        *,
        atempo: float = 1.0,
    ) -> tuple[str, float | None]:
        final_mp3 = os.path.join(work_dir, "final_podcast.mp3")
        loudnorm_base = f"loudnorm=I={self.target_lufs:.1f}:TP=-1.5:LRA=11"

        pre_filter = f"atempo={atempo:.4f}," if abs(atempo - 1.0) >= 0.01 else ""

        # Pass 1: measure loudness stats
        pass1_cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            stitched_wav,
            "-af",
            f"{pre_filter}{loudnorm_base}:print_format=json",
            "-f",
            "null",
            "-",
        ]
        pass1 = _run_subprocess(pass1_cmd, timeout=180.0)
        stats = parse_loudnorm_stats(pass1.stderr)
        measured_lufs = float(stats["input_i"]) if stats else None

        # Pass 2: linear normalization (or single-pass fallback if silent / -inf)
        if stats:
            norm_filter = (
                f"{pre_filter}{loudnorm_base}"
                f":measured_I={stats['input_i']}"
                f":measured_TP={stats['input_tp']}"
                f":measured_LRA={stats['input_lra']}"
                f":measured_thresh={stats['input_thresh']}"
                f":offset={stats['target_offset']}"
                f":linear=true:print_format=summary"
            )
        else:
            norm_filter = f"{pre_filter}{loudnorm_base}"

        pass2_cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            stitched_wav,
            "-af",
            norm_filter,
            "-codec:a",
            "libmp3lame",
            "-b:a",
            self.mp3_bitrate,
            "-ar",
            "44100",
            "-ac",
            "2",
            final_mp3,
        ]
        _run_subprocess(pass2_cmd, timeout=180.0)
        return final_mp3, measured_lufs

    def mix_and_normalize(
        self,
        turns: Sequence[DialogueTurn],
        clips: Sequence[TTSAudioClip],
        *,
        target_duration_seconds: float | None = None,
    ) -> MixedAudioResult:
        """
        Synchronously stitch turn clips with 50ms crossfade, enforce duration guard,
        apply two-pass -16 LUFS loudness normalization, and encode final MP3.
        """
        if not turns:
            raise ValueError("Cannot mix empty dialogue turns list")

        ffmpeg_bin, ffprobe_bin = _ensure_ffmpeg_binaries()
        ordered_turns = [t.model_copy(deep=True) for t in sorted(turns, key=lambda x: x.index)]

        with tempfile.TemporaryDirectory(prefix="podcast_mix_") as work_dir:
            wav_paths, durations = self._standardize_clips(
                ffmpeg_bin,
                work_dir,
                ordered_turns,
                clips,
            )
            intervals, fades, stitched_total = compute_crossfade_timeline(
                durations,
                crossfade_ms=self.crossfade_ms,
            )

            trimmed_turns = 0
            atempo = 1.0

            # Zero-cost drift guard (> ±25% deviation from target duration)
            if target_duration_seconds and target_duration_seconds > 0:
                upper_bound = target_duration_seconds * 1.25
                lower_bound = target_duration_seconds * 0.75

                # Trim redundant trailing non-closing turns if severely over-length
                while (
                    stitched_total > upper_bound * 1.07
                    and len(ordered_turns) > 4
                ):
                    drop_pos = len(ordered_turns) - 2  # Keep closing turn intact
                    ordered_turns.pop(drop_pos)
                    wav_paths.pop(drop_pos)
                    durations.pop(drop_pos)
                    trimmed_turns += 1
                    intervals, fades, stitched_total = compute_crossfade_timeline(
                        durations,
                        crossfade_ms=self.crossfade_ms,
                    )

                if stitched_total > upper_bound:
                    atempo = min(1.07, stitched_total / upper_bound)
                elif stitched_total < lower_bound and stitched_total > 0:
                    atempo = max(0.94, stitched_total / lower_bound)

            stitched_wav = self._stitch_wavs(ffmpeg_bin, work_dir, wav_paths, fades)
            final_mp3, measured_lufs = self._apply_loudnorm_and_encode(
                ffmpeg_bin,
                work_dir,
                stitched_wav,
                atempo=atempo,
            )

            actual_duration = probe_media_duration_seconds(ffprobe_bin, final_mp3)

            # Calibrate turn timestamps cleanly against actual encoded duration
            expected_scaled = stitched_total / atempo if atempo > 0 else stitched_total
            scale_factor = (
                actual_duration / expected_scaled
                if expected_scaled > 0 and abs(actual_duration - expected_scaled) > 0.02
                else 1.0
            )
            time_divisor = atempo if atempo > 0 else 1.0

            calibrated_turns: list[DialogueTurn] = []
            for idx, (turn, (s_sec, e_sec, _d_sec)) in enumerate(
                zip(ordered_turns, intervals, strict=True)
            ):
                adj_start = round((s_sec / time_divisor) * scale_factor, 3)
                adj_end = round((e_sec / time_divisor) * scale_factor, 3)
                if idx == len(ordered_turns) - 1:
                    adj_end = round(actual_duration, 3)
                adj_dur = round(max(0.0, adj_end - adj_start), 3)

                turn.index = idx
                turn.start_sec = adj_start
                turn.end_sec = adj_end
                turn.duration_sec = adj_dur
                calibrated_turns.append(turn)

            total_words = sum(len(t.text.split()) for t in calibrated_turns)
            measured_wpm = (
                round(total_words / (actual_duration / 60.0), 2)
                if actual_duration > 0 and total_words > 0
                else None
            )

            with open(final_mp3, "rb") as f:
                mp3_bytes = f.read()

            log.info(
                "audio_mixer.complete",
                turns=len(calibrated_turns),
                trimmed_turns=trimmed_turns,
                atempo=round(atempo, 3),
                actual_duration_sec=round(actual_duration, 2),
                measured_input_lufs=measured_lufs,
                target_lufs=self.target_lufs,
                measured_wpm=measured_wpm,
                mp3_bytes=len(mp3_bytes),
            )
            return MixedAudioResult(
                mp3_bytes=mp3_bytes,
                total_duration_sec=round(actual_duration, 3),
                turns=calibrated_turns,
                measured_input_lufs=measured_lufs,
                target_lufs=self.target_lufs,
                measured_wpm=measured_wpm,
                applied_atempo=round(atempo, 3),
                trimmed_turns=trimmed_turns,
            )
