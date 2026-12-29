"""Real-browser checks for the VRM VRoid-style lighting rig.

Skipped when MIMI2, Playwright, Chromium, or Pillow is unavailable.  Verifies
that ``set_lighting`` moves/tints the actual Three.js lights and that the new
defaults keep the pale MToon materials from clipping to flat white.
"""

from __future__ import annotations

import http.server
import io
import math
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")
PIL_Image = pytest.importorskip("PIL.Image")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.lighting import DEFAULT_LIGHTING  # noqa: E402
from avatar.vrm_renderer import build_rest_pose_args, load_vrm_map  # noqa: E402

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"
_INDEX = ROOT / "web" / "vrm" / "index.html"
_VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists() or not _INDEX.exists() or not _VRM_MAP.exists(),
        reason="MIMI2.vrm, web/vrm/index.html, or vrm.json missing",
    ),
]


def _serve_repo():
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT), **kwargs)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _luminance_stats(png: bytes) -> dict[str, float]:
    image = PIL_Image.open(io.BytesIO(png)).convert("RGB")
    width, height = image.size
    crop = image.crop(
        (int(width * 0.2), int(height * 0.08), int(width * 0.8), int(height * 0.98))
    )
    raw = crop.tobytes()
    pixels = [
        (raw[index], raw[index + 1], raw[index + 2])
        for index in range(0, len(raw), 3)
    ]
    luminance = sorted(
        0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in pixels
    )
    total = len(luminance)
    return {
        "mean": sum(luminance) / total,
        "p90": luminance[int(total * 0.90)],
        "p99": luminance[int(total * 0.99)],
        "clipped": sum(1 for value in luminance if value >= 250) / total,
        "bright": sum(1 for value in luminance if value >= 235) / total,
    }


def test_lighting_command_updates_real_lights_without_clipping():
    pose = build_rest_pose_args(load_vrm_map(_VRM_MAP))
    server = _serve_repo()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with sync_playwright() as play:
            try:
                browser = play.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_context(
                viewport={"width": 640, "height": 900}
            ).new_page()
            messages: list[str] = []
            page.on(
                "console",
                lambda msg: messages.append(f"{msg.type}: {msg.text}"),
            )
            page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'",
                timeout=10000,
            )
            page.evaluate(
                """
                ([path, url, pose]) => window.handleCommand(JSON.stringify({
                  type: 'load_model', path, url, rest_pose: pose,
                }))
                """,
                [str(_MIMI2), f"{base}/characters/MIMI2.vrm", pose],
            )
            try:
                page.wait_for_function(
                    "() => window.vrmLoadedGeneration === 1"
                    " && window.vrmSwapSnapshot",
                    timeout=40000,
                )
            except Exception as exc:  # noqa: BLE001 - browser diagnostics
                raise AssertionError(
                    "VRM did not load. Console:\n" + "\n".join(messages[-20:])
                ) from exc
            page.wait_for_timeout(500)

            default = page.evaluate("() => window.vrmLightingState()")
            for key, value in DEFAULT_LIGHTING.items():
                assert default[key] == pytest.approx(value)
            assert default["key_color"] == "#ffffff"
            horizontal = math.radians(DEFAULT_LIGHTING["horizontal_angle"])
            vertical = math.radians(DEFAULT_LIGHTING["vertical_angle"])
            assert default["key_position"] == pytest.approx(
                [
                    math.sin(horizontal) * math.cos(vertical) * 5.0,
                    math.sin(vertical) * 5.0,
                    math.cos(horizontal) * math.cos(vertical) * 5.0,
                ]
            )

            page.evaluate("() => { document.body.style.background = '#20232b'; }")
            page.wait_for_timeout(250)
            stats = _luminance_stats(page.screenshot())
            assert stats["clipped"] <= 0.005, stats
            assert stats["bright"] <= 0.02, stats
            assert stats["p90"] >= 110.0, stats
            assert stats["p99"] <= 225.0, stats

            page.evaluate(
                """
                (payload) => window.handleCommand(JSON.stringify({
                  type: 'set_lighting', ...payload,
                }))
                """,
                {
                    **DEFAULT_LIGHTING,
                    "horizontal_angle": 45.0,
                    "vertical_angle": 15.0,
                    "intensity": 1.4,
                    "color": "#ffd6b0",
                    "ambient_intensity": 0.3,
                    "fill_intensity": 0.1,
                    "rim_intensity": 0.4,
                },
            )
            changed = page.evaluate("() => window.vrmLightingState()")
            assert changed["horizontal_angle"] == pytest.approx(45.0)
            assert changed["vertical_angle"] == pytest.approx(15.0)
            assert changed["intensity"] == pytest.approx(1.4)
            assert changed["key_color"] == "#ffd6b0"
            assert changed["ambient_intensity"] == pytest.approx(0.3)
            assert changed["fill_intensity"] == pytest.approx(0.1)
            assert changed["rim_intensity"] == pytest.approx(0.4)
            assert changed["key_position"] != pytest.approx(default["key_position"])
            page.wait_for_timeout(250)
            warm_stats = _luminance_stats(page.screenshot())
            assert warm_stats["clipped"] <= 0.005, warm_stats
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
