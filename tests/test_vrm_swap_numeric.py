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


def _load_command(page, base: str, path: Path, url: str, pose: dict) -> None:
    page.evaluate(
        """
        ([path, url, pose]) => window.handleCommand(JSON.stringify({
          type: 'load_model', path, url, rest_pose: pose,
        }))
        """,
        [str(path), url, pose],
    )


def _run_frames(page, count: int = 3) -> None:
    page.evaluate(
        "(n) => new Promise((resolve) => {"
        " let left = n;"
        " const step = () => { if (left <= 0) { resolve(true); return; }"
        " left -= 1; requestAnimationFrame(step); };"
        " requestAnimationFrame(step); })",
        count,
    )


def test_swap_mid_gesture_clears_all_state_and_captures_new_rest(tmp_path):
    import math

    pose = build_rest_pose_args(load_vrm_map(_VRM_MAP))
    swap_path = tmp_path / "sparse_swap.vrm"
    shutil.copyfile(
        ROOT / "tests" / "fixtures" / "synthetic_vrm0_sparse.vrm", swap_path,
    )
    server = _serve_repo(swap_path)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001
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
            _load_command(
                page, base, _MIMI2, f"{base}/characters/MIMI2.vrm", pose,
            )
            page.wait_for_function(
                "() => window.vrmLoadedGeneration === 1"
                " && window.vrmSwapSnapshot",
                timeout=30000,
            )
            _run_frames(page, 3)

            # Start a long gesture with an active pose layer, hand-pose target,
            # expression override and intent bone while still on MIMI2.
            _run_frames(page, 1)
            page.evaluate(
                """
                () => window.handleCommand(JSON.stringify({
                  type: 'set_intents',
                  hand_pose: {leftIndexProximal: {z: 0.4}},
                }))
                """
            )
            keys = []
            for t in (0.0, 1.4):
                keys.append({
                    "t": t,
                    "ease": "smooth",
                    "bones": {
                        "leftUpperArm": {"z": 40.0},
                        "rightUpperArm": {"z": 20.0},
                        "head": {"y": 20.0},
                        "leftIndexProximal": {"z": 30.0},
                    },
                    "expressions": {"happy": 0.9},
                    "gaze": {"yaw": 0.0, "pitch": 0.0},
                })
            page.evaluate(
                """
                (keys) => window.handleCommand(JSON.stringify({
                  type: 'play_pose_timeline', keys,
                  loops: 1, speed: 1.0,
                  fade_in_ms: 0.0, fade_out_ms: 0.0,
                  max_speed: 540.0, name: 'mid_swap_probe',
                }))
                """,
                keys,
            )
            page.wait_for_function(
                "() => { const s = window.vrmPoseState();"
                " return s.active && s.weight > 0.9 && s.elapsed > 0.25; }",
                timeout=10000,
            )
            _run_frames(page, 2)
            before = page.evaluate(
                """
                () => ({
                  pose: window.vrmPoseState(),
                  model: window.vrmModelState(),
                  caps: window.vrmFaceCaps(),
                  conflict: window.vrmExpressionConflicts().happy || {},
                  left_arm_z: window.vrm.humanoid
                    .getNormalizedBoneNode('leftUpperArm').rotation.z,
                  head_y: window.vrm.humanoid
                    .getNormalizedBoneNode('head').rotation.y,
                  happy: window.vrm.expressionManager
                    ? window.vrm.expressionManager.getValue('happy') : null,
                })
                """
            )
            assert before["pose"]["active"] is True
            assert before["pose"]["name"] == "mid_swap_probe"
            assert "leftIndexProximal" in before["model"]["hand_pose_bones"]
            assert abs(before["left_arm_z"] - math.radians(-25.0)) < 0.10
            assert abs(before["head_y"] - math.radians(20.0)) < 0.10
            if before["happy"] is not None:
                # This probe uses a single combined morph. The renderer limits
                # its visible weight using the loaded model's eye and mouth binds.
                expected = 0.9 * before["pose"]["weight"]
                for channel, cap in (("eye", "eyeCloseMax"), ("mouth", "mouthOpenMax")):
                    ratio = before["conflict"].get(channel, 0)
                    if ratio > 0:
                        expected = min(expected, before["caps"][cap] / ratio)
                assert before["happy"] == pytest.approx(expected, abs=1e-3)

            # Swap to the sparse VRM0 fixture in the middle of the gesture.
            _load_command(
                page, base, swap_path, f"{base}/__swap.vrm", pose,
            )
            page.wait_for_function(
                "() => window.vrmLoadedGeneration === 2"
                " && window.vrmSwapSnapshot",
                timeout=30000,
            )
            first = page.evaluate("() => window.vrmSwapSnapshot.first_frame")
            after = page.evaluate(
                """
                () => ({
                  model: window.vrmModelState(),
                  rest: window.vrmRestPoseState(),
                  notices: window.vrmPoseNotices(),
                  left_arm_z: window.vrm.humanoid
                    .getNormalizedBoneNode('leftUpperArm').rotation.z,
                  happy: window.vrm.expressionManager
                    ? window.vrm.expressionManager.getValue('happy') : null,
                  caps: window.vrmCapabilities(),
                  state: window.vrmPoseState(),
                })
                """
            )
            model = after["model"]
            rest = after["rest"]
            assert str(after["caps"]["vrmVersion"]) == "0"
            assert len(after["caps"]["humanoidBones"]) == 17
            # Every active/old-model state is gone on the first new frame.
            assert model["pose_active"] is False
            assert model["pose_name"] == ""
            assert model["pose_weight"] == 0
            assert model["pose_managed_bones"] == []
            assert model["hand_pose_bones"] == []
            assert model["hand_managed_bones"] == []
            assert model["active_clip"] == ""
            assert model["intent_bones"] == []
            assert model["expression_overrides"] == {
                "normalized": 0, "expressions": [],
            }
            assert model["auto_blink"] is True
            assert model["rest_baseline_bones"] == 17
            assert model["rest_configured_bones"] == 4
            assert model["rest_effective_bones"] == 17
            assert rest["model_bones"] == 17
            assert len(rest["captured"]) == 17
            assert "upperChest" not in rest["captured"]
            assert "upperChest" not in rest["effective"]
            assert rest["model_url"].endswith("/__swap.vrm")
            assert rest["captured"]["leftUpperArm"]["z"] == pytest.approx(0.0)
            assert rest["effective"]["leftUpperArm"]["z"] == pytest.approx(
                math.radians(-65.0)
            )
            assert rest["effective"]["rightUpperArm"]["z"] == pytest.approx(
                math.radians(65.0)
            )
            assert after["left_arm_z"] == pytest.approx(
                math.radians(-65.0), abs=1e-4
            )
            assert after["state"]["active"] is False
            # Old gesture expression and notices did not survive the swap;
            # the sparse model has no new missing-rest-bone notice to emit.
            if after["happy"] is not None:
                assert after["happy"] == pytest.approx(0.0, abs=1e-3)
            assert after["notices"] == []
            _assert_arms_down(first, "first visible frame after mid-gesture swap")

            _run_frames(page, 30)
            later = page.evaluate("() => window.vrmArmPoseSnapshot()")
            later_state = page.evaluate(
                """
                () => ({
                  model: window.vrmModelState(),
                  left_arm_z: window.vrm.humanoid
                    .getNormalizedBoneNode('leftUpperArm').rotation.z,
                  happy: window.vrm.expressionManager
                    ? window.vrm.expressionManager.getValue('happy') : null,
                })
                """
            )
            _assert_arms_down(later, "30 frames after mid-gesture swap")
            drift = max(
                abs(later[name][axis] - first[name][axis])
                for name in first
                for axis in ("x", "y", "z")
            )
            assert drift <= 1e-4, (
                f"stale gesture leaked into new model rest: {drift:.3e} m; "
                + "\n".join(messages[-20:])
            )
            assert later_state["model"]["pose_active"] is False
            assert later_state["model"]["hand_pose_bones"] == []
            assert later_state["left_arm_z"] == pytest.approx(
                math.radians(-65.0), abs=1e-4
            )
            if later_state["happy"] is not None:
                assert later_state["happy"] == pytest.approx(0.0, abs=1e-3)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
