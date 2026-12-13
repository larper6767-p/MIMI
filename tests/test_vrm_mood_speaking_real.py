"""Step 16i numeric checks in real Chromium with MIMI2.

For every configured mood, drive the face while "speaking" with a synthetic
envelope plus a blink, and assert the measured eye/mouth state: the mood can
never hold the eyes closed (a blink still closes them), the mouth follows the
envelope, and the mouth is shut in silence even under a mood.

Skipped when MIMI2.vrm, Playwright, or Chromium is unavailable.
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

from avatar.vrm_moods import (  # noqa: E402
    expression_conflict_load,
    face_safe_weights,
    load_vrm_moods,
)

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not _MIMI2.exists(), reason="MIMI2.vrm missing"),
]

FRAMES = 60
BLINK_FRAMES = {28: 0.5, 29: 1.0, 30: 1.0, 31: 0.5}


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass


def _serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _load(page, base: str) -> None:
    page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
    page.wait_for_function(
        "() => typeof window.handleCommand === 'function'", timeout=10000
    )
    page.evaluate(
        """([path, url]) => window.handleCommand(JSON.stringify({
          type: 'load_model', path, url,
        }))""",
        [str(_MIMI2), f"{base}/characters/MIMI2.vrm"],
    )
    page.wait_for_function(
        "() => window.vrm && window.vrm.scene && window.vrm.scene.parent"
        " && window.vrmLoadedGeneration >= 1",
        timeout=40000,
    )
    page.evaluate(
        "() => window.handleCommand(JSON.stringify("
        "{type:'set_intents', pose:{auto_blink:false}}))"
    )


def _envelope(index: int) -> float:
    # Two speech bursts, then silence for the last eight frames.
    if index >= FRAMES - 8:
        return 0.0
    return 0.5 * (0.5 + 0.5 * math.sin(index * 0.55))


def _run_mood(page, mood_map, mood: str, conflicts: dict) -> list[dict]:
    spec = mood_map.spec(mood)
    weights = face_safe_weights(
        spec,
        conflicts,
        speaking=True,
        eye_open_floor=mood_map.eye_open_floor,
        speaking_mouth_budget=mood_map.speaking_mouth_budget,
        idle_mouth_budget=mood_map.idle_mouth_budget,
    )
    aa_values = [_envelope(index) * 0.4 for index in range(FRAMES)]
    blink_values = [BLINK_FRAMES.get(index, 0.0) for index in range(FRAMES)]
    return page.evaluate(
        """({weights, aaValues, blinkValues}) => {
            const out = [];
            for (let i = 0; i < aaValues.length; i += 1) {
              const state = window.vrmApplyFace({
                ...weights, aa: aaValues[i], blink: blinkValues[i],
              });
              out.push({...state, aa: aaValues[i], blink: blinkValues[i]});
            }
            return out;
        }""",
        {"weights": weights, "aaValues": aa_values, "blinkValues": blink_values},
    )


def _correlation(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return 0.0
    return cov / math.sqrt(vx * vy)


@pytest.fixture(scope="module")
def page_and_moods():
    server, base = _serve()
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_page(viewport={"width": 800, "height": 1000})
            _load(page, base)
            conflicts = page.evaluate("() => window.vrmExpressionConflicts()")
            yield page, load_vrm_moods(), conflicts
            browser.close()
    finally:
        server.shutdown()


def test_conflict_measurement_is_real_and_overrides_are_cleared(page_and_moods):
    page, _, conflicts = page_and_moods
    # A full blink is the unit: exactly 1.0.  The combined VRoid joy morph
    # closes the eyes and opens the mouth even though its morph names do not
    # overlap blink/aa - the reason name-based checks were not enough.
    assert conflicts["blink"]["eye"] == pytest.approx(1.0)
    assert conflicts["aa"]["mouth"] == pytest.approx(1.0)
    assert conflicts["happy"]["eye"] > 0.2
    assert conflicts["happy"]["mouth"] > 0.5

    overrides = page.evaluate(
        "() => Object.fromEntries(window.vrm.expressionManager.expressions"
        ".map((e) => [e.expressionName, [e.overrideBlink, e.overrideMouth]]))"
    )
    for name in ("happy", "sad", "angry", "relaxed", "surprised", "neutral"):
        assert overrides[name] == ["none", "none"]


def test_every_mood_while_speaking_keeps_eyes_open_and_mouth_with_the_envelope(
    page_and_moods,
):
    page, mood_map, conflicts = page_and_moods
    for mood in mood_map.mood_names():
        frames = _run_mood(page, mood_map, mood, conflicts)
        eye_open = [f["eye_open"] for f in frames]
        mouth = [f["mouth_open"] for f in frames]
        envelope = [f["aa"] for f in frames]

        open_ratio = sum(1 for value in eye_open if value >= 0.8) / len(frames)
        assert open_ratio >= 0.9, (mood, open_ratio, min(eye_open))
        # The blink still reaches the eyes under the mood.
        assert min(eye_open) < 0.3, (mood, min(eye_open))
        # And the mood never holds them closed outside the blink.
        non_blink = [
            value for frame, value in zip(frames, eye_open)
            if frame["blink"] == 0.0
        ]
        assert min(non_blink) >= 0.8, (mood, min(non_blink))

        assert _correlation(envelope, mouth) >= 0.9, (mood, mouth)
        silence = [
            value for frame, value in zip(frames, mouth) if frame["aa"] == 0.0
        ]
        assert silence and max(silence) <= 0.1, (mood, max(silence))

        _, mood_mouth = expression_conflict_load(
            face_safe_weights(
                mood_map.spec(mood),
                conflicts,
                speaking=True,
                eye_open_floor=mood_map.eye_open_floor,
                speaking_mouth_budget=mood_map.speaking_mouth_budget,
                idle_mouth_budget=mood_map.idle_mouth_budget,
            ),
            conflicts,
        )
        assert mood_mouth <= mood_map.speaking_mouth_budget + 1e-6, mood
