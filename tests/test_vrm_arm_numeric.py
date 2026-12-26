"""Step 16f/19 numeric checks in real Chromium.

Replaces the broken Step 16e VRMA arm clips with rest-relative body-spec pose
timelines and measures the real rendered bones on MIMI2, the committed Step 19
synthetic VRM0 sparse and VRM1 reduced fixtures (plus an optional local second
real model).  For every gesture we sample t=0, the first frame, mid, the last
frame and fade-in/fade-out, verify rest start/end within 1 degree, upper-arm
T-pose safety, and hand/head/torso clearance.  Also checks finger curl sign,
pose-layer finger precedence, and the arm joint clamp.
"""

from __future__ import annotations

import http.server
import math
import os
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.body_spec import (  # noqa: E402
    load_body_spec,
    pose_to_bone_degrees,
    validate_timeline,
)
from avatar.vrm_gestures import load_gesture_manifest  # noqa: E402
from avatar.vrm_hands import load_hand_poses  # noqa: E402
from avatar.vrm_renderer import (  # noqa: E402
    build_rest_pose_args,
    load_vrm_map,
)

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"
_SPARSE_VRM0 = ROOT / "tests" / "fixtures" / "synthetic_vrm0_sparse.vrm"
_REDUCED_VRM1 = ROOT / "tests" / "fixtures" / "synthetic_vrm1_reduced.vrm"
_INDEX = ROOT / "web" / "vrm" / "index.html"
_VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists()
        or not _SPARSE_VRM0.exists()
        or not _REDUCED_VRM1.exists()
        or not _INDEX.exists()
        or not _VRM_MAP.exists(),
        reason="MIMI2.vrm, synthetic fixtures, web/vrm/index.html, or vrm.json missing",
    ),
]

_MODEL_RESULTS: dict[str, list[dict[str, float | str]]] = {}

FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")
ARM_BONES = (
    "leftUpperArm", "leftLowerArm", "leftHand",
    "rightUpperArm", "rightLowerArm", "rightHand",
)
MIN_HEAD_CLEARANCE = 0.05
MIN_TORSO_CLEARANCE = 0.04


def _model_cases() -> list[tuple[str, Path, str]]:
    """MIMI2, the committed synthetic fixtures, plus a local second model.

    The Step 19 synthetic fixtures are self-authored CC0-1.0 procedural GLBs:
    VRM 0.0 sparse (17 bones, no upperChest/shoulders/fingers) and VRM 1.0
    reduced (50 bones, no eyes/jaw/toes).  When present, the repo-local MIMI
    red-outfit model is also exercised; STEP16F_SECOND_MODEL can point at
    another repo-local VRM, e.g. MIMI4.
    """
    cases: list[tuple[str, Path, str]] = [
        ("MIMI2", _MIMI2, "characters/MIMI2.vrm"),
        (
            "synthetic_sparse_vrm0",
            _SPARSE_VRM0,
            "tests/fixtures/synthetic_vrm0_sparse.vrm",
        ),
        (
            "synthetic_reduced_vrm1",
            _REDUCED_VRM1,
            "tests/fixtures/synthetic_vrm1_reduced.vrm",
        ),
    ]
    candidates: list[Path] = []
    override = os.environ.get("STEP16F_SECOND_MODEL", "").strip()
    if override:
        candidates.append(Path(override))
    candidates.append(
        ROOT / "characters" / "vrm"
        / "96ac8db67bfd0ddf6a2ab60ac0801c7f413cb1b9.vrm"
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(ROOT.resolve())
        except (OSError, ValueError):
            continue
        if resolved.is_file() and resolved != _MIMI2.resolve():
            label = "MIMI" if candidate.name.startswith("96ac8") else candidate.stem
            cases.append(
                (label, candidate, resolved.relative_to(ROOT.resolve()).as_posix())
            )
            break
    return cases


_MODEL_CASES = _model_cases()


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


def _load(page, base, model_path: Path, model_rel: str, generation: int = 1):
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
        [str(model_path), f"{base}/{model_rel}", pose],
    )
    page.wait_for_function(
        "(g) => window.vrmLoadedGeneration === g && window.vrmSwapSnapshot",
        arg=generation,
        timeout=60000,
    )
    _frames(page, 4)


