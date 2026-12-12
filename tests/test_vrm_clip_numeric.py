"""Step 16 numeric VRMA checks in a real Chromium page with MIMI2.

Covers: a clip moves a bone, director intents stay additive on top of it,
missing humanoid bones are skipped, and the pose returns to rest afterwards.
Skipped when MIMI2, Playwright, or Chromium is unavailable.
"""

from __future__ import annotations

import http.server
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
_NOD = ROOT / "assets" / "animations" / "nod.vrma"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists()
        or not _INDEX.exists()
        or not _VRM_MAP.exists()
        or not _NOD.exists(),
        reason="MIMI2.vrm, web/vrm/index.html, vrm.json, or nod.vrma missing",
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


def _quat_dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def test_clip_moves_bone_blends_under_intents_and_returns_to_rest():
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
                    timeout=30000,
                )
            except Exception as exc:  # noqa: BLE001 - browser diagnostics
                raise AssertionError(
                    "VRM did not load. Console:\n" + "\n".join(messages[-20:])
                ) from exc

            page.wait_for_function(
                "() => new Promise((resolve) => requestAnimationFrame("
                "() => requestAnimationFrame(() => resolve(true))))"
            )
            rest_q = page.evaluate("() => window.vrmBoneQuaternion('head')")
            page.evaluate(
                """
                (url) => window.handleCommand(JSON.stringify({
                  type: 'play_clip', name: 'nod', url, loops: 1,
                }))
                """,
                f"{base}/assets/animations/nod.vrma",
            )
            page.wait_for_function(
                "() => window.vrmClipState().active", timeout=10000
            )
            page.wait_for_timeout(350)
            moving_q = page.evaluate("() => window.vrmBoneQuaternion('head')")
            assert _quat_dot(rest_q, moving_q) < 0.999, (
                "the nod clip did not move the head bone"
            )

            # Bone-skip: hide one normalized bone from the vendored clip builder
            # and confirm only that track disappears.
            tracks = page.evaluate(
                """
                () => {
                  const vrm = window.vrm;
                  const headName =
                    vrm.humanoid.getNormalizedBoneNode('head').name;
                  const neckName =
                    vrm.humanoid.getNormalizedBoneNode('neck').name;
                  const original = vrm.humanoid.getNormalizedBoneNode;
                  vrm.humanoid.getNormalizedBoneNode = function (name) {
                    return name === 'head' ? null : original.call(this, name);
                  };
                  const names = window.vrmClipTrackNames('nod');
                  vrm.humanoid.getNormalizedBoneNode = original;
                  return {names, headName, neckName};
                }
                """
            )
            assert f"{tracks['neckName']}.quaternion" in tracks["names"]
            assert f"{tracks['headName']}.quaternion" not in tracks["names"]

            # Blend order: freeze the clip, then add a director intent.  The
            # bone must move again, proving intents are applied on top.
            page.evaluate("() => window.vrmPauseClip(true)")
            page.wait_for_function(
                "() => new Promise((resolve) => requestAnimationFrame("
                "() => requestAnimationFrame(() => resolve(true))))"
            )
            paused_q = page.evaluate("() => window.vrmBoneQuaternion('head')")
            page.evaluate(
                """
                () => window.handleCommand(JSON.stringify({
                  type: 'set_intents',
                  pose: {bones: {head: {x: 0.5}}, look_at: {yaw: 0, pitch: 0}},
                }))
                """
            )
            page.wait_for_function(
                "() => new Promise((resolve) => requestAnimationFrame("
                "() => requestAnimationFrame(() => resolve(true))))"
            )
            layered_q = page.evaluate("() => window.vrmBoneQuaternion('head')")
            assert _quat_dot(paused_q, layered_q) < 0.99, (
                "director intent was not additive on top of the clip"
            )
            page.evaluate(
                """
                () => window.handleCommand(JSON.stringify({
                  type: 'set_intents',
                  pose: {bones: {}, look_at: {yaw: 0, pitch: 0}},
                }))
                """
            )
            page.wait_for_function(
                "() => new Promise((resolve) => requestAnimationFrame("
                "() => requestAnimationFrame(() => resolve(true))))"
            )

            page.evaluate("() => window.vrmPauseClip(false)")
            page.wait_for_function(
                "() => !window.vrmClipState().active", timeout=5000
            )
            page.wait_for_function(
                "() => new Promise((resolve) => requestAnimationFrame("
                "() => requestAnimationFrame("
                "() => requestAnimationFrame(() => resolve(true)))))"
            )
            final_q = page.evaluate("() => window.vrmBoneQuaternion('head')")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    assert _quat_dot(rest_q, final_q) > 0.999, (
        "the head did not return to its rest pose after the clip"
    )
