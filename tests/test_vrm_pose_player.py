"""Step 17 pose-player browser test (real MIMI2, slow).

Checks that expanded pose keys move the rig, the layer fades in, and stop
clears it without leaving a stale rotation.  Skipped without Chromium/MIMI2.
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

from avatar.vrm_renderer import build_rest_pose_args, load_vrm_map  # noqa: E402

MIMI2 = ROOT / "characters" / "MIMI2.vrm"
INDEX = ROOT / "web" / "vrm" / "index.html"
VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not MIMI2.exists() or not INDEX.exists() or not VRM_MAP.exists(),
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


def _head_y(page):
    return page.evaluate(
        "() => window.vrm.humanoid.getNormalizedBoneNode('head').rotation.y"
    )


def test_pose_player_moves_fades_and_stops():
    server = _serve_repo()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    pose = build_rest_pose_args(load_vrm_map(VRM_MAP))
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_context(viewport={"width": 640, "height": 900}).new_page()
            errors: list[str] = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            try:
                page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
                page.wait_for_function(
                    "() => typeof window.handleCommand === 'function'", timeout=10000
                )
                page.evaluate(
                    "([path, url, pose]) => window.handleCommand(JSON.stringify({"
                    " type: 'load_model', path, url, rest_pose: pose }))",
                    [str(MIMI2), f"{base}/characters/MIMI2.vrm", pose],
                )
                page.wait_for_function(
                    "() => window.vrmLoadedGeneration === 1 && window.vrmSwapSnapshot",
                    timeout=40000,
                )
                _frames(page, 5)
                rest_y = _head_y(page)

                page.evaluate(
                    """() => window.vrmPlayPoseTimeline({
                      name: 'test',
                      keys: [
                        {t: 0, ease: 'linear', bones: {head: {y: 0}}},
                        {t: 4, ease: 'linear', bones: {head: {y: 40}}},
                      ],
                      loops: 1,
                      speed: 1,
                      fade_in_ms: 220,
                      fade_out_ms: 220,
                      max_speed: 540,
                    })"""
                )
                assert page.evaluate("window.vrmPoseState().active") is True
                _frames(page, 2)
                early = page.evaluate("window.vrmPoseState()")
                assert 0.0 < early["weight"] < 0.95
                _frames(page, 18)
                late = page.evaluate("window.vrmPoseState()")
                assert late["weight"] > 0.85
                assert abs(_head_y(page) - rest_y) > 0.3

                page.evaluate("() => window.vrmStopPose(false)")
                _frames(page, 30)
                stopped = page.evaluate("window.vrmPoseState()")
                assert stopped["active"] is False
                assert stopped["weight"] == pytest.approx(0.0)
                assert _head_y(page) == pytest.approx(rest_y, abs=1e-6)
                assert errors == []
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
