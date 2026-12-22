"""Tests for ClosedEdit's pure-NumPy audio onset and beat detector."""
from __future__ import annotations

import math
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from open_edit.agent.skills.beat_detector import (
    BeatDetectionResult,
    detect_audio_beats,
    detect_onsets_from_pcm,
    snap_timestamps_to_beats,
)
from open_edit.agent.skills.narrative_analyzer import NarrativeSegment
from open_edit.agent.skills.sfx_placer import SfxClip, place


def _make_click_track(
    *,
    bpm: float = 120.0,
    duration_sec: float = 4.0,
    sample_rate: int = 22050,
    start_sec: float = 0.5,
) -> tuple[np.ndarray, list[float]]:
    n_samples = int(duration_sec * sample_rate)
    sig = np.zeros(n_samples, dtype=np.float32)
    period = 60.0 / bpm
    truth: list[float] = []
    t = start_sec
    burst_len = int(0.03 * sample_rate)
    bt = np.arange(burst_len, dtype=np.float32) / sample_rate
    env = np.exp(-np.linspace(0.0, 6.0, burst_len)).astype(np.float32)
    click = env * (
        np.sin(2.0 * np.pi * 180.0 * bt)
        + 0.6 * np.sin(2.0 * np.pi * 1200.0 * bt)
    )
    while t < duration_sec - 0.1:
        idx = round(t * sample_rate)
        end = min(n_samples, idx + burst_len)
        sig[idx:end] += click[: end - idx]
        truth.append(round(t, 4))
        t += period
    return sig, truth


def test_detect_onsets_from_pcm_finds_120_bpm_impulses_accurately():
    sr = 22050
    sig, truth = _make_click_track(bpm=120.0, duration_sec=4.0, sample_rate=sr, start_sec=0.5)

    result = detect_onsets_from_pcm(sig, sample_rate=sr)
    assert result.ok is True
    assert result.error is None
    assert result.bpm is not None
    assert abs(result.bpm - 120.0) <= 2.5
    assert len(result.onsets_sec) == len(truth)
    for expected in truth:
        nearest = min(result.onsets_sec, key=lambda o: abs(o - expected))
        assert abs(nearest - expected) <= 0.03, f"expected ~{expected}, got {result.onsets_sec}"
    assert result.beats_sec
    assert result.downbeats_sec
    assert all(math.isfinite(x) and x >= 0.0 for x in result.onsets_sec)
    assert result.onsets_sec == sorted(result.onsets_sec)


def test_detect_onsets_from_pcm_detects_beats_over_steady_sine_bed():
    sr = 22050
    clicks, truth = _make_click_track(bpm=100.0, duration_sec=5.0, sample_rate=sr, start_sec=0.6)
    t = np.arange(len(clicks), dtype=np.float32) / sr
    mixed = 0.4 * np.sin(2.0 * np.pi * 220.0 * t) + 0.5 * clicks

    result = detect_onsets_from_pcm(mixed, sample_rate=sr)
    assert result.ok is True
    assert result.bpm is not None
    assert abs(result.bpm - 100.0) <= 3.0
    matched = sum(1 for g in truth if any(abs(o - g) <= 0.04 for o in result.onsets_sec))
    assert matched >= len(truth) - 1


def test_detect_onsets_from_pcm_handles_sine_silence_constant_dc_and_non_finite_cleanly():
    sr = 22050
    t = np.arange(sr * 3, dtype=np.float32) / sr
    cases = [
        ("empty", np.array([], dtype=np.float32)),
        ("too_short", np.zeros(100, dtype=np.float32)),
        ("silence", np.zeros(sr * 2, dtype=np.float32)),
        ("constant_dc", np.full(sr * 2, 0.42, dtype=np.float32)),
        ("all_nan", np.full(sr * 2, np.nan, dtype=np.float32)),
        ("inf_values", np.full(sr * 2, np.inf, dtype=np.float32)),
        ("pure_sine_440", 0.5 * np.sin(2.0 * np.pi * 440.0 * t)),
        ("pure_sine_100", 0.5 * np.sin(2.0 * np.pi * 100.0 * t)),
    ]
    for name, arr in cases:
        res = detect_onsets_from_pcm(arr, sample_rate=sr)
        assert res.ok is True, name
        assert res.error is None, name
        assert res.onsets_sec == [], f"{name} produced unexpected onsets: {res.onsets_sec}"
        assert res.beats_sec == [], name
        assert res.downbeats_sec == [], name
        assert res.bpm is None, name


