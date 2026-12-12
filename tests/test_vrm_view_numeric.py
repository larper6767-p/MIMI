"""Step 16c numeric camera checks in real Chromium with MIMI2.

Covers: zoom-to-cursor keeps the projected bone under the cursor, the Face
preset centres the head and makes it large, the orbit-pitch clamp, the final
head-yaw/pitch clamp relative to the chest, pan reset, and a precise hit test
while zoomed in.  Skipped when MIMI2, Playwright, or Chromium is unavailable.
"""

from __future__ import annotations

import http.server
import math
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.vrm_renderer import (  # noqa: E402
    build_rest_pose_args,
    load_vrm_map,
)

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


def _frames(page, count=3):
    page.evaluate(
        "(n) => new Promise((resolve) => {"
        " let left = n;"
        " const step = () => { if (left <= 0) { resolve(true); return; }"
        " left -= 1; requestAnimationFrame(step); };"
        " requestAnimationFrame(step); })",
        count,
    )


def _distance(a, b) -> float:
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def test_zoom_preset_pitch_head_clamp_and_hit_test():
    pose = build_rest_pose_args(load_vrm_map(_VRM_MAP))
    server = _serve_repo()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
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
            page.goto(
                f"{base}/web/vrm/index.html", wait_until="domcontentloaded"
            )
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
            _frames(page, 4)

            # ── 1. Wheel zoom keeps the point under the cursor fixed ────────
            before = page.evaluate(
                "() => ({head: window.vrmProjectBone('head'),"
                " view: window.vrmViewState()})"
            )
            page.evaluate(
                """
                ([x, y]) => window.handleCommand(JSON.stringify({
                  type: 'zoom_at', x, y, steps: 4,
                }))
                """,
                [before["head"]["x"], before["head"]["y"]],
            )
            _frames(page, 3)
            after = page.evaluate(
                "() => ({head: window.vrmProjectBone('head'),"
                " view: window.vrmViewState()})"
            )
            assert after["view"]["zoom"] < before["view"]["zoom"], (
                "wheel-in did not reduce the camera distance"
            )
            # The head bone is the focus; it must stay under the cursor.
            drift = _distance(before["head"], after["head"])
            assert drift < 1.5, f"zoom-to-cursor drifted {drift:.2f} px"

            # ── 2. Face preset centres the head and fills the frame ─────────
            page.evaluate(
                "() => window.handleCommand(JSON.stringify("
                "{type: 'view_preset', name: 'face'}))"
            )
            page.wait_for_timeout(450)
            _frames(page, 4)
            face = page.evaluate(
                "() => ({head: window.vrmProjectBone('head'),"
                " neck: window.vrmProjectBone('neck'),"
                " hips: window.vrmProjectBone('hips'),"
                " view: window.vrmViewState()})"
            )
            assert abs(face["head"]["x"] - 320.0) < 4.0
            assert abs(face["head"]["y"] - 450.0) < 4.0
            head_size_px = _distance(face["head"], face["neck"])
            assert head_size_px > 90.0, (
                f"Face preset left the head only {head_size_px:.1f} px tall"
            )
            assert face["view"]["zoom"] < 0.4

            # ── 3. Hit test still works while zoomed in ────────────────────
            page.wait_for_timeout(400)  # requestRaycast debounce off a view move
            page.evaluate(
                """
                ([x, y]) => window.handleCommand(JSON.stringify({
                  type: 'hit_test', x, y, precise: true,
                }))
                """,
                [face["head"]["x"], face["head"]["y"]],
            )
            try:
                page.wait_for_function(
                    "() => window.vrmLastHit !== undefined"
                    " && window.vrmLastHit !== null",
                    timeout=3000,
                )
            except Exception:  # noqa: BLE001 - diagnostics
                pass
            hit = page.evaluate("() => window.vrmLastHit")
            assert hit and hit["inside"] is True, (
                "hit_test failed at the zoomed-in head position: "
                f"{hit!r}"
            )

            # ── 4. Orbit pitch clamps at ±80° ──────────────────────────────
            page.evaluate(
                "() => window.handleCommand(JSON.stringify({"
                "type: 'set_view', yaw: 11, pitch: 500, zoom: 0.3}))"
            )
            _frames(page, 2)
            assert page.evaluate(
                "() => window.vrmViewState().pitch"
            ) == pytest.approx(80.0)
            page.evaluate(
                "() => window.handleCommand(JSON.stringify({"
                "type: 'set_view', yaw: 11, pitch: -500, zoom: 0.3}))"
            )
            _frames(page, 2)
            assert page.evaluate(
                "() => window.vrmViewState().pitch"
            ) == pytest.approx(-80.0)

            # ── 5. Final head clamp relative to the chest ──────────────────
            page.evaluate(
                "() => window.handleCommand(JSON.stringify({"
                "type: 'view_preset', name: 'full_body'}))"
            )
            page.wait_for_timeout(450)
            _frames(page, 3)

            def set_intents(head_y=0.0, neck_y=0.0, head_x=0.0, neck_x=0.0):
                page.evaluate(
                    """
                    ([hy, ny, hx, nx]) => window.handleCommand(
                      JSON.stringify({
                        type: 'set_intents',
                        pose: {
                          bones: {
                            head: {x: hx, y: hy, z: 0},
                            neck: {x: nx, y: ny, z: 0},
                            chest: {x: 0, y: 0, z: 0},
                            upperChest: {x: 0, y: 0, z: 0},
                            spine: {x: 0, y: 0, z: 0},
                          },
                          look_at: {yaw: 0, pitch: 0},
                        },
                      })
                    )
                    """,
                    [head_y, neck_y, head_x, neck_x],
                )
                _frames(page, 3)

            set_intents(
                head_y=math.radians(70.0),
                neck_y=math.radians(70.0),
            )
            yaw_angles = page.evaluate("() => window.vrmHeadAngles()")
            assert abs(yaw_angles["yaw"]) <= 50.0 + 0.5, yaw_angles

            set_intents(
                head_x=math.radians(60.0),
                neck_x=math.radians(60.0),
            )
            pitch_angles = page.evaluate("() => window.vrmHeadAngles()")
            assert abs(pitch_angles["pitch"]) <= 35.0 + 0.5, pitch_angles

            set_intents()
            _frames(page, 3)

            # ── 6. Full body resets pan and zoom ───────────────────────────
            page.evaluate(
                "() => window.handleCommand(JSON.stringify({"
                "type: 'set_view', yaw: 11, pitch: 3, zoom: 0.5,"
                " pan_x: 0.2, pan_y: 0.1, pan_z: 0.05}))"
            )
            _frames(page, 2)
            moved = page.evaluate("() => window.vrmViewState()")
            assert math.hypot(
                moved["panX"], moved["panY"], moved["panZ"]
            ) > 0.05
            page.evaluate(
                "() => window.handleCommand(JSON.stringify("
                "{type: 'view_preset', name: 'full_body'}))"
            )
            page.wait_for_timeout(450)
            _frames(page, 4)
            reset = page.evaluate("() => window.vrmViewState()")
            assert reset["zoom"] == pytest.approx(1.0, abs=1e-3)
            assert abs(reset["panX"]) < 1e-3
            assert abs(reset["panY"]) < 1e-3
            assert abs(reset["panZ"]) < 1e-3

            browser.close()
    finally:
        server.shutdown()
        server.server_close()
