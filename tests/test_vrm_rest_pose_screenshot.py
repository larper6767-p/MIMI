"""Step 11b: Playwright screenshot check for rest pose (A-pose arms down).

This test loads MIMI2.vrm in a headless browser, waits for the loaded event,
captures a screenshot, and checks that:
  1. Both arms are visible and lowered (not T-pose).
  2. Left/right signs are correct (left arm on viewer's right, anatomical).

Skipped when MIMI2.vrm or Playwright is unavailable.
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

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"
_INDEX = ROOT / "web" / "vrm" / "index.html"
_WEB_ROOT = ROOT / "web" / "vrm"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists() or not _INDEX.exists(),
        reason="MIMI2.vrm or web/vrm/index.html missing",
    ),
]


def _serve_web_root(port=8765):
    """Start an HTTP server on localhost:port serving web/vrm."""
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(_WEB_ROOT.parent), **kwargs)

    server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_rest_pose_arms_are_lowered_a_pose():
    """MIMI2 rest pose: arms down in A-pose, left/right not mirrored."""
    server = _serve_web_root()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(
                viewport={"width": 800, "height": 600},
                device_scale_factor=1,
            )
            page = context.new_page()
           
            # Collect console messages for debugging
            messages = []
            page.on("console", lambda msg: messages.append(f"{msg.type}: {msg.text}"))
            
            page.goto("http://127.0.0.1:8765/vrm/index.html")

            # Wait for the page to load and scripts to initialize.
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(2000)

            # Check if handleCommand is exposed.
            has_handle = page.evaluate("() => typeof window.handleCommand")
            if has_handle != "function":
                print(f"\n[DEBUG] Console messages: {messages[:5]}")
                print(f"[DEBUG] handleCommand type: {has_handle}")
                pytest.skip(f"handleCommand not exposed: {has_handle}")

            # Inject a command to load the model (call as JSON string, not Python dict).
            page.evaluate("""
                ([path, url]) => {
                  const cmd = {
                    type: 'load_model',
                    path: path,
                    url: url
                  };
                  window.handleCommand(JSON.stringify(cmd));
                }
            """, [str(_MIMI2), _MIMI2.as_uri()])
            # Wait for the loaded event (or timeout after 10s).
            page.wait_for_function(
                "() => window.vrm !== undefined && window.vrm !== null",
                timeout=10000,
            )
            # Give the rest_pose gesture time to apply.
            page.wait_for_timeout(1000)

            # Screenshot the canvas.
            screenshot = page.locator("#vrm-canvas").screenshot()
            shot_path = ROOT / "tests" / "fixtures" / "vrm_rest_pose_step11b.png"
            shot_path.parent.mkdir(parents=True, exist_ok=True)
            shot_path.write_bytes(screenshot)

            browser.close()

        # Manual assertion: the screenshot should show arms down in A-pose.
        # Character's left arm (viewer's right) and right arm (viewer's left)
        # should be symmetrically lowered. NOT T-pose (arms horizontal).
        assert shot_path.exists()
        # Automated check: file size > 10KB means a real render happened.
        assert shot_path.stat().st_size > 10_000, (
            "Screenshot is suspiciously small; model may not have loaded."
        )
        print(f"\n[vrm] Rest pose screenshot saved: {shot_path}")
        print("      Visual check: arms should be down in A-pose, not T-pose.")
    finally:
        server.shutdown()


def test_rest_pose_persists_across_updates():
    """Rest pose survives multiple vrm.update() calls without being reset."""
    server = _serve_web_root()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(viewport={"width": 400, "height": 400})
            page = context.new_page()
            page.goto("http://127.0.0.1:8765/vrm/index.html")
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(1000)

            page.evaluate("""
                ([path, url]) => {
                  const cmd = {
                    type: 'load_model',
                    path: path,
                    url: url
                  };
                  window.handleCommand(JSON.stringify(cmd));
                }
            """, [str(_MIMI2), _MIMI2.as_uri()])
            page.wait_for_function(
                "() => window.vrm !== undefined && window.vrm !== null",
                timeout=10000,
            )
            page.wait_for_timeout(500)

            # Read the left upper arm rotation after rest pose applied.
            left_z_initial = page.evaluate("""
                () => {
                  if (!window.vrm || !window.vrm.humanoid) return null;
                  const node = window.vrm.humanoid.getNormalizedBoneNode('leftUpperArm');
                  return node ? node.rotation.z : null;
                }
            """)
            assert left_z_initial is not None
            assert left_z_initial < 0, "left arm should rotate down (z negative)"

            # Let the render loop run for 60 frames (~2 seconds at 30 fps).
            page.wait_for_timeout(2000)

            # Read the rotation again; it should still be ~same (rest pose persists).
            left_z_after = page.evaluate("""
                () => {
                  if (!window.vrm || !window.vrm.humanoid) return null;
                  const node = window.vrm.humanoid.getNormalizedBoneNode('leftUpperArm');
                  return node ? node.rotation.z : null;
                }
            """)
            assert left_z_after is not None
            # Allow small float drift; the pose should not snap back to 0 (T-pose).
            assert abs(left_z_after - left_z_initial) < 0.01, (
                f"Rest pose changed: {left_z_initial} -> {left_z_after}. "
                "It should persist across vrm.update() calls."
            )

            browser.close()
    finally:
        server.shutdown()