def test_detect_onsets_handles_stereo_2d_array():
    sr = 22050
    mono, truth = _make_click_track(bpm=120.0, duration_sec=3.0, sample_rate=sr)
    stereo = np.stack([mono, mono * 0.8], axis=-1)
    res = detect_onsets_from_pcm(stereo, sample_rate=sr)
    assert res.ok is True
    assert len(res.onsets_sec) == len(truth)


def test_snap_timestamps_to_beats_and_sfx_placer_integration():
    beats = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    snapped = snap_timestamps_to_beats([0.46, 1.54, 4.2], beats, max_snap_sec=0.1)
    assert snapped == [0.5, 1.5, 4.2]
    assert snap_timestamps_to_beats([1.2, 2.3], []) == [1.2, 2.3]

    # Integration with sfx_placer.place(..., music_downbeats=...)
    segments = [
        NarrativeSegment(beat_type="hook", t_start=0.0, t_end=2.0, text="Hook"),
        NarrativeSegment(beat_type="turn", t_start=2.15, t_end=4.0, text="Turn"),
    ]
    ops = place(
        segments,
        music_downbeats=[0.5, 2.0, 3.5],
        library=[SfxClip(sfx_id="whoosh_1", kind="whoosh", duration_s=0.4)],
    )
    assert len(ops) == 1
    assert ops[0].params["t_start"] == 2.0


def test_detect_audio_beats_graceful_errors_and_subprocess_safety(tmp_path: Path, monkeypatch):
    # Missing file returns structured ok=False error.
    missing = detect_audio_beats(tmp_path / "nope.wav")
    assert isinstance(missing, BeatDetectionResult)
    assert missing.ok is False
    assert missing.onsets_sec == []
    assert "not found" in (missing.error or "").lower()

    dummy = tmp_path / "audio.wav"
    dummy.write_bytes(b"RIFF....WAVE")

    # Missing ffmpeg degrades cleanly without raising.
    monkeypatch.setattr("open_edit.agent.skills.beat_detector.shutil.which", lambda _: None)
    no_ff = detect_audio_beats(dummy)
    assert no_ff.ok is False
    assert no_ff.onsets_sec == []
    assert "ffmpeg" in (no_ff.error or "").lower()

    # Verify shell=False, text=False, timeout, and -t max_duration_sec flags.
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        mono, _ = _make_click_track(bpm=120.0, duration_sec=3.0, sample_rate=22050)
        return subprocess.CompletedProcess(cmd, 0, stdout=mono.astype("<f4").tobytes(), stderr=b"")

    monkeypatch.setattr("open_edit.agent.skills.beat_detector.shutil.which", lambda _: "ffmpeg")
    monkeypatch.setattr("open_edit.agent.skills.beat_detector.subprocess.run", fake_run)

    res = detect_audio_beats(dummy, max_duration_sec=12.5, timeout_sec=15.0)
    assert res.ok is True
    assert captured["kwargs"]["shell"] is False
    assert captured["kwargs"]["text"] is False
    assert captured["kwargs"]["timeout"] == 15.0
    assert "-t" in captured["cmd"]
    assert captured["cmd"][captured["cmd"].index("-t") + 1] == "12.500"
    assert res.bpm is not None and abs(res.bpm - 120.0) <= 2.5

    # Timeout degrades gracefully.
    def timeout_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 1))

    monkeypatch.setattr("open_edit.agent.skills.beat_detector.subprocess.run", timeout_run)
    timed_out = detect_audio_beats(dummy, timeout_sec=2.0)
    assert timed_out.ok is False
    assert "timed out" in (timed_out.error or "").lower()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_detect_audio_beats_end_to_end_with_real_ffmpeg_wav(tmp_path: Path):
    sr = 22050
    sig, truth = _make_click_track(bpm=120.0, duration_sec=3.5, sample_rate=sr, start_sec=0.5)
    pcm16 = np.clip(sig * 30000.0, -32767, 32767).astype("<i2")

    wav_path = tmp_path / "synthetic_120bpm.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())

    res = detect_audio_beats(wav_path, max_duration_sec=5.0, timeout_sec=20.0)
    assert res.ok is True, res.error
    assert res.bpm is not None
    assert abs(res.bpm - 120.0) <= 2.5
    assert len(res.onsets_sec) == len(truth)