def _send(page, payload):
    page.evaluate(
        "(payload) => window.handleCommand(JSON.stringify(payload))", payload
    )


def _expand_timeline(gesture, spec, hand_library):
    clean, _warnings = validate_timeline(
        gesture.timeline, spec, hand_library=hand_library
    )
    keys = []
    for key in clean["keys"]:
        pose = key["pose"]
        keys.append(
            {
                "t": float(key["t"]),
                "ease": str(key.get("ease", "smooth")),
                "bones": pose_to_bone_degrees(
                    pose, spec, hand_library=hand_library
                ),
                "expressions": dict(pose.get("expressions") or {}),
                "gaze": dict(pose.get("gaze") or {}),
            }
        )
    return keys


POSE_METRICS = r"""
() => {
  const vrm = window.vrm; const get = (n) => vrm.humanoid.getNormalizedBoneNode(n);
  const pos = (o) => { const e = o.matrixWorld.elements; return [e[12], e[13], e[14]]; };
  const dist = (a, b) => Math.hypot(a[0]-b[0], a[1]-b[1], a[2]-b[2]);
  const rad2deg = 180 / Math.PI;
  vrm.scene.updateMatrixWorld(true);
  const head = ['head','neck'].map(get).filter(Boolean).map(pos);
  const torso = ['chest','upperChest','hips'].map(get).filter(Boolean).map(pos);
  const out = { pose: window.vrmPoseState(), clear: {}, angles: {} };
  for (const side of ['left','right']) {
    const bones = ['Hand','IndexDistal','MiddleDistal','RingDistal','LittleDistal','ThumbDistal']
      .map((b) => get(side + b)).filter(Boolean).map(pos);
    const minTo = (targets) => {
      let m = 1e9;
      for (const a of bones) for (const b of targets) m = Math.min(m, dist(a, b));
      return m;
    };
    out.clear[side] = { head: minTo(head), torso: minTo(torso) };
    for (const joint of ['UpperArm','LowerArm','Hand']) {
      const node = get(side + joint);
      if (node) {
        out.angles[side + joint] = [
          node.rotation.x * rad2deg,
          node.rotation.y * rad2deg,
          node.rotation.z * rad2deg,
        ];
      }
    }
  }
  return out;
}
"""


POSE_SAMPLER = r"""
(args) => new Promise((resolve) => {
  const snapshot = () => {
    const vrm = window.vrm; const get = (n) => vrm.humanoid.getNormalizedBoneNode(n);
    const pos = (o) => { const e = o.matrixWorld.elements; return [e[12], e[13], e[14]]; };
    const dist = (a, b) => Math.hypot(a[0]-b[0], a[1]-b[1], a[2]-b[2]);
    const rad2deg = 180 / Math.PI;
    vrm.scene.updateMatrixWorld(true);
    const head = ['head','neck'].map(get).filter(Boolean).map(pos);
    const torso = ['chest','upperChest','hips'].map(get).filter(Boolean).map(pos);
    const out = { pose: window.vrmPoseState(), clear: {}, angles: {} };
    for (const side of ['left','right']) {
      const bones = ['Hand','IndexDistal','MiddleDistal','RingDistal','LittleDistal','ThumbDistal']
        .map((b) => get(side + b)).filter(Boolean).map(pos);
      const minTo = (targets) => {
        let m = 1e9;
        for (const a of bones) for (const b of targets) m = Math.min(m, dist(a, b));
        return m;
      };
      out.clear[side] = { head: minTo(head), torso: minTo(torso) };
      for (const joint of ['UpperArm','LowerArm','Hand']) {
        const node = get(side + joint);
        if (node) {
          out.angles[side + joint] = [
            node.rotation.x * rad2deg,
            node.rotation.y * rad2deg,
            node.rotation.z * rad2deg,
          ];
        }
      }
    }
    return out;
  };
  const duration = args.duration;
  const samples = [];
  window.handleCommand(JSON.stringify(args.payload));
  // Explicit t=0 sample before the first rendered frame.
  samples.push(snapshot());
  const deadline = performance.now() + (duration + 3.0) * 1000;
  const step = () => {
    const sample = snapshot();
    samples.push(sample);
    const state = sample.pose;
    if (
      (state.elapsed >= duration && (state.weight <= 0.5 || !state.active)) ||
      performance.now() > deadline
    ) {
      resolve(samples);
      return;
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
})
"""


