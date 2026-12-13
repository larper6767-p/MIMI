"""Step 16h: real-Chromium checks for the click-through silhouette.

Loads MIMI2, captures the low-res alpha mask, and checks that it matches the
rendered pose (non-empty, correctly oriented, and consistent with the page's
own raycast at the head), that unchanged frames are deduplicated by hash, and
that capture stays well inside the frame budget at ~10 Hz.

Skipped when MIMI2.vrm, Playwright, or Chromium is unavailable.
"""

from __future__ import annotations

import base64
import http.server
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.silhouette import SilhouetteMask, unpack_bits  # noqa: E402

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not _MIMI2.exists(), reason="MIMI2.vrm missing"),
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


def _frames(page, count=3) -> None:
    page.evaluate(
        "(n) => new Promise((resolve) => {"
        " let left = n;"
        " const step = () => { if (left <= 0) { resolve(true); return; }"
        " left -= 1; requestAnimationFrame(step); };"
        " requestAnimationFrame(step); })",
        count,
    )


def _load(page, base, width=800, height=1000) -> None:
    page.set_viewport_size({"width": width, "height": height})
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
        " && window.vrmLoadedGeneration === 1",
        timeout=40000,
    )
    _frames(page, 4)


@pytest.fixture(scope="module")
def browser_page():
    server, base = _serve()
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_page(viewport={"width": 800, "height": 1000})
            _load(page, base)
            yield page
            browser.close()
    finally:
        server.shutdown()


def _capture(page) -> dict:
    return page.evaluate(
        "() => window.vrmSilhouetteCapture(true)"
    )


def _mask(snapshot: dict) -> SilhouetteMask:
    width = snapshot["width"]
    height = snapshot["height"]
    return SilhouetteMask(
        width,
        height,
        unpack_bits(base64.b64decode(snapshot["bits"]), width, height),
        snapshot["viewport_width"],
        snapshot["viewport_height"],
        coverage=snapshot["coverage"],
    )


def test_silhouette_matches_the_rendered_pose(browser_page) -> None:
    snapshot = _capture(browser_page)
    assert snapshot is not None
    mask = _mask(snapshot)

    # Long side is capped and the aspect follows the viewport.
    assert max(mask.width, mask.height) <= 192
    assert mask.viewport_width == 800
    assert mask.viewport_height == 1000
    assert abs((mask.width / mask.height) - 0.8) < 0.02

    # She is visible, roughly centred horizontally, and upright: the mask's
    # top row is the top of the window (WebGL's readback is flipped in JS).
    assert not mask.empty
    assert 0.01 < mask.coverage < 0.9
    bbox = mask.bbox()
    assert bbox is not None
    min_x, min_y, max_x, max_y = bbox
    assert max_y > min_y
    centre_x = (min_x + max_x) / 2
    assert abs(centre_x - mask.width / 2) < mask.width * 0.25
    # Head above feet, with a healthy vertical extent.
    assert (max_y - min_y) > mask.height * 0.25

    # The page's own bone projection must land inside the silhouette, and a
    # far corner must not.
    head = browser_page.evaluate("() => window.vrmBoneScreenPoint('head')")
    assert head is not None
    assert mask.contains(head["x"], head["y"])
    assert not mask.contains(4.0, 4.0)


def test_silhouette_is_deduplicated_by_hash(browser_page) -> None:
    browser_page.evaluate(
        "() => window.handleCommand(JSON.stringify({type:'set_fps', fps: 1}))"
    )
    _frames(browser_page, 3)
    first = _capture(browser_page)
    second = _capture(browser_page)
    assert first["hash"] == second["hash"]
    stats_before = browser_page.evaluate("() => window.vrmSilhouetteStats()")
    third = _capture(browser_page)
    stats_after = browser_page.evaluate("() => window.vrmSilhouetteStats()")
    assert third["hash"] == first["hash"]
    assert stats_after["sent"] == stats_before["sent"]
    browser_page.evaluate(
        "() => window.handleCommand(JSON.stringify({type:'set_fps', fps: 60}))"
    )


def _measure(page, seconds: float = 1.2) -> dict:
    return page.evaluate(
        """(seconds) => new Promise((resolve) => {
            const start = performance.now();
            const statsBefore = window.vrmSilhouetteStats();
            let frames = 0;
            let longTasks = 0;
            let longestTask = 0;
            let observer = null;
            try {
                observer = new PerformanceObserver((list) => {
                    for (const entry of list.getEntries()) {
                        longTasks += 1;
                        longestTask = Math.max(longestTask, entry.duration);
                    }
                });
                observer.observe({ entryTypes: ['longtask'] });
            } catch (err) { observer = null; }
            const tick = () => {
                frames += 1;
                if (performance.now() - start < seconds * 1000) {
                    requestAnimationFrame(tick);
                    return;
                }
                if (observer) observer.disconnect();
                const stats = window.vrmSilhouetteStats();
                const captures = stats.captures - statsBefore.captures;
                resolve({
                    fps: frames * 1000 / (performance.now() - start),
                    longTasks,
                    longestTask,
                    captures,
                    averageCaptureMs: captures
                        ? (stats.totalMs - statsBefore.totalMs) / captures
                        : 0,
                    averageReadbackMs: captures
                        ? (stats.totalReadbackMs - statsBefore.totalReadbackMs)
                          / captures
                        : 0,
                });
            };
            requestAnimationFrame(tick);
        })""",
        seconds,
    )


def test_silhouette_capture_cost_and_frame_rate(browser_page) -> None:
    browser_page.evaluate(
        "() => window.handleCommand(JSON.stringify({type:'set_fps', fps: 60}))"
    )
    browser_page.evaluate("() => window.vrmSetSilhouetteEnabled(false)")
    _frames(browser_page, 3)
    baseline = _measure(browser_page)

    browser_page.evaluate("() => window.vrmSetSilhouetteEnabled(true)")
    _frames(browser_page, 3)
    enabled = _measure(browser_page)
    metrics = {"baseline": baseline, "enabled": enabled}

    # Software-rendered headless Chromium is much slower than the desktop, so
    # compare against the same page's own baseline while still requiring the
    # 30 fps target when the machine can reach it.  The margins are wide
    # because SwiftShader frame times swing by tens of percent between runs;
    # the capture-cost assertion below is the tight guard.
    target = min(30.0, baseline["fps"] * 0.8)
    assert enabled["fps"] >= target, metrics
    assert enabled["fps"] >= baseline["fps"] * 0.75, metrics
    # Rendering the 192 px target plus packing is at most a fraction of a
    # frame; the GPU readback is async and must not block one.
    frame_ms = 1000.0 / max(baseline["fps"], 1.0)
    assert enabled["averageCaptureMs"] < min(20.0, frame_ms * 0.3), metrics
    # ~10 Hz over the measurement window, with slack for forced captures.
    assert enabled["captures"] <= 18, metrics
    assert enabled["longestTask"] < 200.0, metrics
    assert enabled["averageReadbackMs"] < 500.0, metrics
