"""Unit tests for the pure VRM orbit/pan view (Phase 2, Step 16c)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.view import (
    DEFAULT_FOV,
    DEFAULT_PITCH,
    DEFAULT_YAW,
    DEFAULT_ZOOM,
    PAN_LIMIT,
    PITCH_MAX,
    PITCH_MIN,
    ZOOM_MAX,
    ZOOM_MIN,
    VrmView,
)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _right_up(yaw_deg, pitch_deg):
    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    right = (math.cos(yaw), 0.0, -math.sin(yaw))
    up = (
        -math.sin(pitch) * math.sin(yaw),
        math.cos(pitch),
        -math.sin(pitch) * math.cos(yaw),
    )
    return right, up


def test_defaults_round_trip_and_legacy_payloads() -> None:
    view = VrmView()
    assert (view.yaw, view.pitch, view.zoom) == (
        DEFAULT_YAW,
        DEFAULT_PITCH,
        DEFAULT_ZOOM,
    )
    assert (view.pan_x, view.pan_y, view.pan_z) == (0.0, 0.0, 0.0)

    payload = view.to_dict()
    assert VrmView.from_dict(payload) == view
    # Saved state from before Step 16c has no pan keys.
    legacy = {"yaw": 30.0, "pitch": 10.0, "zoom": 0.5}
    assert VrmView.from_dict(legacy) == VrmView(30.0, 10.0, 0.5)


def test_pitch_and_zoom_limits_cover_a_full_orbit_and_face_fill() -> None:
    assert PITCH_MIN == -80.0
    assert PITCH_MAX == 80.0
    assert ZOOM_MIN == pytest.approx(0.08)
    assert VrmView(pitch=-999).clamped().pitch == PITCH_MIN
    assert VrmView(pitch=999).clamped().pitch == PITCH_MAX
    assert VrmView(zoom=0.001).clamped().zoom == ZOOM_MIN
    assert VrmView(zoom=99).clamped().zoom == ZOOM_MAX


def test_yaw_wraps_into_half_open_range() -> None:
    assert VrmView(yaw=400.0).clamped().yaw == pytest.approx(40.0)
    assert VrmView(yaw=-400.0).clamped().yaw == pytest.approx(-40.0)
    assert VrmView(yaw=180.0).clamped().yaw == pytest.approx(-180.0)


def test_orbit_uses_drag_pixels_and_clamps_pitch() -> None:
    view = VrmView(yaw=0.0, pitch=0.0, zoom=1.0).orbited(100.0, 20.0)
    assert view.yaw == pytest.approx(50.0)
    assert view.pitch == pytest.approx(10.0)
    assert VrmView(pitch=0.0).orbited(0.0, 1000.0).pitch == PITCH_MAX
    assert VrmView(pitch=0.0).orbited(0.0, -1000.0).pitch == PITCH_MIN


def test_zoom_step_is_centre_locked_and_clamped() -> None:
    assert VrmView(zoom=1.0).zoomed(1).zoom == pytest.approx(0.9)
    assert VrmView(zoom=1.0).zoomed(-1).zoom == pytest.approx(1.0 / 0.9)
    assert VrmView(zoom=1.0).zoomed(100).zoom == ZOOM_MIN
    # Zoom never changes yaw/pitch/pan.
    view = VrmView(20.0, 5.0, 0.5, 0.1, -0.1, 0.02).zoomed(2)
    assert (view.yaw, view.pitch, view.pan_x, view.pan_y, view.pan_z) == (
        20.0,
        5.0,
        0.1,
        -0.1,
        0.02,
    )


def test_pan_moves_the_model_with_the_cursor_on_screen() -> None:
    """At a front view a right/down drag moves the target left/down."""
    view = VrmView(yaw=0.0, pitch=0.0, zoom=1.0).panned_screen(
        100.0, 40.0, viewport_height=900.0
    )
    units = 2.0 * 1.0 * math.tan(math.radians(DEFAULT_FOV) / 2.0) / 900.0
    assert view.pan_x == pytest.approx(-100.0 * units)
    assert view.pan_y == pytest.approx(40.0 * units)
    assert view.pan_z == pytest.approx(0.0)


def test_pan_uses_the_camera_basis_when_orbited() -> None:
    right, up = _right_up(90.0, 0.0)
    view = VrmView(yaw=90.0, pitch=0.0, zoom=1.0).panned_screen(
        50.0, 25.0, viewport_height=800.0
    )
    units = 2.0 * 1.0 * math.tan(math.radians(DEFAULT_FOV) / 2.0) / 800.0
    assert view.pan_x == pytest.approx(-50.0 * units * right[0])
    assert view.pan_z == pytest.approx(-50.0 * units * right[2])
    assert view.pan_y == pytest.approx(25.0 * units * up[1])


def test_pan_is_resolution_independent_and_zoom_scaled() -> None:
    a = VrmView(zoom=1.0).panned_screen(100.0, 0.0, viewport_height=800.0)
    b = VrmView(zoom=1.0).panned_screen(100.0, 0.0, viewport_height=1600.0)
    assert b.pan_x == pytest.approx(a.pan_x / 2.0)
    c = VrmView(zoom=0.5).panned_screen(100.0, 0.0, viewport_height=800.0)
    assert c.pan_x == pytest.approx(a.pan_x / 2.0)


def test_pan_is_clamped_so_the_model_cannot_be_lost() -> None:
    view = VrmView().panned_screen(100000.0, -100000.0, viewport_height=900.0)
    assert math.hypot(view.pan_x, view.pan_y, view.pan_z) == pytest.approx(
        PAN_LIMIT
    )
    # A per-axis component can never exceed the total budget either.
    assert abs(view.pan_x) <= PAN_LIMIT
    assert abs(view.pan_y) <= PAN_LIMIT


def test_with_helpers_preserve_other_axes() -> None:
    base = VrmView(20.0, 5.0, 0.5, 0.1, -0.1, 0.02)
    assert base.with_yaw(40.0).pan_x == pytest.approx(0.1)
    panned = base.with_pan(0.05, 0.03, 0.01)
    assert (panned.yaw, panned.pitch, panned.zoom) == (20.0, 5.0, 0.5)
    assert (panned.pan_x, panned.pan_y, panned.pan_z) == (
        0.05,
        0.03,
        0.01,
    )


def test_non_finite_inputs_fall_back_to_defaults() -> None:
    view = VrmView.from_dict(
        {
            "yaw": float("nan"),
            "pitch": float("inf"),
            "zoom": "nope",
            "pan_x": None,
            "pan_y": float("-inf"),
            "pan_z": "0.1",
        }
    )
    assert view.yaw == DEFAULT_YAW
    assert view.pitch == DEFAULT_PITCH
    assert view.zoom == DEFAULT_ZOOM
    assert view.pan_x == 0.0
    assert view.pan_y == 0.0
    assert view.pan_z == pytest.approx(0.1)


def test_screen_basis_is_orthonormal() -> None:
    for yaw, pitch in ((0.0, 0.0), (90.0, 45.0), (-137.0, -60.0)):
        right, up = _right_up(yaw, pitch)
        assert _dot(right, right) == pytest.approx(1.0)
        assert _dot(up, up) == pytest.approx(1.0)
        assert _dot(right, up) == pytest.approx(0.0)
