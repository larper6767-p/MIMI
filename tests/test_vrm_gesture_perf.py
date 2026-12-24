"""Step 16f headed perf check with a pose gesture playing.

Headless Chromium on this machine uses SwiftShader and runs the VRM page at
about 8-10 fps, so the real >=30 fps / 0 long tasks / 0 bounds-recomputes
assertion is opt-in via ``EVELYN_STEP16F_HEADED=1`` (same convention as the
Step 17 Studio perf test).  It drives the real web/vrm page with MIMI2 and a
looping ``wave`` pose timeline.
"""

from __future__ import annotations

import http.server
import os
import sys
import threading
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

MODEL = ROOT / "characters" / "MIMI2.vrm"
INDEX = ROOT / "web" / "vrm" / "index.html"
VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not MODEL.exists() or not INDEX.exists() or not VRM_MAP.exists(),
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _frames(page, count=3):
    page.evaluate(
        "(n) => new Promise((resolve) => { let left = n;"
        " const step = () => { if (left <= 0) { resolve(true); return; }"
        " left -= 1; requestAnimationFrame(step); };"
        " requestAnimationFrame(step); })",
        count,
    )


def _send(page, payload):
    page.evaluate(
        "(payload) => window.handleCommand(JSON.stringify(payload))", payload
    )


def _expand_wave() -> tuple[list[dict], float]:
    spec = load_body_spec()
    library = load_hand_poses()
    gestures = {
        gesture.name: gesture
        for gesture in load_gesture_manifest(spec=spec, hand_library=library)
    }
    clean, _ = validate_timeline(
        gestures["wave"].timeline, spec, hand_library=library
    )
    keys = []
    for key in clean["keys"]:
        pose = key["pose"]
        keys.append(
            {
                "t": float(key["t"]),
                "ease": str(key.get("ease", "smooth")),
                "bones": pose_to_bone_degrees(
                    pose, spec, hand_library=library
                ),
                "expressions": dict(pose.get("expressions") or {}),
                "gaze": dict(pose.get("gaze") or {}),
            }
        )
    return keys, float(spec.get("max_speed_deg_s", 540.0))


@pytest.mark.skipif(
    os.environ.get("EVELYN_STEP16F_HEADED") != "1",
    reason="set EVELYN_STEP16F_HEADED=1 to measure real rendered fps on a display",
)
def test_gesture_playing_perf_headed():
    keys, max_speed = _expand_wave()
    server = _serve_repo()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=False)
            except Exception as exc:  # noqa: BLE001 - optional headed browser
                pytest.skip(f"headed Chromium unavailable: {exc}")
            context = browser.new_context(viewport={"width": 640, "height": 800})
            context.add_init_script(
                """
                window.__step16fPerfWindows = [];
                window.__step16fLongTasks = [];
                let _step16fLatest;
                Object.defineProperty(window, 'vrmPerfLatest', {
                  configurable: true,
                  get() { return _step16fLatest; },
                  set(v) {
                    _step16fLatest = v;
                    if (v) window.__step16fPerfWindows.push(v);
                  },
                });
                try {
                  new PerformanceObserver((list) => {
                    for (const e of list.getEntries()) {
                      window.__step16fLongTasks.push(e.duration);
                    }
                  }).observe({ entryTypes: ['longtask'] });
                } catch (err) {}
                """
            )
            page = context.new_page()
            page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'",
                timeout=10000,
            )
            rest_pose = build_rest_pose_args(load_vrm_map(VRM_MAP))
            _send(
                page,
                {
                    "type": "load_model",
                    "path": str(MODEL),
                    "url": f"{base}/characters/MIMI2.vrm",
                    "rest_pose": rest_pose,
                },
            )
            page.wait_for_function(
                "() => window.vrmLoadedGeneration === 1"
                " && window.vrmSwapSnapshot",
                timeout=60000,
            )
            _frames(page, 5)
            page.bring_to_front()

            _send(page, {"type": "set_perf", "enabled": True})
            page.wait_for_function(
                "() => window.__step16fPerfWindows.length >= 1",
                timeout=5000,
            )
            page.evaluate(
                "() => { window.__step16fPerfWindows.length = 0;"
                " window.__step16fLongTasks.length = 0; }"
            )
            _send(
                page,
                {
                    "type": "play_pose_timeline",
                    "keys": keys,
                    "loops": 2,
                    "speed": 1.0,
                    "fade_in_ms": 250.0,
                    "fade_out_ms": 250.0,
                    "max_speed": max_speed,
                    "name": "wave",
                },
            )
            page.wait_for_function(
                "() => window.__step16fPerfWindows.length >= 3",
                timeout=8000,
            )
            result = page.evaluate(
                """() => ({
                  windows: window.__step16fPerfWindows.slice(),
                  longTasks: window.__step16fLongTasks.slice(),
                  pose: window.vrmPoseState(),
                })"""
            )
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

    windows = result["windows"]
    assert len(windows) >= 3, result
    total_frames = sum(w["frames"] for w in windows)
    total_seconds = sum(w["frames"] / max(w["fps"], 1e-9) for w in windows)
    average_fps = total_frames / total_seconds
    assert min(w["fps"] for w in windows) >= 30.0, windows
    assert average_fps >= 30.0, windows
    assert sum(w["bounds_recomputes"] for w in windows) == 0, windows
    assert sum(w["long_tasks"] for w in windows) == 0, windows
    assert result["longTasks"] == [], result["longTasks"]
    assert result["pose"]["name"] == "wave", result["pose"]
    assert result["pose"]["active"] is True, result["pose"]
    assert result["pose"]["weight"] > 0.95, result["pose"]
    print(
        f"[gesture-perf] windows={len(windows)} average_fps={average_fps:.1f} "
        f"min_fps={min(w['fps'] for w in windows):.1f} "
        f"bounds_recomputes=0 long_tasks=0 "
        f"gl={windows[-1].get('gl_renderer', '')}"
    )
