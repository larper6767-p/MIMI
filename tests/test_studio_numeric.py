"""Step 17 Web Studio smoke test in real Chromium with MIMI2.

Skipped when Playwright, Chromium or MIMI2 is unavailable.  The perf assertion
is opt-in via ``EVELYN_STUDIO_HEADED=1`` because headless Chromium on this
machine throttles requestAnimationFrame to ~12 Hz even for a blank page.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.studio_server import StudioServer  # noqa: E402

MODEL = ROOT / "characters" / "MIMI2.vrm"
LIBRARY = sorted((ROOT / "assets" / "poses").glob("*.json"))


pytestmark = pytest.mark.slow


def _launch(p):
    try:
        return p.chromium.launch()
    except Exception as exc:  # noqa: BLE001 - optional browser install
        pytest.skip(f"Chromium unavailable: {exc}")


@pytest.fixture()
def studio():
    if not MODEL.is_file():
        pytest.skip("MIMI2.vrm is not present")
    server = StudioServer(ROOT).start()
    try:
        yield server
    finally:
        server.stop()


def test_studio_loads_mimi2_applies_pose_and_timeline(studio, tmp_path):
    errors: list[str] = []
    page_errors: list[str] = []
    with sync_playwright() as p:
        browser = _launch(p)
        page = browser.new_context(viewport={"width": 1200, "height": 800}).new_page()
        page.on(
            "console",
            lambda msg: errors.append(f"{msg.type}: {msg.text}")
            if msg.type == "error"
            else None,
        )
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        try:
            page.goto(studio.url, wait_until="load", timeout=30000)
            page.wait_for_function(
                "() => window.studio && window.studio.getState"
                " && window.studio.getState().model",
                timeout=60000,
            )
            state = page.evaluate("window.studio.getState()")
            assert state["ready"] is True
            assert state["model"] is True
            assert "happy" in state["expressions"]
            assert "relaxed" in state["expressions"]

            think = json.loads(
                (ROOT / "assets" / "poses" / "think.json").read_text("utf-8")
            )
            page.evaluate("doc => window.studio.applyPose(doc)", think)
            page.wait_for_timeout(350)
            applied = page.evaluate("window.studio.getPose()")
            assert applied["joints"]["head.roll"] == pytest.approx(-9.0)
            assert applied["joints"]["rightArm.raise"] == pytest.approx(55.0)
            assert page.evaluate("window.studio.getState().collisions") == []

            data_url = page.evaluate("window.studio.captureDataURL()")
            assert data_url.startswith("data:image/png;base64,")
            assert len(data_url) > 20000
            (tmp_path / "studio_think.png").write_bytes(
                base64.b64decode(data_url.split(",", 1)[1])
            )

            wave = json.loads(
                (ROOT / "assets" / "poses" / "wave.json").read_text("utf-8")
            )
            page.evaluate("doc => window.studio.applyTimeline(doc)", wave)
            for t in (0.0, 0.45, 0.9, 1.35, 1.8, 2.4):
                page.evaluate("t => window.studio.setPlayhead(t)", t)
                page.wait_for_timeout(80)
            page.wait_for_timeout(300)
            assert page.evaluate("window.studio.getState().collisions") == []
            page.screenshot(path=str(tmp_path / "studio_wave.png"))

            # Every starter document must land on the rig and stay clear of the
            # head/torso collision guard.
            for path in LIBRARY:
                document = json.loads(path.read_text("utf-8"))
                if "keys" in document:
                    page.evaluate("doc => window.studio.applyTimeline(doc)", document)
                    page.evaluate("() => window.studio.setPlayhead(0)")
                else:
                    page.evaluate("doc => window.studio.applyPose(doc)", document)
                page.wait_for_timeout(280)
                collisions = page.evaluate("window.studio.getState().collisions")
                assert collisions == [], (path.name, collisions)

            # Undo/redo must restore the previous pose.
            before = page.evaluate("window.studio.getPose()")
            page.evaluate(
                "() => window.studio.applyPose({version:1,joints:{'head.yaw':30}})"
            )
            page.evaluate("() => document.getElementById('undo').click()")
            page.wait_for_timeout(120)
            after = page.evaluate("window.studio.getPose()")
            assert after == before

            assert page_errors == [], page_errors
            assert errors == [], errors
        finally:
            browser.close()


@pytest.mark.skipif(
    os.environ.get("EVELYN_STUDIO_HEADED") != "1",
    reason="set EVELYN_STUDIO_HEADED=1 to measure real rAF on a display",
)
def test_studio_scrub_perf_headed(studio):
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=False)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"headed Chromium unavailable: {exc}")
        page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
        try:
            page.goto(studio.url, wait_until="load", timeout=30000)
            page.wait_for_function(
                "() => window.studio && window.studio.getState"
                " && window.studio.getState().model",
                timeout=60000,
            )
            page.bring_to_front()
            page.wait_for_timeout(500)
            result = page.evaluate(
                """async () => {
                  window.studio.applyTimeline({
                    version: 1, name: 'perf', duration: 4, keys: [
                      {t: 0, ease: 'smooth', pose: {joints: {'head.yaw': -25, 'leftArm.raise': 20}}},
                      {t: 2, ease: 'smooth', pose: {joints: {'head.yaw': 25, 'leftArm.raise': 110, 'rightForearm.bend': 80}}},
                      {t: 4, ease: 'smooth', pose: {joints: {'head.yaw': -25, 'leftArm.raise': 20}}},
                    ],
                  });
                  let frames = 0;
                  let scrubs = 0;
                  let maxApply = 0;
                  const started = performance.now();
                  const timer = setInterval(() => {
                    window.studio.setPlayhead(((performance.now() - started) / 1000) % 4);
                    scrubs += 1;
                  }, 16);
                  await new Promise((resolve) => {
                    const tick = () => {
                      frames += 1;
                      maxApply = Math.max(maxApply, window.studio.getState().applyMs);
                      if (performance.now() - started < 3000) requestAnimationFrame(tick);
                      else resolve();
                    };
                    requestAnimationFrame(tick);
                  });
                  clearInterval(timer);
                  return {
                    frames,
                    seconds: (performance.now() - started) / 1000,
                    scrubs,
                    maxApply,
                    fps: frames / ((performance.now() - started) / 1000),
                    perf: window.studioPerf,
                  };
                }"""
            )
            assert result["fps"] >= 30.0, result
            assert result["maxApply"] < 8.0, result
            assert result["scrubs"] >= 60, result
        finally:
            browser.close()