def _max_arm_delta(angles, rest) -> float:
    largest = 0.0
    for bone in ARM_BONES:
        if bone not in angles or bone not in rest:
            continue
        for a, b in zip(angles[bone], rest[bone]):
            diff = abs((a - b + 180.0) % 360.0 - 180.0)
            largest = max(largest, diff)
    return largest


def _arm_change(angles, rest) -> float:
    return _max_arm_delta(angles, rest)


def _upper_arm_toward_t_pose(side: str, angles, rest) -> float:
    """Positive means the upper arm moved closer to the T-pose (z=0)."""
    bone = f"{side}UpperArm"
    if bone not in angles or bone not in rest:
        return 0.0
    if side == "left":
        # Left rest z is negative; increasing z moves toward 0 (T-pose).
        return angles[bone][2] - rest[bone][2]
    # Right rest z is positive; decreasing z moves toward 0 (T-pose).
    return rest[bone][2] - angles[bone][2]


def _open_browser():
    server = _serve_repo()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return server, base


@pytest.fixture(scope="module")
def pose_library():
    spec = load_body_spec()
    hand_library = load_hand_poses()
    gestures = load_gesture_manifest(spec=spec, hand_library=hand_library)
    return spec, hand_library, gestures


@pytest.mark.parametrize(
    "label, model_path, model_rel",
    _MODEL_CASES,
    ids=[case[0] for case in _MODEL_CASES],
)
def test_pose_gestures_are_rest_safe_and_clear_in_chromium(
    label, model_path, model_rel, pose_library
):
    spec, hand_library, gestures = pose_library
    server, base = _open_browser()
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_context(
                viewport={"width": 560, "height": 760}
            ).new_page()
            _load(page, base, model_path, model_rel)
            table_rows: list[dict[str, float | str]] = []
            for gesture in gestures:
                keys = _expand_timeline(gesture, spec, hand_library)
                duration = float(keys[-1]["t"])
                assert duration == pytest.approx(gesture.duration)
                _send(page, {"type": "stop_pose", "immediate": True})
                _send(page, {"type": "set_intents", "hand_pose": {}})
                _frames(page, 3)
                rest = page.evaluate(POSE_METRICS)
                assert rest["pose"]["active"] is False
                rest_angles = rest["angles"]

                payload = {
                    "type": "play_pose_timeline",
                    "keys": keys,
                    "loops": 1,
                    "speed": 1.0,
                    "fade_in_ms": 250.0,
                    "fade_out_ms": 250.0,
                    "max_speed": float(
                        spec.get("max_speed_deg_s", 540.0)
                    ),
                    "name": gesture.name,
                }
                samples = page.evaluate(
                    POSE_SAMPLER,
                    {"payload": payload, "duration": duration},
                )
                assert len(samples) >= 5, (label, gesture.name, len(samples))
                t0 = samples[0]
                first = samples[1]
                fade_in = next(
                    (
                        s
                        for s in samples
                        if s["pose"]["elapsed"] > 0.0
                        and 0.0 < s["pose"]["weight"] < 0.9
                    ),
                    first,
                )
                mid = min(
                    samples,
                    key=lambda s: abs(s["pose"]["elapsed"] - duration / 2.0),
                )
                last = min(
                    samples,
                    key=lambda s: abs(s["pose"]["elapsed"] - duration),
                )
                fade_out = next(
                    (
                        s
                        for s in samples
                        if s["pose"]["elapsed"] >= duration - 1e-6
                        and s["pose"]["weight"] < 0.9
                    ),
                    last,
                )

                # Start/end rest-pose equality (within 1 degree).
                assert t0["pose"]["elapsed"] == pytest.approx(0.0, abs=1e-6)
                assert _max_arm_delta(t0["angles"], rest_angles) <= 1.0, (
                    label, gesture.name, "t=0",
                    _max_arm_delta(t0["angles"], rest_angles),
                )
                assert _max_arm_delta(first["angles"], rest_angles) <= 1.0, (
                    label, gesture.name, "first frame",
                    _max_arm_delta(first["angles"], rest_angles),
                )
                assert _max_arm_delta(fade_in["angles"], rest_angles) <= 1.0, (
                    label, gesture.name, "fade-in",
                    _max_arm_delta(fade_in["angles"], rest_angles),
                )
                assert _max_arm_delta(last["angles"], rest_angles) <= 1.0, (
                    label, gesture.name, "last frame",
                    _max_arm_delta(last["angles"], rest_angles),
                )
                assert _max_arm_delta(fade_out["angles"], rest_angles) <= 1.0, (
                    label, gesture.name, "fade-out",
                    _max_arm_delta(fade_out["angles"], rest_angles),
                )
                assert fade_in["pose"]["weight"] < 0.9
                assert mid["pose"]["weight"] > 0.95
                assert fade_out["pose"]["weight"] < 0.9
                assert mid["pose"]["elapsed"] > duration * 0.35
                assert last["pose"]["elapsed"] >= duration - 0.05

                # The gesture actually moved during the middle.
                moved = max(
                    _arm_change(s["angles"], rest_angles) for s in samples
                )
                assert moved > 5.0, (label, gesture.name, moved)

                max_toward = {"left": 0.0, "right": 0.0}
                min_head = {"left": 9.9, "right": 9.9}
                min_torso = {"left": 9.9, "right": 9.9}
                for sample in samples + [rest]:
                    angles = sample["angles"]
                    for side in ("left", "right"):
                        min_head[side] = min(
                            min_head[side], sample["clear"][side]["head"]
                        )
                        min_torso[side] = min(
                            min_torso[side], sample["clear"][side]["torso"]
                        )
                        toward = _upper_arm_toward_t_pose(
                            side, angles, rest_angles
                        )
                        max_toward[side] = max(max_toward[side], toward)
                        if side not in gesture.raised_arms:
                            assert toward <= 0.5, (
                                label, gesture.name, side,
                                "moved toward T-pose", toward,
                            )
                        assert sample["clear"][side]["head"] >= (
                            MIN_HEAD_CLEARANCE
                        ), (label, gesture.name, side, "head clearance", sample)
                        assert sample["clear"][side]["torso"] >= (
                            MIN_TORSO_CLEARANCE
                        ), (label, gesture.name, side, "torso clearance", sample)
                for side in gesture.raised_arms:
                    assert max_toward[side] > 1.0, (
                        label, gesture.name, side,
                        "documented raised arm never moved toward T-pose",
                    )
                row = {
                    "model": label,
                    "gesture": gesture.name,
                    "duration_s": duration,
                    "rest_err_first_deg": _max_arm_delta(
                        first["angles"], rest_angles
                    ),
                    "rest_err_last_deg": _max_arm_delta(
                        last["angles"], rest_angles
                    ),
                    "min_head_clearance_m": min(
                        min_head["left"], min_head["right"]
                    ),
                    "min_torso_clearance_m": min(
                        min_torso["left"], min_torso["right"]
                    ),
                    "moved_deg": moved,
                }
                table_rows.append(row)
                print(
                    f"[gesture] {label} {gesture.name}: "
                    f"dur={duration:.2f}s "
                    f"clear_head=({min_head['left']:.3f},"
                    f"{min_head['right']:.3f})m "
                    f"clear_torso=({min_torso['left']:.3f},"
                    f"{min_torso['right']:.3f})m "
                    f"rest_err=({_max_arm_delta(first['angles'], rest_angles):.2f},"
                    f"{_max_arm_delta(last['angles'], rest_angles):.2f})deg "
                    f"moved={moved:.1f}deg"
                )
            _MODEL_RESULTS[label] = table_rows
            print(f"\n| Model | Gesture | Rest err first/last (deg) | "
                  f"Min head clearance (m) | Min torso clearance (m) | Moved (deg) |")
            print("|---|---|---|---|---|---|")
            for row in table_rows:
                print(
                    f"| {label} | {row['gesture']} | "
                    f"{row['rest_err_first_deg']:.2f}/{row['rest_err_last_deg']:.2f} | "
                    f"{row['min_head_clearance_m']:.3f} | "
                    f"{row['min_torso_clearance_m']:.3f} | "
                    f"{row['moved_deg']:.1f} |"
                )
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_finger_sign_pose_precedence_and_arm_clamp():
    server, base = _open_browser()
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_context(
                viewport={"width": 640, "height": 900}
            ).new_page()
            _load(page, base, _MIMI2, "characters/MIMI2.vrm")

            # Finger sign: curling the main joint moves the tip palm-ward.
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
            page.wait_for_timeout(200)
            _frames(page, 3)
            fist_metric = page.evaluate(FINGER_METRIC)
            for side in ("left", "right"):
                for finger in FINGERS:
                    assert (
                        fist_metric[side][finger]
                        > open_metric[side][finger] + 0.002
                    ), (
                        side, finger, open_metric[side][finger],
                        fist_metric[side][finger],
                    )

            # Pose-layer finger control wins over the hand-pose layer, while
            # non-pose-managed fingers still receive hand-pose offsets.
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _send(page, {"type": "stop_pose", "immediate": True})
            _frames(page, 3)
            rest_index = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightIndexProximal').rotation.z"
            )
            rest_middle = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightMiddleProximal').rotation.z"
            )
            _send(
                page,
                {
                    "type": "play_pose_timeline",
                    "keys": [
                        {
                            "t": 0.0,
                            "ease": "smooth",
                            "bones": {"rightIndexProximal": {"z": 30.0}},
                            "expressions": {},
                            "gaze": {"yaw": 0.0, "pitch": 0.0},
                        },
                        {
                            "t": 4.0,
                            "ease": "smooth",
                            "bones": {"rightIndexProximal": {"z": 30.0}},
                            "expressions": {},
                            "gaze": {"yaw": 0.0, "pitch": 0.0},
                        },
                    ],
                    "loops": 1,
                    "speed": 1.0,
                    "fade_in_ms": 0.0,
                    "fade_out_ms": 0.0,
                    "max_speed": 540.0,
                    "name": "finger_precedence",
                },
            )
            page.wait_for_function(
                "() => window.vrmPoseState().active", timeout=5000
            )
            page.wait_for_timeout(120)
            _frames(page, 2)
            before = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightIndexProximal').rotation.z"
            )
            assert before == pytest.approx(
                rest_index + math.radians(30.0), abs=0.05
            )
            _send(
                page,
                {
                    "type": "set_intents",
                    "hand_pose": {
                        "rightIndexProximal": {"z": 0.5},
                        "rightMiddleProximal": {"z": 0.5},
                    },
                },
            )
            page.wait_for_timeout(200)
            _frames(page, 2)
            after_index = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightIndexProximal').rotation.z"
            )
            after_middle = page.evaluate(
                "() => window.vrm.humanoid.getNormalizedBoneNode"
                "('rightMiddleProximal').rotation.z"
            )
            assert after_index == pytest.approx(before, abs=1e-3)
            assert after_middle > rest_middle + 0.2
            _send(page, {"type": "stop_pose", "immediate": True})
            _send(page, {"type": "set_intents", "hand_pose": {}})
            _frames(page, 3)

            # Arm joint clamp.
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
