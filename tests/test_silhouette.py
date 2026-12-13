"""Step 16h: packed silhouette bitmaps, dilation, and point mapping."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.silhouette import (  # noqa: E402
    SilhouetteMask,
    dilate,
    pack_bits,
    unpack_bits,
)


def _mask(width: int, height: int, points=(), **kwargs) -> SilhouetteMask:
    pixels = bytearray(width * height)
    for x, y in points:
        pixels[y * width + x] = 1
    return SilhouetteMask(
        width, height, pixels, kwargs.pop("viewport_width", 100.0),
        kwargs.pop("viewport_height", 100.0), **kwargs,
    )


def test_pack_bits_is_msb_first_and_pads_the_last_byte():
    assert pack_bits([1, 0, 0, 0, 0, 0, 0, 1]) == b"\x81"
    assert pack_bits([1, 0, 1]) == b"\xa0"
    assert pack_bits([]) == b""


def test_pack_unpack_round_trip_handles_unaligned_rows():
    for width, height in ((5, 3), (7, 4), (9, 2), (32, 8)):
        original = [
            1 if (index * 7 + 3) % 11 < 4 else 0
            for index in range(width * height)
        ]
        packed = pack_bits(original)
        decoded = unpack_bits(packed, width, height)
        assert list(decoded) == original


def test_unpack_accepts_base64_and_rejects_a_short_payload():
    payload = base64.b64encode(b"\x80").decode("ascii")
    assert list(unpack_bits(payload, 3, 2)) == [1, 0, 0, 0, 0, 0]
    with pytest.raises(ValueError):
        unpack_bits(payload, 8, 8)
    with pytest.raises(ValueError):
        unpack_bits("not base64!", 3, 2)


def test_dilate_grows_a_single_pixel_and_clips_at_the_edges():
    mask = bytearray(25)
    mask[12] = 1  # centre of 5x5
    grown = dilate(mask, 5, 5, 1)
    assert sum(grown) == 9
    for y in range(1, 4):
        for x in range(1, 4):
            assert grown[y * 5 + x] == 1
    assert grown[0] == 0

    corner = bytearray(25)
    corner[0] = 1
    grown = dilate(corner, 5, 5, 2)
    assert sum(grown) == 9  # 3x3, clipped by the top-left corner
    assert grown[0] == 1 and grown[2] == 1 and grown[10] == 1


def test_dilate_zero_and_large_radius_are_stable():
    mask = bytearray(16)
    mask[5] = 1
    assert dilate(mask, 4, 4, 0) == mask
    grown = dilate(mask, 4, 4, 99)
    assert sum(grown) == 16
    with pytest.raises(ValueError):
        dilate(mask, 3, 5, 1)


def test_mask_bbox_and_empty_state_use_top_down_rows():
    mask = _mask(8, 6, [(1, 0), (4, 2), (2, 5)])
    assert mask.bbox() == (1, 0, 4, 5)
    assert mask.coverage == pytest.approx(3 / 48)
    assert not mask.empty
    assert _mask(4, 4).bbox() is None
    assert _mask(4, 4).empty


def test_margin_converts_to_mask_pixels_with_ceiling():
    mask = _mask(192, 256, viewport_width=384.0, viewport_height=512.0)
    assert mask.radius_for_margin(0.0) == 0
    assert mask.radius_for_margin(6.0) == 3
    assert mask.radius_for_margin(1.0) == 1
    # A non-uniform viewport uses the larger scale, which is conservative.
    stretched = _mask(100, 100, viewport_width=100.0, viewport_height=1000.0)
    assert stretched.radius_for_margin(6.0) == 6


def test_contains_maps_viewport_pixels_and_applies_the_margin():
    mask = _mask(10, 10, [(5, 5)])
    assert mask.contains(55.0, 55.0)
    assert not mask.contains(10.0, 10.0)
    assert mask.contains(44.0, 55.0, margin_px=6.0)   # dilated one mask pixel
    assert not mask.contains(44.0, 55.0, margin_px=0.0)
    assert not mask.contains(-1.0, 5.0)
    assert not mask.contains(100.0, 5.0)
    assert not mask.contains(float("nan"), 5.0)


def test_from_event_decodes_the_protocol_payload():
    bits = base64.b64encode(pack_bits([0, 1, 0, 0])).decode("ascii")
    mask = SilhouetteMask.from_event({
        "width": 2,
        "height": 2,
        "bits": bits,
        "viewport_width": 200.0,
        "viewport_height": 100.0,
        "coverage": 0.25,
        "hash": "beef",
    })
    assert mask.width == 2 and mask.height == 2
    assert mask.bbox() == (1, 0, 1, 0)
    assert mask.coverage == pytest.approx(0.25)
    assert mask.hash == "beef"
    assert mask.contains(150.0, 25.0)  # maps to (1, 0)


def test_constructor_rejects_bad_sizes():
    with pytest.raises(ValueError):
        SilhouetteMask(0, 1, b"", 10.0, 10.0)
    with pytest.raises(ValueError):
        SilhouetteMask(2, 2, b"\x00", 10.0, 10.0)
    with pytest.raises(ValueError):
        SilhouetteMask(2, 2, b"\x00\x00\x00\x00", 0.0, 10.0)
