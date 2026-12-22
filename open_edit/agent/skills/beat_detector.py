"""Lightweight pure-NumPy audio onset and beat detector (zero extra dependencies).

Decodes mono float32 PCM via FFmpeg (``shell=False`` with bounded duration and
timeout) and extracts musical onsets, estimated BPM, beat timestamps, and
downbeats using Hann-windowed STFT spectral flux and adaptive thresholding.

Degrades gracefully with a structured ``ok=False`` result when FFmpeg is
missing, the input file does not exist, or decoding fails.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
from pydantic import BaseModel, Field

DEFAULT_SAMPLE_RATE = 22050
DEFAULT_FRAME_SIZE = 1024
DEFAULT_HOP_SIZE = 256
DEFAULT_MAX_DURATION_SEC = 300.0
DEFAULT_TIMEOUT_SEC = 30.0
DEFAULT_MIN_BPM = 60.0
DEFAULT_MAX_BPM = 200.0


class BeatDetectionResult(BaseModel):
    """Structured output from onset/beat analysis."""

    ok: bool = True
    error: str | None = None
    sample_rate: int = DEFAULT_SAMPLE_RATE
    duration_sec: float = 0.0
    bpm: float | None = None
    onsets_sec: list[float] = Field(default_factory=list)
    beats_sec: list[float] = Field(default_factory=list)
    downbeats_sec: list[float] = Field(default_factory=list)


def _estimate_bpm_from_envelope(
    flux: np.ndarray,
    *,
    sample_rate: int,
    hop_size: int,
    min_bpm: float,
    max_bpm: float,
) -> float | None:
    """Estimate tempo (BPM) via autocorrelation of the onset-strength envelope."""
    fps = sample_rate / float(hop_size)
    min_lag = max(1, math.floor(fps * 60.0 / max_bpm))
    max_lag = min(len(flux) - 1, math.ceil(fps * 60.0 / min_bpm))
    if max_lag <= min_lag or len(flux) < max_lag + 2:
        return None

    centered = flux - float(np.mean(flux))
    energy = float(np.dot(centered, centered))
    if not math.isfinite(energy) or energy <= 1e-12:
        return None

    # FFT autocorrelation (O(N log N), pure NumPy).
    n_fft = 1 << math.ceil(math.log2(2 * len(centered)))
    spec = np.fft.rfft(centered, n=n_fft)
    ac = np.fft.irfft(spec * np.conj(spec), n=n_fft)[: len(centered)]
    ac = ac / energy

    window = ac[min_lag : max_lag + 1]
    if window.size == 0 or not np.any(np.isfinite(window)):
        return None

    # Prefer the strongest autocorrelation peak in the valid BPM range.
    best_idx = int(np.argmax(window))
    best_val = float(window[best_idx])
    if not math.isfinite(best_val) or best_val < 0.08:
        return None

    lag = float(min_lag + best_idx)
    # Parabolic interpolation around the discrete peak for sub-frame BPM accuracy.
    if 0 < best_idx < len(window) - 1:
        y0 = float(window[best_idx - 1])
        y1 = float(window[best_idx])
        y2 = float(window[best_idx + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = 0.5 * (y0 - y2) / denom
            if -0.5 <= delta <= 0.5:
                lag += delta

    bpm = 60.0 * fps / lag
    if not math.isfinite(bpm) or bpm < min_bpm * 0.95 or bpm > max_bpm * 1.05:
        return None
    return round(bpm, 2)


def _refine_bpm_with_onsets(
    onsets_sec: list[float],
    envelope_bpm: float | None,
    *,
    min_bpm: float,
    max_bpm: float,
) -> float | None:
    """Refine BPM using inter-onset intervals when clear regular impulses exist."""
    if len(onsets_sec) < 3:
        return envelope_bpm

    diffs = np.diff(np.asarray(onsets_sec, dtype=np.float64))
    min_ioi = 60.0 / max_bpm
    max_ioi = 60.0 / min_bpm
    valid = diffs[(diffs >= min_ioi * 0.9) & (diffs <= max_ioi * 1.1)]
    if valid.size < 2:
        return envelope_bpm

    median_ioi = float(np.median(valid))
    if median_ioi <= 1e-6 or not math.isfinite(median_ioi):
        return envelope_bpm

    # Measure regularity: if most IOIs sit tightly around the median, use IOI BPM.
    rel_spread = float(np.median(np.abs(valid - median_ioi)) / median_ioi)
    ioi_bpm = 60.0 / median_ioi
    if min_bpm <= ioi_bpm <= max_bpm and (rel_spread < 0.12 or envelope_bpm is None):
        return round(ioi_bpm, 2)
    return envelope_bpm


def _derive_beats_and_downbeats(
    onsets_sec: list[float],
    bpm: float | None,
    duration_sec: float,
    *,
    beats_per_bar: int = 4,
) -> tuple[list[float], list[float]]:
    """Produce beat timestamps and bar downbeats anchored to detected onsets."""
    if not onsets_sec:
        return [], []
    if bpm is None or bpm <= 0 or not math.isfinite(bpm):
        beats = list(onsets_sec)
        downbeats = beats[:: max(1, beats_per_bar)]
        return beats, downbeats

    period = 60.0 / bpm
    snap_tol = min(0.12, period * 0.25)

    # Pick anchor phase from the onset with the most grid-aligned matches.
    best_anchor = onsets_sec[0]
    best_score = -1
    for candidate in onsets_sec[: min(16, len(onsets_sec))]:
        score = sum(
            1
            for t in onsets_sec
            if abs(((t - candidate) / period) - round((t - candidate) / period)) * period
            <= snap_tol
        )
        if score > best_score:
            best_score = score
            best_anchor = candidate

    # Walk backward to first non-negative beat, then forward across duration.
    first_beat = best_anchor
    while first_beat - period >= -1e-6:
        first_beat = max(0.0, first_beat - period)
        if first_beat == 0.0:
            break

    beats: list[float] = []
    t = first_beat
    onset_arr = np.asarray(onsets_sec, dtype=np.float64)
    while t <= duration_sec + 1e-6:
        idx = int(np.argmin(np.abs(onset_arr - t)))
        nearest = float(onset_arr[idx])
        snapped = nearest if abs(nearest - t) <= snap_tol else t
        val = round(max(0.0, snapped), 4)
        if not beats or val > beats[-1] + 1e-3:
            beats.append(val)
        t += period

    downbeats = beats[:: max(1, beats_per_bar)]
    return beats, downbeats


def detect_onsets_from_pcm(
    samples: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    *,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    sensitivity: float = 1.5,
    min_gap_sec: float = 0.12,
    min_bpm: float = DEFAULT_MIN_BPM,
    max_bpm: float = DEFAULT_MAX_BPM,
    beats_per_bar: int = 4,
    silence_floor: float = 1e-5,
) -> BeatDetectionResult:
    """Detect onsets, BPM, beats, and downbeats from a 1D float PCM NumPy array.

    Safe on empty, very short, silent, constant-DC, or non-finite audio arrays
    (never emits ``NaN`` or raises divide-by-zero errors).
    """
    if sample_rate <= 0:
        return BeatDetectionResult(
            ok=False,
            error="sample_rate must be positive",
            sample_rate=DEFAULT_SAMPLE_RATE,
        )
    if frame_size < 16 or hop_size < 1 or hop_size > frame_size:
        return BeatDetectionResult(
            ok=False,
            error="Invalid frame_size/hop_size configuration",
            sample_rate=sample_rate,
        )

    arr = np.asarray(samples, dtype=np.float32)
    arr = np.mean(arr, axis=-1, dtype=np.float32) if arr.ndim > 1 else arr.reshape(-1)

    duration_sec = round(len(arr) / float(sample_rate), 4) if arr.size else 0.0
    if arr.size < frame_size:
        return BeatDetectionResult(
            ok=True,
            sample_rate=sample_rate,
            duration_sec=duration_sec,
        )

    # Sanitize non-finite values and remove any constant DC offset.
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    arr = arr - float(np.mean(arr))

    peak = float(np.max(np.abs(arr)))
    rms = float(np.sqrt(np.mean(arr * arr)))
    if not math.isfinite(peak) or peak < silence_floor or rms < silence_floor * 0.1:
        return BeatDetectionResult(
            ok=True,
            sample_rate=sample_rate,
            duration_sec=duration_sec,
        )

    # Normalize amplitude so thresholds are independent of input gain.
    arr = arr / peak

    # Vectorized STFT framing using sliding_window_view (zero Python frame loop).
    n_frames = 1 + (arr.size - frame_size) // hop_size
    if n_frames < 3:
        return BeatDetectionResult(
            ok=True,
            sample_rate=sample_rate,
            duration_sec=duration_sec,
        )

    windows = np.lib.stride_tricks.sliding_window_view(arr, frame_size)[
        ::hop_size
    ][:n_frames]
    hann = np.hanning(frame_size).astype(np.float32)
    mag = np.abs(np.fft.rfft(windows * hann, axis=1))
    log_mag = np.log1p(5.0 * mag)

    # Half-wave rectified spectral flux.
    diff = np.maximum(0.0, np.diff(log_mag, axis=0))
    flux = np.zeros(n_frames, dtype=np.float64)
    flux[1:] = np.sum(diff, axis=1, dtype=np.float64)
    flux = np.nan_to_num(flux, nan=0.0, posinf=0.0, neginf=0.0)

    # Reject stationary tones (e.g. steady pure sine waves) whose spectral flux
    # is only tiny window-leakage jitter relative to mean frame spectral energy.
    spec_mean = float(np.mean(np.sum(log_mag, axis=1, dtype=np.float64)))
    flux_max = float(np.max(flux))
    flux_std = float(np.std(flux))
    if (
        not math.isfinite(flux_max)
        or flux_max <= 1e-6
        or flux_std <= 1e-8
        or (spec_mean > 0.0 and flux_max < 0.15 * spec_mean)
    ):
        return BeatDetectionResult(
            ok=True,
            sample_rate=sample_rate,
            duration_sec=duration_sec,
        )

    # Local adaptive mean threshold over +/-0.25s neighborhood.
    fps = sample_rate / float(hop_size)
    half_win = max(2, round(0.25 * fps))
    kernel_size = 2 * half_win + 1
    kernel = np.ones(kernel_size, dtype=np.float64) / float(kernel_size)
    padded = np.pad(flux, (half_win, half_win), mode="edge")
    local_mean = np.convolve(padded, kernel, mode="valid")[:n_frames]

    min_flux = max(0.08 * flux_max, 0.15 * spec_mean)
    threshold = local_mean + float(sensitivity) * flux_std + min_flux

    # Strict local maxima above adaptive threshold.
    candidates: list[tuple[int, float]] = []
    for i in range(1, n_frames - 1):
        val = float(flux[i])
        if val >= float(threshold[i]) and val >= float(flux[i - 1]) and val > float(flux[i + 1]):
            candidates.append((i, val))
    if n_frames >= 2 and float(flux[-1]) >= float(threshold[-1]) and float(flux[-1]) > float(flux[-2]):
        candidates.append((n_frames - 1, float(flux[-1])))

    # Enforce minimum inter-onset spacing, keeping the stronger peak when colliding.
    min_gap_frames = max(1, round(min_gap_sec * fps))
    kept: list[tuple[int, float]] = []
    for idx, val in candidates:
        if not kept or (idx - kept[-1][0]) >= min_gap_frames:
            kept.append((idx, val))
        elif val > kept[-1][1]:
            kept[-1] = (idx, val)

    # Map spectral-flux peak frame index to event timestamp.
    # For a Hann window, spectral flux peaks as the transient crosses the
    # rising center of frame i (~frame_size / 2 samples after frame start).
    center_offset_sec = (frame_size * 0.5) / float(sample_rate)
    onsets_sec = [
        round(min(duration_sec, max(0.0, (idx * hop_size) / float(sample_rate) + center_offset_sec)), 4)
        for idx, _ in kept
    ]

    envelope_bpm = _estimate_bpm_from_envelope(
        flux,
        sample_rate=sample_rate,
        hop_size=hop_size,
        min_bpm=min_bpm,
        max_bpm=max_bpm,
    )
    bpm = _refine_bpm_with_onsets(
        onsets_sec,
        envelope_bpm,
        min_bpm=min_bpm,
        max_bpm=max_bpm,
    )
    beats_sec, downbeats_sec = _derive_beats_and_downbeats(
        onsets_sec,
        bpm,
        duration_sec,
        beats_per_bar=beats_per_bar,
    )

    return BeatDetectionResult(
        ok=True,
        sample_rate=sample_rate,
        duration_sec=duration_sec,
        bpm=bpm,
        onsets_sec=onsets_sec,
        beats_sec=beats_sec,
        downbeats_sec=downbeats_sec,
    )


def detect_audio_beats(
    audio_path: str | Path,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    max_duration_sec: float | None = DEFAULT_MAX_DURATION_SEC,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    ffmpeg_bin: str | None = None,
    sensitivity: float = 1.5,
    min_gap_sec: float = 0.12,
    min_bpm: float = DEFAULT_MIN_BPM,
    max_bpm: float = DEFAULT_MAX_BPM,
    beats_per_bar: int = 4,
) -> BeatDetectionResult:
    """Decode *audio_path* to mono float32 PCM with FFmpeg and detect beats/onsets.

    Uses ``subprocess.run(..., shell=False, timeout=timeout_sec)`` with raw
    binary stdout and optional ``-t max_duration_sec`` to cap memory use on
    long media files. Never raises on missing FFmpeg or unreadable media —
    returns ``BeatDetectionResult(ok=False, error=...)`` instead.
    """
    path = Path(audio_path)
    if not path.is_file():
        return BeatDetectionResult(
            ok=False,
            error=f"Audio file not found: {path}",
            sample_rate=sample_rate,
        )
    if sample_rate <= 0:
        return BeatDetectionResult(
            ok=False,
            error="sample_rate must be positive",
            sample_rate=DEFAULT_SAMPLE_RATE,
        )
    if max_duration_sec is not None and (
        not math.isfinite(max_duration_sec) or max_duration_sec <= 0
    ):
        return BeatDetectionResult(
            ok=False,
            error="max_duration_sec must be a positive finite number",
            sample_rate=sample_rate,
        )

    binary = ffmpeg_bin or shutil.which("ffmpeg")
    if not binary:
        return BeatDetectionResult(
            ok=False,
            error="ffmpeg binary not found on PATH",
            sample_rate=sample_rate,
        )

    cmd: list[str] = [
        binary,
        "-hide_banner",
        "-v",
        "error",
        "-i",
        str(path),
        "-vn",
    ]
    if max_duration_sec is not None:
        cmd += ["-t", f"{float(max_duration_sec):.3f}"]
    cmd += [
        "-ac",
        "1",
        "-ar",
        str(int(sample_rate)),
        "-f",
        "f32le",
        "pipe:1",
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=False,
            shell=False,
            check=False,
            timeout=timeout_sec,
        )
    except FileNotFoundError:
        return BeatDetectionResult(
            ok=False,
            error=f"ffmpeg binary not found: {binary}",
            sample_rate=sample_rate,
        )
    except subprocess.TimeoutExpired:
        return BeatDetectionResult(
            ok=False,
            error=f"ffmpeg PCM decode timed out after {timeout_sec}s",
            sample_rate=sample_rate,
        )
    except OSError as exc:
        return BeatDetectionResult(
            ok=False,
            error=f"ffmpeg execution error: {exc}",
            sample_rate=sample_rate,
        )

    if proc.returncode != 0:
        stderr_msg = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        last_line = stderr_msg.splitlines()[-1] if stderr_msg else f"exit code {proc.returncode}"
        return BeatDetectionResult(
            ok=False,
            error=f"ffmpeg decode failed: {last_line}",
            sample_rate=sample_rate,
        )

    raw = proc.stdout or b""
    usable_bytes = len(raw) - (len(raw) % 4)
    if usable_bytes <= 0:
        return BeatDetectionResult(
            ok=True,
            sample_rate=sample_rate,
            duration_sec=0.0,
        )

    samples = np.frombuffer(raw[:usable_bytes], dtype="<f4")
    return detect_onsets_from_pcm(
        samples,
        sample_rate=sample_rate,
        sensitivity=sensitivity,
        min_gap_sec=min_gap_sec,
        min_bpm=min_bpm,
        max_bpm=max_bpm,
        beats_per_bar=beats_per_bar,
    )


def snap_timestamps_to_beats(
    timestamps: list[float],
    beats: list[float],
    *,
    max_snap_sec: float = 0.25,
) -> list[float]:
    """Snap each timestamp to the closest valid beat within *max_snap_sec*."""
    valid_beats = sorted(
        float(b)
        for b in beats
        if isinstance(b, (int, float)) and not isinstance(b, bool) and math.isfinite(b) and b >= 0.0
    )
    if not valid_beats:
        return [float(t) for t in timestamps]

    snapped: list[float] = []
    for raw_t in timestamps:
        t = float(raw_t)
        nearest = min(valid_beats, key=lambda b: abs(b - t))
        snapped.append(nearest if abs(nearest - t) <= max_snap_sec else t)
    return snapped


__all__ = [
    "DEFAULT_FRAME_SIZE",
    "DEFAULT_HOP_SIZE",
    "DEFAULT_MAX_BPM",
    "DEFAULT_MAX_DURATION_SEC",
    "DEFAULT_MIN_BPM",
    "DEFAULT_SAMPLE_RATE",
    "DEFAULT_TIMEOUT_SEC",
    "BeatDetectionResult",
    "detect_audio_beats",
    "detect_onsets_from_pcm",
    "snap_timestamps_to_beats",
]
