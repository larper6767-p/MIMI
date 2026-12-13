"""Low-resolution VRM silhouette masks for mouse click-through (Step 16h).

The page renders her into a small offscreen target at a few hertz and sends the
alpha coverage as a packed bitmask.  This module turns that payload into a
cheap point test in window coordinates.  It is deliberately Qt-free so the
mapping, dilation, and bounding-box rules can be unit-tested without a GUI.

Bit order is row-major, top-down, most-significant bit first - the page flips
WebGL's bottom-up readback while packing, so row 0 is the top of the window.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "MAX_MASK_SIDE",
    "SilhouetteMask",
    "dilate",
    "pack_bits",
    "unpack_bits",
]

# The page never sends a mask larger than this; it is a safety bound, not the
# render resolution (the page uses at most 192 px on the long side).
MAX_MASK_SIDE = 512


def pack_bits(pixels: Iterable[bool | int]) -> bytes:
    """Pack row-major coverage into bytes, MSB first, with zero padding."""
    bits = [1 if value else 0 for value in pixels]
    out = bytearray((len(bits) + 7) // 8)
    for index, value in enumerate(bits):
        if value:
            out[index >> 3] |= 1 << (7 - (index & 7))
    return bytes(out)


def unpack_bits(raw: bytes | str, width: int, height: int) -> bytearray:
    """Decode a base64 string (or raw bytes) into one byte per pixel."""
    if isinstance(raw, str):
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("bits must be valid base64") from exc
    else:
        data = bytes(raw)
    total = int(width) * int(height)
    if total <= 0:
        raise ValueError("width and height must be positive")
    if len(data) != (total + 7) // 8:
        raise ValueError(
            f"bits length {len(data)} does not match {width}x{height}"
        )
    out = bytearray(total)
    for index in range(total):
        if data[index >> 3] & (1 << (7 - (index & 7))):
            out[index] = 1
    return out


def dilate(mask: bytes | bytearray, width: int, height: int, radius: int) -> bytearray:
    """Grow a binary mask by ``radius`` pixels (square/Chebyshev kernel).

    Uses a separable sliding-window pass so the cost is linear in the number of
    pixels regardless of the radius.  This keeps a 192 px mask cheap even when
    the user configures a large click-through margin.
    """
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    if len(mask) != width * height:
        raise ValueError("mask size does not match width x height")
    radius = int(radius)
    if radius <= 0:
        return bytearray(mask)

    horizontal = bytearray(width * height)
    for y in range(height):
        row = y * width
        count = 0
        for x in range(min(width, radius + 1)):
            count += 1 if mask[row + x] else 0
        for x in range(width):
            if count:
                horizontal[row + x] = 1
            if x - radius >= 0:
                count -= 1 if mask[row + x - radius] else 0
            if x + radius + 1 < width:
                count += 1 if mask[row + x + radius + 1] else 0

    out = bytearray(width * height)
    for x in range(width):
        count = 0
        for y in range(min(height, radius + 1)):
            count += horizontal[y * width + x]
        for y in range(height):
            if count:
                out[y * width + x] = 1
            if y - radius >= 0:
                count -= horizontal[(y - radius) * width + x]
            if y + radius + 1 < height:
                count += horizontal[(y + radius + 1) * width + x]
    return out


class SilhouetteMask:
    """One decoded snapshot of the page's silhouette coverage.

    ``viewport_width`` / ``viewport_height`` are the page's CSS-pixel viewport
    (the web widget's logical size).  Point tests take widget-local pixels, so
    a high-DPI or scaled viewport maps correctly at any mask resolution.
    """

    __slots__ = (
        "width",
        "height",
        "pixels",
        "viewport_width",
        "viewport_height",
        "coverage",
        "hash",
        "_count",
        "_dilated_radius",
        "_dilated_pixels",
    )

    def __init__(
        self,
        width: int,
        height: int,
        pixels: bytes | bytearray,
        viewport_width: float,
        viewport_height: float,
        *,
        coverage: float | None = None,
        hash: str = "",
    ) -> None:
        width = int(width)
        height = int(height)
        if not (0 < width <= MAX_MASK_SIDE and 0 < height <= MAX_MASK_SIDE):
            raise ValueError(f"mask size {width}x{height} is out of range")
        if len(pixels) != width * height:
            raise ValueError("pixels size does not match width x height")
        if not (viewport_width > 0 and viewport_height > 0):
            raise ValueError("viewport size must be positive")
        self.width = width
        self.height = height
        self.pixels = bytes(pixels)
        self.viewport_width = float(viewport_width)
        self.viewport_height = float(viewport_height)
        counted = sum(1 for value in self.pixels if value)
        self._count = counted
        self.coverage = (
            float(coverage) if coverage is not None else counted / (width * height)
        )
        self.hash = str(hash or "")
        self._dilated_radius: int = -1
        self._dilated_pixels: bytearray | None = None

    @classmethod
    def from_event(cls, payload: Mapping[str, Any]) -> SilhouetteMask:
        """Build a mask from a validated ``silhouette_mask`` protocol payload."""
        width = int(payload["width"])
        height = int(payload["height"])
        pixels = unpack_bits(payload["bits"], width, height)
        coverage = payload.get("coverage")
        return cls(
            width,
            height,
            pixels,
            float(payload["viewport_width"]),
            float(payload["viewport_height"]),
            coverage=float(coverage) if coverage is not None else None,
            hash=str(payload.get("hash", "") or ""),
        )

    @property
    def empty(self) -> bool:
        return self._count == 0

    def bbox(self) -> tuple[int, int, int, int] | None:
        """Return (min_x, min_y, max_x, max_y) in mask pixels, or None."""
        min_x = self.width
        min_y = self.height
        max_x = -1
        max_y = -1
        for y in range(self.height):
            row = y * self.width
            for x in range(self.width):
                if self.pixels[row + x]:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
                    if y < min_y:
                        min_y = y
                    if y > max_y:
                        max_y = y
        if max_x < 0:
            return None
        return (min_x, min_y, max_x, max_y)

    def dilated(self, radius: int) -> bytearray:
        """Return (and cache) the mask grown by ``radius`` mask pixels."""
        radius = max(0, int(radius))
        if radius != self._dilated_radius or self._dilated_pixels is None:
            self._dilated_pixels = dilate(
                self.pixels, self.width, self.height, radius
            )
            self._dilated_radius = radius
        return self._dilated_pixels

    def radius_for_margin(self, margin_px: float) -> int:
        """Convert a screen-pixel margin into mask pixels (ceiling)."""
        margin = max(0.0, float(margin_px))
        if margin <= 0.0:
            return 0
        scale = max(
            self.width / self.viewport_width,
            self.height / self.viewport_height,
        )
        return max(1, int(scale * margin + 0.999))

    def contains(self, x: float, y: float, margin_px: float = 0.0) -> bool:
        """Whether a widget-local point is on (or within ``margin_px`` of) her.

        Returns ``False`` for points outside the page viewport, for an empty
        mask, or for non-finite coordinates; callers treat that as empty space
        and may pass the click through.
        """
        x = float(x)
        y = float(y)
        if (
            x != x
            or y != y
            or x < 0.0
            or y < 0.0
            or x >= self.viewport_width
            or y >= self.viewport_height
        ):
            return False
        bx = min(self.width - 1, int(x * self.width / self.viewport_width))
        by = min(self.height - 1, int(y * self.height / self.viewport_height))
        return bool(self.dilated(self.radius_for_margin(margin_px))[by * self.width + bx])
