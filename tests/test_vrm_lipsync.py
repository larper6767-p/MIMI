"""Numeric tests for the VRM mouth shaper (Phase 2, Step 16d).

Pure fake-clock series, no Qt/audio: cap, gate, exact close, frame-rate
independence, jump limit, and capability-aware viseme selection.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_lipsync import (  # noqa: E402
    MAX_FRAME_JUMP,
    VISEME_CYCLE,
    VrmMouthShaper,
)
from lipsync import index_envelope  # noqa: E402

ALL = {"aa", "oh", "ou", "ih", "ee"}


def _run(shaper, raws, dt, available=ALL):
    return [shaper.update(raw, dt, available) for raw in raws]


def _speech_like(n, fps):
    """Deterministic syllable-ish raw envelope sampled at *fps*."""
    out = []
    for i in range(n):
        t = i / fps
        value = max(0.0, math.sin(2 * math.pi * 4.0 * t)) ** 1.5
        if (t % 3.0) > 2.4:
            value = 0.0
        out.append(value)
    return out


def test_mouth_never_exceeds_mouth_max() -> None:
    shaper = VrmMouthShaper(mouth_max=0.55, mouth_gain=2.5)
    frames = _run(shaper, [1.0] * 120, 1 / 30)
    assert max(f.total for f in frames) <= 0.55 + 1e-9
    assert max(f.open for f in frames) <= 0.55 + 1e-9


def test_silence_closes_exactly_to_zero() -> None:
    shaper = VrmMouthShaper()
    _run(shaper, [1.0] * 30, 1 / 30)
    assert shaper.current > 0.1
    frames = _run(shaper, [0.0] * 120, 1 / 30)
    assert frames[-1].total == 0.0
    assert shaper.current == 0.0


def test_mouth_floor_is_a_noise_gate() -> None:
    shaper = VrmMouthShaper(mouth_floor=0.2)
    assert shaper.target_for(0.1) == 0.0
    assert shaper.target_for(0.2) == 0.0
    assert shaper.target_for(0.21) > 0.0
    assert shaper.target_for(1.0) == pytest.approx(0.55)


def test_no_per_frame_jump_above_the_stated_limit() -> None:
    shaper = VrmMouthShaper()
    raws = [0.0] * 10 + [1.0] * 10 + [0.0] * 10
    frames = _run(shaper, raws, 1 / 30)
    deltas = [
        abs(b.total - a.total) for a, b in zip(frames, frames[1:])
    ]
    assert max(deltas) <= MAX_FRAME_JUMP


def test_30_and_60_fps_agree_within_tolerance() -> None:
    raws_60 = _speech_like(240, 60)
    raws_30 = _speech_like(120, 30)

    def series(raws, fps):
        shaper = VrmMouthShaper()
        return [
            f.total for f in _run(shaper, raws, 1.0 / fps)
        ]

    at_60 = series(raws_60, 60)
    at_30 = series(raws_30, 30)
    # Compare at the shared 30 fps timestamps.
    pairs = [(at_30[i], at_60[2 * i]) for i in range(len(at_30))]
    worst = max(abs(a - b) for a, b in pairs)
    # Half a tick of target-sampling skew on a rising edge; the exponential
    # smoothing itself composes exactly across ticks.
    assert worst < 0.05, f"30 vs 60 fps differ by {worst:.3f}"


def test_viseme_cycle_is_capability_aware() -> None:
    full = VrmMouthShaper()
    frame = full.update(1.0, 1.0, ALL)
    assert frame.viseme in VISEME_CYCLE
    assert frame.viseme_weight > 0.0
    assert frame.open + frame.viseme_weight == pytest.approx(frame.total)

    only_aa = VrmMouthShaper()
    frame = only_aa.update(1.0, 1.0, {"aa"})
    assert frame.viseme == ""
    assert frame.viseme_weight == 0.0
    assert frame.open == pytest.approx(frame.total)

    without_oh = VrmMouthShaper()
    frame = without_oh.update(1.0, 1.0, {"aa", "ou", "ih", "ee"})
    assert frame.viseme != "oh"
    assert frame.open > 0.0

    no_aa = VrmMouthShaper()
    frame = no_aa.update(1.0, 1.0, {"oh"})
    assert frame.open == 0.0
    assert frame.viseme == "oh"
    assert frame.viseme_weight == pytest.approx(frame.total)


def test_offset_shifts_envelope_position() -> None:
    env = [i / 10.0 for i in range(10)]
    frame_ms = 33.0
    for pos in (0.0, 100.0, 250.0):
        shifted = index_envelope(env, frame_ms, pos, offset_ms=66.0)
        plain = index_envelope(env, frame_ms, pos + 66.0, offset_ms=0.0)
        assert shifted == plain
