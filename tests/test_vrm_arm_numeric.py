"""Step 16e numeric checks in real Chromium with MIMI2.

Covers the measured finger-curl sign, clip-over-hand-pose precedence, the
documented arm-gesture extremes, hand/head/torso clearance, and the arm joint
clamp.  Skipped when MIMI2, Playwright, or Chromium is unavailable.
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

FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")

# What each clip is documented to do (measured on MIMI2 at the clip hold).
# Keys: min head/torso clearance per side, min fingertip clearance, minimum
# hand height, maximum wrist distance for two-hand shapes.  Each value is
# (comparison, threshold).
EXPECTED = {
    "wave_big": {"rightY": (">=", 1.95), "rightHead": (">=", 0.2)},
    "point_forward": {"rightY": (">=", 1.45), "finger": (">=", 40.0)},
    "shrug": {"leftY": (">=", 1.6), "rightY": (">=", 1.6),
              "leftHead": (">=", 0.3)},
    "hands_open_explain": {"leftHead": (">=", 0.4), "rightHead": (">=", 0.4)},
    "think_chin": {"rightY": (">=", 1.25), "rightHead": ("<=", 0.30),
                   "rightTorso": (">=", 0.05)},
    "cheer": {"leftY": (">=", 1.9), "rightY": (">=", 1.9),
              "tips": (">=", 0.02)},
    "hug_self": {"leftHead": (">=", 0.2), "rightHead": (">=", 0.2)},
    "counting_fingers": {"rightY": (">=", 1.5), "finger": (">=", 40.0)},
    "heart_hands": {"hands": ("<=", 0.30), "leftHead": (">=", 0.08)},
    "talking_1": {"rightHead": (">=", 0.2), "finger": (">=", 10.0)},
    "talking_2": {"leftHead": (">=", 0.4), "finger": (">=", 10.0)},
    "talking_3": {"rightHead": (">=", 0.4), "finger": (">=", 40.0)},
}

MIN_HEAD_CLEARANCE = 0.05
MIN_TORSO_CLEARANCE = 0.04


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


def _load(page, base):
    pose = build_rest_pose_args(load_vrm_map(_VRM_MAP))
    page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
    page.wait_for_function(
        "() => typeof window.handleCommand === 'function'", timeout=10000
    )
    page.evaluate(
        """
        ([path, url, pose]) => window.handleCommand(JSON.stringify({
          type: 'load_model', path, url, rest_pose: pose,
        }))
        """,
        [str(_MIMI2), f"{base}/characters/MIMI2.vrm", pose],
    )
    page.wait_for_function(
        "() => window.vrmLoadedGeneration === 1 && window.vrmSwapSnapshot",
        timeout=40000,
    )
    _frames(page, 4)


def _send(page, payload):
    page.evaluate(
        "(payload) => window.handleCommand(JSON.stringify(payload))", payload
    )


_ALL_FINGER_BONES = [
    f"{side}{finger}{joint}"
    for side in ("left", "right")
    for finger, joints in (
        ("Thumb", ("ThumbMetacarpal", "ThumbProximal", "ThumbDistal")),
        ("Index", ("Proximal", "Intermediate", "Distal")),
        ("Middle", ("Proximal", "Intermediate", "Distal")),
        ("Ring", ("Proximal", "Intermediate", "Distal")),
        ("Little", ("Proximal", "Intermediate", "Distal")),
    )
    for joint in joints
]


def _reset_fingers(page):
    """Clear a previous clip's finger pose before the next one is measured."""
    _send(
        page,
        {
            "type": "set_intents",
            "hand_pose": {bone: {"z": 0.0} for bone in _ALL_FINGER_BONES},
        },
    )
    _frames(page, 3)


