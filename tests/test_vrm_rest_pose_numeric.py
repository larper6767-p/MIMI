"""Step 11c: numeric Playwright check for the VRM rest pose.

The old screenshot test only checked that a PNG was larger than 10 KB, so a
T-pose would pass.  This test sends the exact ``rest_pose`` command that
``VrmRenderer`` sends, waits for real animation frames, and reads the world
positions of the normalized humanoid bones.

Skipped when MIMI2.vrm, Playwright, or its Chromium browser is unavailable.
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

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists() or not _INDEX.exists() or not _VRM_MAP.exists(),
        reason="MIMI2.vrm, web/vrm/index.html, or vrm.json missing",
    ),
]


def _serve_repo():
    """Serve the repo root so the page and the .vrm load over HTTP."""
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT), **kwargs)

        def log_message(self, *args):  # keep pytest output clean
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _world_positions(page, names):
    """Read normalized-bone world positions through getWorldPosition()."""
    return page.evaluate(
        """
        (names) => {
          const vrm = window.vrm;
          if (!vrm || !vrm.humanoid) {
            throw new Error('VRM is not loaded');
          }
          vrm.scene.updateMatrixWorld(true);
          const out = {};
          for (const name of names) {
            const node = vrm.humanoid.getNormalizedBoneNode(name);
            if (!node) {
              throw new Error('missing normalized bone: ' + name);
            }
            const position = node.position.clone();
            node.getWorldPosition(position);
            out[name] = {x: position.x, y: position.y, z: position.z};
          }
          return out;
        }
        """,
        names,
    )


def _fmt(point):
    return f"({point['x']:+.6f}, {point['y']:+.6f}, {point['z']:+.6f})"


def test_rest_pose_moves_hands_down_and_persists():
    """Arms are down in A-pose and do not snap back after vrm.update()."""
    pose = build_rest_pose_args(load_vrm_map(_VRM_MAP))
    assert {"leftUpperArm", "rightUpperArm", "leftLowerArm", "rightLowerArm"} <= set(pose)

    server = _serve_repo()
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
            messages = []
            page.on(
                "console",
                lambda msg: messages.append(f"{msg.type}: {msg.text}"),
            )
            page.goto(
                f"{base}/web/vrm/index.html",
                wait_until="domcontentloaded",
            )
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'",
                timeout=10000,
            )

            page.evaluate(
                """
                ([path, url]) => {
                  window.handleCommand(JSON.stringify({
                    type: 'load_model',
                    path: path,
                    url: url,
                  }));
                }
                """,
                [str(_MIMI2), f"{base}/characters/MIMI2.vrm"],
            )
            try:
                page.wait_for_function(
                    "() => window.vrm && window.vrm.humanoid"
                    " && window.vrm.scene && window.vrm.scene.parent",
                    timeout=30000,
                )
            except Exception as exc:  # noqa: BLE001 - report browser diagnostics
                raise AssertionError(
                    "VRM did not load in Chromium. Console:\n"
                    + "\n".join(messages[-20:])
                ) from exc

            # This is the exact payload VrmRenderer sends after 'loaded'.
            page.evaluate(
                """
                (pose) => {
                  window.handleCommand(JSON.stringify({
                    type: 'play_gesture',
                    name: 'rest_pose',
                    args: {bones: pose},
                  }));
                }
                """,
                pose,
            )

            # Let the render loop apply the pose and call vrm.update() several
            # times.  rAF also proves the page is actually animating.
            frames = page.evaluate(
                """
                () => new Promise((resolve) => {
                  let n = 0;
                  const tick = () => {
                    n += 1;
                    if (n >= 8) resolve(n);
                    else requestAnimationFrame(tick);
                  };
                  requestAnimationFrame(tick);
                })
                """
            )

            names = [
                "leftUpperArm",
                "leftHand",
                "rightUpperArm",
                "rightHand",
            ]
            before = _world_positions(page, names)

            page.evaluate(
                """
                () => {
                  for (let i = 0; i < 30; i += 1) {
                    window.vrm.update(1 / 60);
                  }
                }
                """
            )
            after = _world_positions(page, names)

            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    left_drop = before["leftUpperArm"]["y"] - before["leftHand"]["y"]
    right_drop = before["rightUpperArm"]["y"] - before["rightHand"]["y"]
    left_same_sign = (
        before["leftHand"]["x"] * before["leftUpperArm"]["x"] > 0.0
    )
    drift = max(
        abs(after[name][axis] - before[name][axis])
        for name in names
        for axis in ("x", "y", "z")
    )

    print(f"\n[vrm numeric] frames after rest pose: {frames}")
    print(f"[vrm numeric] rest_pose bones: {', '.join(sorted(pose))}")
    for name in names:
        print(f"[vrm numeric] {name} world = {_fmt(before[name])}")
    print(f"[vrm numeric] left arm vertical drop = {left_drop:.6f} m")
    print(f"[vrm numeric] right arm vertical drop = {right_drop:.6f} m")
    print(
        "[vrm numeric] left x signs: "
        f"upperArm={before['leftUpperArm']['x']:+.6f} "
        f"hand={before['leftHand']['x']:+.6f} "
        f"same={left_same_sign}"
    )
    print(f"[vrm numeric] max drift after 30 updates = {drift:.3e} m")

    positions = (
        f"leftUpperArm={_fmt(before['leftUpperArm'])} "
        f"leftHand={_fmt(before['leftHand'])} "
        f"rightUpperArm={_fmt(before['rightUpperArm'])} "
        f"rightHand={_fmt(before['rightHand'])}"
    )
    assert left_drop > 0.25, (
        f"left hand is not lowered: drop={left_drop:.6f} m; {positions}"
    )
    assert right_drop > 0.25, (
        f"right hand is not lowered: drop={right_drop:.6f} m; {positions}"
    )
    assert left_same_sign, (
        "left hand and left upper arm are on opposite X sides; "
        f"{positions}"
    )
    assert drift <= 1e-4, (
        f"rest pose moved after 30 updates: max drift={drift:.3e} m; "
        f"{positions}"
    )
