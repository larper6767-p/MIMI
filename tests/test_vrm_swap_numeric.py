"""Step 15b: numeric check that a hot-swapped VRM is never shown in T-pose.

The first frame after the swap is captured inside ``avatar.js`` immediately
after its synchronous render.  The test asserts the arms are already lowered by
the configured rest pose on that frame, and that they stay there for 30 more
animation frames.

Skipped when MIMI2.vrm, Playwright, or its Chromium browser is unavailable.
"""

from __future__ import annotations

import http.server
import shutil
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


def _serve_repo(swap_path: Path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT), **kwargs)

        def translate_path(self, path):
            if path.split("?", 1)[0] == "/__swap.vrm":
                return str(swap_path)
            return super().translate_path(path)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _assert_arms_down(pose: dict, label: str) -> None:
    left_drop = pose["leftUpperArm"]["y"] - pose["leftHand"]["y"]
    right_drop = pose["rightUpperArm"]["y"] - pose["rightHand"]["y"]
    left_same_sign = pose["leftHand"]["x"] * pose["leftUpperArm"]["x"] > 0.0
    assert left_drop > 0.25, f"{label}: left hand not lowered ({left_drop:.3f} m)"
    assert right_drop > 0.25, f"{label}: right hand not lowered ({right_drop:.3f} m)"
    assert left_same_sign, f"{label}: left hand/upper arm on opposite X sides"


def test_swap_first_frame_is_already_rest_posed(tmp_path):
    pose = build_rest_pose_args(load_vrm_map(_VRM_MAP))
    assert {"leftUpperArm", "rightUpperArm", "leftLowerArm", "rightLowerArm"} <= set(pose)

    swap_path = tmp_path / "swapped.vrm"
    shutil.copyfile(_MIMI2, swap_path)
    server = _serve_repo(swap_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            context = browser.new_context(viewport={"width": 640, "height": 900})
            page = context.new_page()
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

            def load(url: str) -> None:
                page.evaluate(
                    """
                    ([path, url, pose]) => {
                      window.handleCommand(JSON.stringify({
                        type: 'load_model',
                        path,
                        url,
                        rest_pose: pose,
                      }));
                    }
                    """,
                    [str(_MIMI2), url, pose],
                )

            load(f"{base}/characters/MIMI2.vrm")
            page.wait_for_function(
                "() => window.vrmLoadedGeneration === 1"
                " && window.vrmSwapSnapshot",
                timeout=30000,
            )
            load(f"{base}/__swap.vrm")
            try:
                page.wait_for_function(
                    "() => window.vrmLoadedGeneration === 2"
                    " && window.vrmSwapSnapshot",
                    timeout=30000,
                )
            except Exception as exc:  # noqa: BLE001 - report browser diagnostics
                raise AssertionError(
                    "Swap did not become visible. Console:\n"
                    + "\n".join(messages[-20:])
                ) from exc

            first = page.evaluate(
                "() => window.vrmSwapSnapshot.first_frame"
            )
            page.evaluate(
                """
                () => new Promise((resolve) => {
                  let n = 0;
                  const tick = () => {
                    n += 1;
                    if (n >= 30) resolve(n);
                    else requestAnimationFrame(tick);
                  };
                  requestAnimationFrame(tick);
                })
                """
            )
            later = page.evaluate("() => window.vrmArmPoseSnapshot()")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    _assert_arms_down(first, "first visible frame after swap")
    _assert_arms_down(later, "30 frames after swap")
    drift = max(
        abs(later[name][axis] - first[name][axis])
        for name in first
        for axis in ("x", "y", "z")
    )
    assert drift <= 1e-4, f"post-swap rest pose drifted: {drift:.3e} m"
