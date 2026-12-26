"""Step 19: real-browser model-agnostic pose checks on synthetic VRMs.

Uses two committed self-authored fixtures only (no third-party data):

* ``synthetic_vrm0_sparse.vrm`` - VRM 0.0, 17 bones, no upperChest, shoulders,
  eyes, fingers or toes.
* ``synthetic_vrm1_reduced.vrm`` - VRM 1.0, 50 bones (upperChest and all
  fingers present; eyes, jaw and toes absent).

Checks per-model rest capture, additive configured rest offsets, visibly
reported missing-bone skips that never abort the rest of a pose/hand/intent,
and clearing notices/state across a model swap.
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

_SPARSE = ROOT / "tests" / "fixtures" / "synthetic_vrm0_sparse.vrm"
_REDUCED = ROOT / "tests" / "fixtures" / "synthetic_vrm1_reduced.vrm"
_INDEX = ROOT / "web" / "vrm" / "index.html"
_VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _SPARSE.exists()
        or not _REDUCED.exists()
        or not _INDEX.exists()
        or not _VRM_MAP.exists(),
        reason="synthetic VRM fixtures, web page, or vrm.json missing",
    ),
]


def _serve_repo():
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT), **kwargs)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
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


def _load(page, base, model_path: Path, model_rel: str, rest_pose, gen: int):
    page.evaluate(
        """
        ([path, url, pose]) => window.handleCommand(JSON.stringify({
          type: 'load_model', path, url, rest_pose: pose,
        }))
        """,
        [str(model_path), f"{base}/{model_rel}", rest_pose],
    )
    page.wait_for_function(
        "(g) => window.vrmLoadedGeneration === g && window.vrmSwapSnapshot",
        arg=gen,
        timeout=60000,
    )
    _frames(page, 4)


def _send(page, payload):
    page.evaluate(
        "(payload) => window.handleCommand(JSON.stringify(payload))", payload,
    )


def _arm_positions(page):
    return page.evaluate(
        """
        () => {
          const vrm = window.vrm;
          const get = (n) => vrm.humanoid.getNormalizedBoneNode(n);
          const pos = (o) => { const e = o.matrixWorld.elements;
            return [e[12], e[13], e[14]]; };
          vrm.scene.updateMatrixWorld(true);
          const out = {};
          for (const side of ['left', 'right']) {
            for (const joint of ['UpperArm', 'LowerArm', 'Hand']) {
              const node = get(side + joint);
              if (node) out[side + joint] = pos(node);
            }
          }
          return out;
        }
        """
    )


def test_sparse_model_missing_bones_are_skipped_visibly_and_swap_resets() -> None:
    server = _serve_repo()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    console_messages: list[str] = []
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_context(
                viewport={"width": 560, "height": 760}
            ).new_page()
            page.on(
                "console",
                lambda msg: console_messages.append(f"{msg.type}: {msg.text}"),
            )
            page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'",
                timeout=10000,
            )

            rest = build_rest_pose_args(load_vrm_map(_VRM_MAP))
            # Configure a bone this sparse VRM lacks: it must be skipped with
            # a visible notice while the four real rest offsets still apply.
            sparse_rest = {**rest, "upperChest": {"x": 0.1}}
            _load(
                page, base, _SPARSE,
                "tests/fixtures/synthetic_vrm0_sparse.vrm", sparse_rest, 1,
            )
            caps = page.evaluate("() => window.vrmCapabilities()")
            assert str(caps["vrmVersion"]) == "0"
            assert len(caps["humanoidBones"]) == 17
            assert "upperChest" not in caps["humanoidBones"]
            assert caps["title"] == "Synthetic Sparse VRM0"
            assert caps["expressions"] == ["happy"]

            state = page.evaluate("() => window.vrmModelState()")
            assert state["rest_baseline_bones"] == 17
            assert state["rest_configured_bones"] == len(sparse_rest) == 5
            # Effective rest = all 17 model baseline bones + 4 configured
            # offsets; the configured upperChest is absent from this rig.
            assert state["rest_effective_bones"] == 17
            rest_state = page.evaluate("() => window.vrmRestPoseState()")
            assert rest_state["model_bones"] == 17
            assert set(rest_state["captured"]) == set(caps["humanoidBones"])
            assert set(rest_state["effective"]) == set(caps["humanoidBones"])
            assert "upperChest" in rest_state["configured"]
            assert "upperChest" not in rest_state["effective"]
            assert rest_state["effective"]["leftUpperArm"]["z"] == pytest.approx(
                math.radians(-65.0)
            )
            assert rest_state["effective"]["rightUpperArm"]["z"] == pytest.approx(
                math.radians(65.0)
            )
            # Baseline capture is the model's own normalized rest, not the
            # configured offset.
            assert rest_state["captured"]["leftUpperArm"]["z"] == pytest.approx(0.0)

            rest_notices = page.evaluate("() => window.vrmPoseNotices()")
            assert any(
                n["context"] == "rest pose"
                and n["missing_bones"] == ["upperChest"]
                for n in rest_notices
            ), rest_notices
            assert any(
                m.startswith("warning:") and "upperChest" in m
                for m in console_messages
            ), console_messages

            # Arms are genuinely lowered on this sparse rig, not T-posed.
            arms = _arm_positions(page)
            assert arms["leftUpperArm"][1] - arms["leftHand"][1] > 0.25
            assert arms["rightUpperArm"][1] - arms["rightHand"][1] > 0.25

            # A timeline referencing a missing torso/finger bone must still
            # apply its present head/arm bones.
            _send(
                page,
                {
                    "type": "play_pose_timeline",
                    "keys": [
                        {
                            "t": 0.0,
                            "ease": "smooth",
                            "bones": {
                                "head": {"y": 20.0},
                                "upperChest": {"x": 25.0},
                                "leftIndexProximal": {"z": 30.0},
                            },
                            "expressions": {},
                            "gaze": {"yaw": 0.0, "pitch": 0.0},
                        },
                        {
                            "t": 1.2,
                            "ease": "smooth",
                            "bones": {
                                "head": {"y": 20.0},
                                "upperChest": {"x": 25.0},
                                "leftIndexProximal": {"z": 30.0},
                            },
                            "expressions": {},
                            "gaze": {"yaw": 0.0, "pitch": 0.0},
                        },
                    ],
                    "loops": 1,
                    "speed": 1.0,
                    "fade_in_ms": 0.0,
                    "fade_out_ms": 0.0,
                    "max_speed": 540.0,
                    "name": "sparse_probe",
                },
            )
            page.wait_for_function(
                "() => window.vrmPoseState().active", timeout=5000
            )
            page.wait_for_timeout(150)
            _frames(page, 2)
            pose_state = page.evaluate("() => window.vrmPoseState()")
            assert pose_state["active"] is True
            assert pose_state["name"] == "sparse_probe"
            head_y = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode('head')"
                ".rotation.y"
            )
            assert head_y == pytest.approx(math.radians(20.0), abs=0.15)
            timeline_notices = [
                n for n in page.evaluate("() => window.vrmPoseNotices()")
                if n["context"] == "pose timeline"
            ]
            assert timeline_notices, "missing-bone skip emitted no notice"
            assert any("upperChest" in n["missing_bones"] for n in timeline_notices)
            assert any(
                "leftIndexProximal" in n["missing_bones"]
                for n in timeline_notices
            )
            _send(page, {"type": "stop_pose", "immediate": True})
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _frames(page, 3)

            # Hand pose for absent fingers: nonzero notice, pose layer still
            # functional, and only missing bones filtered from the target.
            _send(
                page,
                {
                    "type": "set_intents",
                    "hand_pose": {"leftIndexProximal": {"z": 0.4}},
                },
            )
            _frames(page, 2)
            hand_state = page.evaluate("() => window.vrmModelState()")
            assert hand_state["hand_pose_bones"] == []
            assert hand_state["hand_managed_bones"] == []
            assert any(
                n["context"] == "hand pose"
                and "leftIndexProximal" in n["missing_bones"]
                for n in page.evaluate("() => window.vrmPoseNotices()")
            )
            assert any(
                m.startswith("warning:") and "leftIndexProximal" in m
                for m in console_messages
            ), console_messages

            # Also exercise the intent layer with a missing bone; the present
            # head offset still applies.
            _send(
                page,
                {
                    "type": "set_intents",
                    "hand_pose": {},
                    "pose": {
                        "bones": {
                            "head": {"y": 0.2},
                            "upperChest": {"x": 0.3},
                        },
                        "expressions": {},
                        "look_at": {"yaw": 0.0, "pitch": 0.0},
                        "auto_blink": True,
                    },
                },
            )
            _frames(page, 2)
            intent_state = page.evaluate("() => window.vrmModelState()")
            assert intent_state["intent_bones"] == ["head"]
            assert any(
                n["context"] == "intent pose"
                and "upperChest" in n["missing_bones"]
                for n in page.evaluate("() => window.vrmPoseNotices()")
            )
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _frames(page, 2)

            # Swap to the structurally different VRM1 reduced model.  Old
            # notices/state must clear, and its own 50-bone baseline captured
            # with upperChest present and the four configured offsets applied.
            _load(
                page, base, _REDUCED,
                "tests/fixtures/synthetic_vrm1_reduced.vrm", rest, 2,
            )
            reduced_caps = page.evaluate("() => window.vrmCapabilities()")
            assert str(reduced_caps["vrmVersion"]) == "1"
            assert len(reduced_caps["humanoidBones"]) == 50
            assert "upperChest" in reduced_caps["humanoidBones"]
            assert "leftIndexDistal" in reduced_caps["humanoidBones"]
            assert "leftEye" not in reduced_caps["humanoidBones"]
            assert "jaw" not in reduced_caps["humanoidBones"]
            assert "leftToes" not in reduced_caps["humanoidBones"]
            reduced_state = page.evaluate("() => window.vrmModelState()")
            assert reduced_state["rest_baseline_bones"] == 50
            assert reduced_state["rest_configured_bones"] == 4
            assert reduced_state["rest_effective_bones"] == 50
            assert reduced_state["pose_active"] is False
            assert reduced_state["pose_weight"] == 0
            assert reduced_state["intent_bones"] == []
            assert reduced_state["hand_pose_bones"] == []
            reduced_rest = page.evaluate("() => window.vrmRestPoseState()")
            assert reduced_rest["model_bones"] == 50
            assert "upperChest" in reduced_rest["captured"]
            assert "upperChest" in reduced_rest["effective"]
            assert reduced_rest["effective"]["upperChest"]["x"] == pytest.approx(
                0.0
            )
            # Swap cleared the old sparse-rest notice; reduced model has all
            # configured rest bones and applies no missing-bone poses yet.
            assert page.evaluate("() => window.vrmPoseNotices()") == []
            snapshot = page.evaluate("() => window.vrmSwapSnapshot")
            assert snapshot, "swap snapshot missing"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
