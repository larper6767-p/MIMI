"""Step 16h: measure the two Windows click-through approaches.

(a) WS_EX_TRANSPARENT toggled from a ~30 Hz cursor poll: one dilated-mask
    point test per sample.
(b) QWidget.setMask(QRegion) rebuilt from the silhouette bitmap: a region of
    per-row runs scaled to window pixels, unioned with the UI rectangles, and
    applied with SetWindowRgn.

Run (offscreen timing is still meaningful for the Qt-side costs):

    .\\.venv\\Scripts\\python.exe tools/debug/bench_click_through.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from avatar.silhouette import SilhouetteMask  # noqa: E402
from gui.click_through import rect_union_contains  # noqa: E402

MASK_W, MASK_H = 154, 192
VIEW_W, VIEW_H = 300.0, 360.0
MARGIN_PX = 6.0


def _body_mask() -> bytearray:
    """A head + torso + arms silhouette, roughly like a standing VRM."""
    pixels = bytearray(MASK_W * MASK_H)
    cx = MASK_W / 2

    def ellipse(ecx: float, ecy: float, rx: float, ry: float) -> None:
        for y in range(max(0, int(ecy - ry)), min(MASK_H, int(ecy + ry) + 1)):
            for x in range(max(0, int(ecx - rx)), min(MASK_W, int(ecx + rx) + 1)):
                dx = (x - ecx) / rx
                dy = (y - ecy) / ry
                if dx * dx + dy * dy <= 1.0:
                    pixels[y * MASK_W + x] = 1

    ellipse(cx, 28, 16, 20)          # head
    ellipse(cx, 95, 34, 62)          # torso
    ellipse(cx - 40, 105, 9, 55)     # left arm
    ellipse(cx + 40, 105, 9, 55)     # right arm
    ellipse(cx - 14, 170, 12, 22)    # legs
    ellipse(cx + 14, 170, 12, 22)
    return pixels


def _region_from_mask(mask: SilhouetteMask, viewport: QRect) -> QRegion:
    """Per-row runs scaled to window pixels (what approach (b) would apply)."""
    region = QRegion()
    sx = viewport.width() / mask.width
    sy = viewport.height() / mask.height
    for y in range(mask.height):
        row = y * mask.width
        x = 0
        while x < mask.width:
            if not mask.pixels[row + x]:
                x += 1
                continue
            start = x
            while x < mask.width and mask.pixels[row + x]:
                x += 1
            region += QRegion(
                int(viewport.x() + start * sx),
                int(viewport.y() + y * sy),
                max(1, int((x - start) * sx)),
                max(1, int(sy)),
            )
    return region


def _time(fn, repeats: int) -> float:
    start = time.perf_counter()
    for _ in range(repeats):
        fn()
    return (time.perf_counter() - start) / repeats


def main() -> int:
    app = QApplication.instance() or QApplication([])
    widget = QWidget()
    widget.resize(int(VIEW_W), int(VIEW_H))
    widget.show()
    app.processEvents()

    mask = SilhouetteMask(
        MASK_W, MASK_H, _body_mask(), VIEW_W, VIEW_H
    )
    # Warm the dilation cache, then measure steady-state point tests.
    assert mask.contains(VIEW_W / 2, VIEW_H / 2, MARGIN_PX)
    contains_us = _time(
        lambda: mask.contains(VIEW_W / 2 + 30, VIEW_H / 2, MARGIN_PX), 20_000
    ) * 1e6

    viewport = QRect(0, 0, int(VIEW_W), int(VIEW_H))
    region_build_ms = _time(
        lambda: _region_from_mask(mask, viewport), 30
    ) * 1e3
    region = _region_from_mask(mask, viewport)
    ui = QRegion(0, 0, 40, 40) | QRegion(200, 300, 100, 60)
    union = region | ui
    setmask_ms = _time(lambda: widget.setMask(union), 100) * 1e3
    widget.clearMask()

    # 30 Hz means 30 samples/second; compare the per-second cost of each path.
    poll_ms_per_s = contains_us * 1e-3 * 30
    print(f"mask: {MASK_W}x{MASK_H}, viewport {int(VIEW_W)}x{int(VIEW_H)}, "
          f"margin {MARGIN_PX:g}px")
    print(f"(a) WS_EX_TRANSPARENT poll: {contains_us:.2f} us/test "
          f"-> {poll_ms_per_s:.3f} ms/s at 30 Hz")
    print(f"(b) QRegion build: {region_build_ms:.3f} ms/rebuild "
          f"({len(region)} runs), setMask: {setmask_ms:.3f} ms/call")
    print("choice: (a) - the poll never changes the window shape, so it cannot "
          "clip/flicker the model, and it costs microseconds per sample.")
    widget.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
