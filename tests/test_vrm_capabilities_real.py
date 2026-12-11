"""Step 13: capabilities and BODY prompt from the real MIMI2.vrm file.

The page reports VRM version, humanoid bones, expression names (presets plus
custom ``Fcl_*`` names), lookAt, spring-bone count, height, and licence meta.
``capabilities_from_loaded`` narrows the intent map to targets that actually
exist, and the BODY prompt must list only the markers MIMI2 can perform.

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
sys.path.insert(0, str(ROOT / "tests"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.vrm_map import load_vrm_map  # noqa: E402
from avatar.vrm_renderer import capabilities_from_loaded  # noqa: E402
from body_tags import actions, build_body_prompt  # noqa: E402

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"
_VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists() or not _VRM_MAP.exists(),
        reason="MIMI2.vrm or config/avatar_maps/vrm.json not present",
    ),
]


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass


def _serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _marker_lines(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if line.startswith("- ") and ": " in line:
            key, value = line[2:].split(": ", 1)
            out[key] = value
    return out


def _load_real_capabilities() -> dict:
    server, base = _serve()
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_page(viewport={"width": 800, "height": 1000})
            page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'"
            )
            page.evaluate(
                """([path,url]) => window.handleCommand(
                    JSON.stringify({type:'load_model',path,url})
                )""",
                [str(_MIMI2), f"{base}/characters/MIMI2.vrm"],
            )
            page.wait_for_function(
                "() => window.vrm && window.vrm.humanoid"
                " && window.vrm.scene && window.vrm.scene.parent",
                timeout=30000,
            )
            payload = page.evaluate("() => window.vrmCapabilities()")
            browser.close()
    finally:
        server.shutdown()
    return payload


def test_mimi2_reports_real_capabilities_and_licence() -> None:
    raw = _load_real_capabilities()
    caps = capabilities_from_loaded(raw, load_vrm_map(_VRM_MAP), str(_MIMI2))

    assert caps.renderer == "vrm"
    assert caps.meta["vrm_version"] == "1"
    assert caps.meta["title"] == "MIMI2"
    assert len(caps.expressions) == 14
    assert "happy" in caps.expressions
    assert caps.meta["preset_expressions"] == caps.expressions
    assert caps.meta["custom_expressions"] == []
    assert "head" in caps.meta["humanoid_bones"]
    assert caps.meta["spring_bone_count"] == 119
    assert abs(caps.meta["height"] - 1.8413) < 0.01
    assert caps.has_lookat is True
    assert caps.moods == [
        "idle", "joyful", "excited", "embarrassed", "sad", "angry",
        "surprised", "curious", "relaxed", "love", "aroused",
    ]
    # VRM has no raw writable parameters and no motion3 files.
    assert caps.raw_params == set()
    assert caps.supports_motion_files is False

    license_info = caps.meta["license"]
    assert license_info["author"] == "BORI"
    assert license_info["commercialUsage"] == "personalNonProfit"
    assert license_info["allowRedistribution"] is False
    assert license_info["modification"] == "prohibited"
    assert license_info["creditNotation"] == "required"
    assert license_info["violent"] is False
    assert license_info["sexual"] is True


def test_mimi2_body_prompt_only_lists_supported_markers() -> None:
    raw = _load_real_capabilities()
    caps = capabilities_from_loaded(raw, load_vrm_map(_VRM_MAP), str(_MIMI2))
    lines = _marker_lines(build_body_prompt(actions(), caps))

    # MIMI2 has no blush/tears/face-dark/blood/hand/star/heart/white-eyes
    # expressions and VRM exposes no raw ParamSwitch parameters.
    assert lines["effect marker (one of)"] == "(none enabled)"
    for name in (
        "blush", "tears", "face_dark", "blood",
        "hand_right", "hand_left", "star_eyes", "heart_eyes", "white_eyes",
    ):
        assert name not in lines["effect marker (one of)"]

    # Head, neck, eyes, and lookAt are present, so these remain available.
    assert lines["tone marker (one of)"] == (
        "idle, joyful, excited, embarrassed, sad, angry, surprised, curious, "
        "relaxed, love, aroused"
    )
    assert lines["look marker (one of)"] == "left, right, up, down"
    assert lines["gesture marker (one of)"] == "nod, shake, tilt, wink"