FINGER_METRIC = r"""
() => {
  const vrm = window.vrm; const get = (n) => vrm.humanoid.getNormalizedBoneNode(n);
  const pos = (o) => { const e = o.matrixWorld.elements; return [e[12], e[13], e[14]]; };
  const sub = (a, b) => [a[0]-b[0], a[1]-b[1], a[2]-b[2]];
  const dot = (a, b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
  const cross = (a, b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]];
  const norm = (a) => { const l = Math.hypot(...a) || 1; return a.map((v) => v / l); };
  vrm.scene.updateMatrixWorld(true);
  const out = {};
  for (const side of ['left', 'right']) {
    const palm = pos(get(side + 'Hand'));
    const a = get(side + 'IndexProximal'), b = get(side + 'LittleProximal');
    let normal = [0, 0, 1];
    if (a && b) normal = norm(cross(sub(pos(a), palm), sub(pos(b), palm)));
    out[side] = {};
    for (const f of ['Thumb','Index','Middle','Ring','Little']) {
      let tip = null;
      for (const j of ['Distal','Intermediate','Proximal']) {
        const n = get(side + f + j); if (n) { tip = pos(n); break; }
      }
      if (tip) out[side][f] = +dot(sub(tip, palm), normal).toFixed(4);
    }
  }
  return out;
}
"""

CLIP_METRICS = r"""
() => {
  const vrm = window.vrm; const get = (n) => vrm.humanoid.getNormalizedBoneNode(n);
  const pos = (o) => { const e = o.matrixWorld.elements; return [e[12], e[13], e[14]]; };
  const dist = (a, b) => Math.hypot(a[0]-b[0], a[1]-b[1], a[2]-b[2]);
  vrm.scene.updateMatrixWorld(true);
  const head = ['head','neck'].map(get).filter(Boolean).map(pos);
  const torso = ['chest','upperChest','hips'].map(get).filter(Boolean).map(pos);
  const out = {};
  for (const side of ['left','right']) {
    const bones = ['Hand','IndexDistal','MiddleDistal','RingDistal','LittleDistal','ThumbDistal']
      .map((b) => get(side + b)).filter(Boolean).map(pos);
    const minTo = (targets) => {
      let m = 1e9;
      for (const a of bones) for (const b of targets) m = Math.min(m, dist(a, b));
      return m;
    };
    out[side] = {head: minTo(head), torso: minTo(torso), y: Math.max(...bones.map((p) => p[1]))};
  }
  const lTips = ['IndexDistal','MiddleDistal','RingDistal','LittleDistal','ThumbDistal']
    .map((b) => get('left' + b)).filter(Boolean).map(pos);
  const rTips = ['IndexDistal','MiddleDistal','RingDistal','LittleDistal','ThumbDistal']
    .map((b) => get('right' + b)).filter(Boolean).map(pos);
  let tipD = 1e9;
  for (const a of lTips) for (const b of rTips) tipD = Math.min(tipD, dist(a, b));
  out.tips = tipD;
  const lh = get('leftHand'), rh = get('rightHand');
  out.hands = lh && rh ? dist(pos(lh), pos(rh)) : 1e9;
  let finger = 0;
  for (const side of ['left','right']) for (const f of ['Index','Middle','Ring','Little','Thumb'])
    for (const j of ['Proximal','Intermediate','Distal','Metacarpal']) {
      const n = get(side + f + j);
      if (n) finger = Math.max(finger, Math.abs(n.rotation.z) * 180 / Math.PI);
    }
  out.finger = finger;
  return out;
}
"""


def test_finger_sign_clip_precedence_and_arm_clamp():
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
            _load(page, base)

            # ── finger sign: curling the main joint moves the tip palm-ward ─
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _frames(page, 3)
            open_metric = page.evaluate(FINGER_METRIC)
            _send(
                page,
                {
                    "type": "set_intents",
                    "hand_pose": {
                        f"{side}{finger}Proximal": {"z": 0.6}
                        for side in ("left", "right")
                        for finger in FINGERS
                    },
                },
            )
            page.wait_for_timeout(300)
            _frames(page, 3)
            fist_metric = page.evaluate(FINGER_METRIC)
            for side in ("left", "right"):
                for finger in FINGERS:
                    assert (
                        fist_metric[side][finger]
                        > open_metric[side][finger] + 0.002
                    ), (side, finger, open_metric[side][finger],
                        fist_metric[side][finger])

            # ── clip wins on bones it animates; hand pose fills the rest ───
            # wave_big's hands are fully open, so it has no finger tracks and
            # the hand-pose layer must show through a playing clip.
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _send(
                page,
                {
                    "type": "play_clip",
                    "name": "wave_big",
                    "url": f"{base}/assets/animations/wave_big.vrma",
                    "loops": 1,
                },
            )
            page.wait_for_function(
                "() => window.vrmClipState().active", timeout=10000
            )
            page.wait_for_timeout(400)
            page.evaluate("() => window.vrmPauseClip(true)")
            _frames(page, 3)
            before = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightIndexProximal').rotation.z"
            )
            _send(
                page,
                {
                    "type": "set_intents",
                    "hand_pose": {"rightIndexProximal": {"z": 0.5}},
                },
            )
            page.wait_for_timeout(300)
            _frames(page, 3)
            after = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightIndexProximal').rotation.z"
            )
            assert after > before + 0.1

            # point_forward animates the middle finger, so the clip value wins
            # over the hand pose there (no bone fighting).
            page.evaluate("() => window.vrmPauseClip(false)")
            _send(page, {"type": "stop_clip"})
            page.wait_for_timeout(400)
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _send(
                page,
                {
                    "type": "play_clip",
                    "name": "point_forward",
                    "url": f"{base}/assets/animations/point_forward.vrma",
                    "loops": 1,
                },
            )
            page.wait_for_function(
                "() => window.vrmClipState().active", timeout=10000
            )
            page.wait_for_timeout(500)
            page.evaluate("() => window.vrmPauseClip(true)")
            _frames(page, 3)
            before = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightMiddleProximal').rotation.z"
            )
            _send(
                page,
                {
                    "type": "set_intents",
                    "hand_pose": {"rightMiddleProximal": {"z": 0.5}},
                },
            )
            page.wait_for_timeout(300)
            _frames(page, 3)
            after = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightMiddleProximal').rotation.z"
            )
            assert after == pytest.approx(before, abs=1e-6)

            # ── arm joint clamp ───────────────────────────────────────────
            _send(page, {"type": "stop_clip"})
            page.wait_for_timeout(400)
            page.evaluate(
                """
                () => window.handleCommand(JSON.stringify({
                  type: 'play_gesture', name: 'rest_pose',
                  args: {bones: {leftUpperArm: {z: 3.0}, rightLowerArm: {z: -3.0}}},
                }))
                """
            )
            _frames(page, 5)
            angles = page.evaluate("() => window.vrmArmAngles()")
            assert abs(angles["leftUpperArm"][2]) <= 170.0 + 1e-6
            assert abs(angles["rightLowerArm"][2]) <= 160.0 + 1e-6

            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_arm_clips_reach_extremes_without_penetration():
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
            _load(page, base)
            for name, expected in EXPECTED.items():
                _reset_fingers(page)
                _send(
                    page,
                    {
                        "type": "play_clip",
                        "name": name,
                        "url": f"{base}/assets/animations/{name}.vrma",
                        "loops": 1,
                    },
                )
                page.wait_for_function(
                    "() => window.vrmClipState().active", timeout=10000
                )
                acc = {
                    "leftHead": 9.9, "rightHead": 9.9,
                    "leftTorso": 9.9, "rightTorso": 9.9,
                    "leftY": 0.0, "rightY": 0.0,
                    "tips": 9.9, "hands": 9.9, "finger": 0.0,
                }
                while page.evaluate("() => window.vrmClipState().active"):
                    page.wait_for_timeout(45)
                    m = page.evaluate(CLIP_METRICS)
                    for side in ("left", "right"):
                        acc[f"{side}Head"] = min(acc[f"{side}Head"], m[side]["head"])
                        acc[f"{side}Torso"] = min(acc[f"{side}Torso"], m[side]["torso"])
                        acc[f"{side}Y"] = max(acc[f"{side}Y"], m[side]["y"])
                    acc["tips"] = min(acc["tips"], m["tips"])
                    acc["hands"] = min(acc["hands"], m["hands"])
                    acc["finger"] = max(acc["finger"], m["finger"])

                # Safety: no hand inside the head or torso.
                assert acc["leftHead"] >= MIN_HEAD_CLEARANCE, (name, acc)
                assert acc["rightHead"] >= MIN_HEAD_CLEARANCE, (name, acc)
                assert acc["leftTorso"] >= MIN_TORSO_CLEARANCE, (name, acc)
                assert acc["rightTorso"] >= MIN_TORSO_CLEARANCE, (name, acc)
                # Documented reach / shape per clip.
                for key, (op, value) in expected.items():
                    actual = acc[key]
                    if op == "<=":
                        assert actual <= value + 1e-6, (name, key, acc)
                    else:
                        assert actual >= value - 1e-6, (name, key, acc)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
