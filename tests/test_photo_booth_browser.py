"""Step 22 Photo Booth browser tests in real Chromium with MIMI2.

Covers the live Photo Booth workflow: shared Studio model load, gesture/VRMA
playback, face-safe mood overlay, camera presets + orbit/pan/zoom controls,
background swatches/upload, offscreen PNG crops/compositing and WebM recording
with the visible recording indicator.  Also verifies switching back to Studio
restores the Studio snapshot and loading a model while in Photo Booth
invalidates it.

The full 15 second hard-cap / decoded-playback quality check is opt-in with
EVELYN_PHOTO_BOOTH_HEADED=1 because it intentionally runs a visible Chromium
window for the full recording duration.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

from avatar.studio_server import StudioServer  # noqa: E402

MODEL = ROOT / "characters" / "MIMI2.vrm"
pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def studio():
    if not MODEL.is_file() or MODEL.stat().st_size < 1_000_000:
        pytest.skip("MIMI2.vrm is required for Photo Booth browser tests")
    server = StudioServer(ROOT).start()
    try:
        yield server
    finally:
        server.stop()


def _launch(p, *, headless: bool = True):
    try:
        return p.chromium.launch(headless=headless)
    except Exception as exc:  # noqa: BLE001 - optional browser install
        pytest.skip(f"Chromium unavailable: {exc}")


def _chunk(kind: bytes, data: bytes) -> bytes:
    payload = kind + data
    return (
        struct.pack(">I", len(data))
        + payload
        + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)
    )


def _write_split_png(path: Path, width: int = 80, height: int = 60) -> None:
    """Left half orange, right half green; used to prove cover compositing."""
    rows = bytearray()
    for _y in range(height):
        rows.append(0)  # PNG filter: none
        for x in range(width):
            rows.extend((255, 140, 0) if x < width // 2 else (30, 180, 90))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(
            b"IHDR",
            struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
        )
        + _chunk(b"IDAT", zlib.compress(bytes(rows)))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def _collect_errors(page) -> tuple[list[str], list[str]]:
    page_errors: list[str] = []
    console_errors: list[str] = []
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    page.on(
        "console",
        lambda message: console_errors.append(message.text)
        if message.type == "error"
        else None,
    )
    return page_errors, console_errors


def _wait_photo_ready(page) -> None:
    page.wait_for_function(
        """() => Boolean(
            window.studio?.photoBooth
            && window.studio.getState().model
            && window.studio.photoBooth.getState().catalogLoaded
        )""",
        timeout=60_000,
    )
    assert page.evaluate("window.studio.photoBooth.getState().catalogError") == ""


def _view(page) -> dict:
    return page.evaluate("window.studio.photoBooth.getState().view")


def _approx(actual: float, expected: float, tol: float = 1e-6) -> bool:
    return abs(actual - expected) <= tol


def _distance(a, b) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def test_photo_booth_controls_views_background_capture_and_video(studio, tmp_path):
    pattern = tmp_path / "booth_pattern.png"
    _write_split_png(pattern)
    with sync_playwright() as p:
        browser = _launch(p)
        context = browser.new_context(
            viewport={"width": 1400, "height": 900},
            accept_downloads=True,
        )
        page = context.new_page()
        page_errors, console_errors = _collect_errors(page)
        page.goto(studio.url_for("photo-booth"), wait_until="load", timeout=30_000)
        _wait_photo_ready(page)
        page.wait_for_timeout(350)

        state = page.evaluate("window.studio.photoBooth.getState()")
        assert state["active"] is True
        assert state["catalogLoaded"] is True
        assert page.evaluate("window.studio.getState().mode") == "photo-booth"
        assert page.evaluate("document.body.classList.contains('mode-photo-booth')")
        assert page.evaluate(
            "getComputedStyle(document.getElementById('left-panel')).display"
        ) == "none"
        assert page.evaluate(
            "getComputedStyle(document.getElementById('right-panel')).display"
        ) == "none"
        assert page.evaluate(
            "getComputedStyle(document.getElementById('photo-booth-panel')).display"
        ) == "flex"
        assert page.locator("#recording-indicator").is_visible() is False
        assert page.locator("#booth-gesture-list [data-gesture]").count() == 12
        assert page.locator("#booth-clip-list [data-clip]").count() == 5
        assert page.locator("#booth-mood-list [data-mood]").count() == 11
        assert page.locator("#booth-swatches .swatch").count() == 3

        canvas_box = page.locator("#studio-canvas").bounding_box()
        assert canvas_box is not None and canvas_box["width"] > 600
        live_canvas = page.evaluate(
            """() => {
                const c = document.getElementById('studio-canvas');
                return { cw: c.clientWidth, ch: c.clientHeight, bw: c.width, bh: c.height };
            }"""
        )

        # All five tabs activate their own panel.
        for tab in ("pose", "mood", "camera", "background", "capture"):
            page.click(f".booth-tab[data-tab='{tab}']")
            assert page.evaluate(
                "tab => [...document.querySelectorAll('.booth-tab-panel')]"
                ".filter(p => p.classList.contains('active'))"
                ".map(p => p.dataset.panel)",
                tab,
            ) == [tab]
        assert page.evaluate("window.studio.photoBooth.getState().tab") == "capture"

        # --- Pose: gesture timeline playback + stop ---
        page.click(".booth-tab[data-tab='pose']")
        rest_hand = page.evaluate(
            "window.studio.getBoneWorldPosition('rightHand')"
        )
        page.click("#booth-gesture-list [data-gesture='wave']")
        page.wait_for_function(
            "() => window.studio.photoBooth.getState().gesture === 'wave'",
            timeout=5_000,
        )
        page.wait_for_timeout(500)
        wave_hand = page.evaluate(
            "window.studio.getBoneWorldPosition('rightHand')"
        )
        assert _distance(rest_hand, wave_hand) > 0.2
        assert "Playing gesture: Wave hello" in page.text_content(
            "#booth-pose-status"
        )
        assert page.evaluate(
            "window.studio.photoBooth.getState().mood.name"
        ) == "idle"
        page.click("#booth-stop-pose")
        page.wait_for_function(
            "() => window.studio.photoBooth.getState().gesture === ''",
            timeout=5_000,
        )
        page.wait_for_timeout(350)
        stopped_hand = page.evaluate(
            "window.studio.getBoneWorldPosition('rightHand')"
        )
        assert _distance(rest_hand, stopped_hand) < 0.03
        assert "Nothing playing" in page.text_content("#booth-pose-status")

        # --- Pose: VRMA clip mixer ---
        rest_head = page.evaluate("window.studio.getBoneRotation('head')")
        page.click("#booth-clip-list [data-clip='nod']")
        page.wait_for_function(
            "() => window.studio.photoBooth.getState().clip.name === 'nod'",
            timeout=10_000,
        )
        head_samples = []
        for _ in range(5):
            page.wait_for_timeout(130)
            head_samples.append(
                page.evaluate("window.studio.getBoneRotation('head')")
            )
        assert max(abs(sample[0]) for sample in head_samples) > 0.03
        assert "Playing clip: Nod" in page.text_content("#booth-pose-status")
        page.click("#booth-stop-pose")
        page.wait_for_function(
            "() => window.studio.photoBooth.getState().clip.name === ''",
            timeout=5_000,
        )
        page.wait_for_timeout(250)
        assert _distance(
            page.evaluate("window.studio.getBoneRotation('head')"), rest_head
        ) < 1e-4

        # --- Mood: same face-safe mapping endpoint, applied as an additive layer ---
        page.click(".booth-tab[data-tab='mood']")
        page.click("#booth-mood-list [data-mood='joyful']")
        page.wait_for_function(
            """() => {
                const m = window.studio.photoBooth.getState().mood;
                return m.name === 'joyful' && m.pending === '';
            }""",
            timeout=10_000,
        )
        page.wait_for_timeout(800)
        joy_state = page.evaluate("window.studio.photoBooth.getState().mood")
        assert joy_state["targetExpressions"]["happy"] > 0
        assert joy_state["currentExpressions"]["happy"] > 0.005
        assert page.evaluate("window.studio.getExpressionWeight('happy')") > 0.005
        assert "Current mood: joyful" in page.text_content("#booth-mood-status")
        page.click("#booth-mood-list [data-mood='idle']")
        page.wait_for_function(
            """() => {
                const m = window.studio.photoBooth.getState().mood;
                return m.name === 'idle' && m.pending === '';
            }""",
            timeout=10_000,
        )
        page.wait_for_timeout(900)
        assert page.evaluate("window.studio.getExpressionWeight('happy')") < 0.002

        # --- Camera: presets, tween, orbit/pan/zoom, double-click reset ---
        page.click(".booth-tab[data-tab='camera']")
        initial_view = _view(page)
        assert _approx(initial_view["yaw"], 11.0)
        assert _approx(initial_view["pitch"], 3.0)
        assert _approx(initial_view["zoom"], 1.0)
        assert _approx(initial_view["panX"], 0.0)
        assert "Yaw 11.0 deg" in page.text_content("#booth-view-readout")

        page.click("#booth-view-buttons [data-view='face']")
        page.wait_for_timeout(480)
        face_view = _view(page)
        assert face_view["zoom"] < 0.2
        assert face_view["panY"] > 0.05
        assert _approx(face_view["yaw"], 11.0)
        assert "Zoom" in page.text_content("#booth-view-readout")

        page.click("#booth-view-buttons [data-view='hands']")
        page.wait_for_timeout(480)
        hands_view = _view(page)
        assert hands_view["zoom"] < 0.5
        assert _distance(
            [hands_view["panX"], hands_view["panY"], hands_view["panZ"]],
            [face_view["panX"], face_view["panY"], face_view["panZ"]],
        ) > 0.01

        page.click("#booth-view-buttons [data-view='upper_body']")
        page.wait_for_timeout(480)
        upper_view = _view(page)
        assert upper_view["zoom"] < 2.2
        assert _distance(
            [upper_view["panX"], upper_view["panY"], upper_view["panZ"]],
            [hands_view["panX"], hands_view["panY"], hands_view["panZ"]],
        ) > 0.01

        page.click("#booth-view-buttons [data-view='reset']")
        page.wait_for_timeout(460)
        reset_view = _view(page)
        assert all(
            _approx(reset_view[key], initial_view[key], 1e-4)
            for key in ("yaw", "pitch", "zoom", "panX", "panY", "panZ")
        )

        cx = canvas_box["x"] + canvas_box["width"] / 2
        cy = canvas_box["y"] + canvas_box["height"] / 2
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx + 80, cy + 20, steps=5)
        page.mouse.up()
        page.wait_for_timeout(120)
        dragged = _view(page)
        assert _approx(dragged["yaw"], 51.0, 0.1)
        assert _approx(dragged["pitch"], 13.0, 0.1)
        assert _approx(dragged["zoom"], 1.0)

        page.mouse.wheel(0, -240)
        page.wait_for_timeout(120)
        zoomed = _view(page)
        assert 0.5 < zoomed["zoom"] < 0.95

        page.keyboard.down("Shift")
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx + 70, cy - 40, steps=5)
        page.mouse.up()
        page.keyboard.up("Shift")
        page.wait_for_timeout(120)
        panned = _view(page)
        assert _distance(
            [panned["panX"], panned["panY"], panned["panZ"]],
            [zoomed["panX"], zoomed["panY"], zoomed["panZ"]],
        ) > 0.001
        assert _approx(panned["yaw"], dragged["yaw"], 1e-3)
        assert _approx(panned["pitch"], dragged["pitch"], 1e-3)

        page.mouse.dblclick(cx, cy)
        page.wait_for_timeout(480)
        dbl_reset = _view(page)
        assert all(
            _approx(dbl_reset[key], initial_view[key], 1e-4)
            for key in ("yaw", "pitch", "zoom", "panX", "panY", "panZ")
        )

        # --- Background: swatch keeps the topbar color input in sync ---
        page.click(".booth-tab[data-tab='background']")
        page.click("#booth-swatches .swatch[data-color='#f4efe6']")
        page.wait_for_timeout(120)
        assert page.input_value("#bg-color") == "#f4efe6"
        bg_state = page.evaluate("window.studio.photoBooth.getState().background")
        assert bg_state["mode"] == "color"
        assert bg_state["color"] == "#f4efe6"
        assert page.evaluate(
            "document.getElementById('photo-backdrop').classList.contains('hidden')"
        )
        assert "Solid color background #f4efe6" in page.text_content(
            "#booth-bg-status"
        )

        # Topbar color edits in Photo Booth update the module too.
        page.evaluate(
            """() => {
                const input = document.getElementById('bg-color');
                input.value = '#cfe8dc';
                input.dispatchEvent(new Event('input', {bubbles: true}));
            }"""
        )
        assert page.evaluate(
            "window.studio.photoBooth.getState().background.color"
        ) == "#cfe8dc"

        # Uploaded image background appears behind the transparent canvas and
        # is composited into PNG captures.
        page.set_input_files("#booth-bg-image", str(pattern))
        page.wait_for_function(
            """() => {
                const b = window.studio.photoBooth.getState().background;
                return b.mode === 'image' && b.hasImage && b.name === 'booth_pattern.png';
            }""",
            timeout=5_000,
        )
        page.wait_for_timeout(120)
        bg_state = page.evaluate("window.studio.photoBooth.getState().background")
        assert bg_state["hasImage"] is True
        assert "Image background: booth_pattern.png" in page.text_content(
            "#booth-bg-status"
        )
        assert page.evaluate(
            "getComputedStyle(document.getElementById('photo-backdrop')).backgroundImage"
        ).startswith('url("blob:')
        assert page.locator("#booth-bg-remove").is_visible()
        assert page.locator("#booth-bg-use-image").is_hidden()

        # --- PNG capture: square crop, baked cover image, no viewport resize ---
        page.click(".booth-tab[data-tab='capture']")
        page.select_option("#booth-aspect", "square")
        with page.expect_download(timeout=10_000) as download_info:
            page.click("#booth-screenshot")
        download = download_info.value
        square_path = tmp_path / download.suggested_filename
        download.save_as(str(square_path))
        square_bytes = square_path.read_bytes()
        assert download.suggested_filename.startswith("photo_booth_square_")
        assert download.suggested_filename.endswith(".png")
        assert square_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        square_w, square_h = struct.unpack(">II", square_bytes[16:24])
        assert square_w == square_h and square_w >= 500
        capture_state = page.evaluate("window.studio.photoBooth.getState().capture")
        assert capture_state["preset"] == "square"
        assert capture_state["usedBackgroundImage"] is True
        assert capture_state["cropped"] is True
        assert capture_state["width"] == square_w
        assert capture_state["height"] == square_h

        # Decode the actual captured PNG and sample its corners.  With the
        # orange/green image cover-fitted, corners must not be the dark slate
        # scrim or the WebGL viewport's transparent pixels.
        composite = page.evaluate(
            """async () => {
                const cap = window.studio.photoBooth.getLastCapture();
                const img = new Image();
                img.src = cap.dataUrl;
                await img.decode();
                const canvas = document.createElement('canvas');
                canvas.width = img.naturalWidth;
                canvas.height = img.naturalHeight;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(img, 0, 0);
                const points = [
                    [8, 8],
                    [canvas.width - 9, 8],
                    [8, canvas.height - 9],
                    [canvas.width - 9, canvas.height - 9],
                ];
                return {
                    width: canvas.width,
                    height: canvas.height,
                    pixels: points.map(([x, y]) =>
                        Array.from(ctx.getImageData(x, y, 1, 1).data)
                    ),
                };
            }"""
        )
        assert composite["width"] == square_w
        assert composite["height"] == square_h
        for pixel in composite["pixels"][:2]:
            assert pixel[3] == 255
        for left, right in (
            (composite["pixels"][0], composite["pixels"][1]),
            (composite["pixels"][2], composite["pixels"][3]),
        ):
            # Left is orange (255, 140, 0), right is green (30, 180, 90).
            assert left[0] > 180 and left[1] > 70 and left[2] < 80
            assert right[1] > 120 and right[0] < 110 and right[2] < 130

        # Widescreen and portrait use offscreen central crops at full
        # resolution.  The live canvas must not be resized by any capture.
        for preset, ratio in (("widescreen", 16 / 9), ("portrait", 3 / 4)):
            page.select_option("#booth-aspect", preset)
            with page.expect_download(timeout=10_000) as download_info:
                page.click("#booth-screenshot")
            download = download_info.value
            assert download.suggested_filename.startswith(f"photo_booth_{preset}_")
            assert download.suggested_filename.endswith(".png")
            path = tmp_path / download.suggested_filename
            download.save_as(str(path))
            data = path.read_bytes()
            assert data[:8] == b"\x89PNG\r\n\x1a\n"
            width, height = struct.unpack(">II", data[16:24])
            assert abs(width / height - ratio) < 0.01
            cap = page.evaluate("window.studio.photoBooth.getState().capture")
            assert cap["preset"] == preset
            assert cap["usedBackgroundImage"] is True
            assert cap["width"] == width and cap["height"] == height

        after_canvas = page.evaluate(
            """() => {
                const c = document.getElementById('studio-canvas');
                return { cw: c.clientWidth, ch: c.clientHeight, bw: c.width, bh: c.height };
            }"""
        )
        assert after_canvas == live_canvas, "capture must not resize the live canvas"

        # Removing the uploaded image falls back to the synced solid color.
        page.click(".booth-tab[data-tab='background']")
        page.click("#booth-bg-remove")
        page.wait_for_timeout(100)
        assert page.evaluate(
            "window.studio.photoBooth.getState().background.mode"
        ) == "color"
        assert page.input_value("#bg-color") == "#cfe8dc"
        page.click("#booth-swatches .swatch[data-color='#f4efe6']")
        page.wait_for_timeout(100)

        # --- Video: visible recording indicator, WebM download, playback ---
        page.click(".booth-tab[data-tab='capture']")
        support = page.evaluate("window.studio.photoBooth.detectVideoSupport()")
        assert support["supported"] is True, support
        assert support["mimeType"].startswith("video/webm")
        assert page.locator("#booth-record").is_enabled()
        assert "15 s max" in page.get_attribute("#booth-record", "title")

        page.click("#booth-record")
        page.wait_for_function(
            "() => window.studio.photoBooth.getState().video.recording === true",
            timeout=5_000,
        )
        assert page.locator("#recording-indicator").is_visible()
        indicator_text = page.text_content("#recording-text")
        assert indicator_text.startswith("REC 0:0")
        assert indicator_text.endswith("/ 0:15")
        assert page.text_content("#booth-record") == "Stop recording"
        page.wait_for_timeout(900)

        with page.expect_download(timeout=15_000) as download_info:
            page.click("#booth-record")
        download = download_info.value
        assert download.suggested_filename.startswith("photo_booth_")
        assert download.suggested_filename.endswith(".webm")
        video_path = tmp_path / download.suggested_filename
        download.save_as(str(video_path))
        video_bytes = video_path.read_bytes()
        assert video_bytes[:4] == b"\x1aE\xdf\xa3", "expected EBML/WebM header"
        assert len(video_bytes) > 1_000

        page.wait_for_function(
            """() => {
                const v = window.studio.photoBooth.getState().video;
                return !v.recording && !v.finishing && Boolean(v.last);
            }""",
            timeout=5_000,
        )
        video_state = page.evaluate("window.studio.photoBooth.getState().video")
        assert video_state["last"]["filename"] == download.suggested_filename
        assert video_state["last"]["size"] == len(video_bytes)
        assert video_state["last"]["mimeType"].startswith("video/webm")
        assert video_state["last"]["durationSeconds"] > 0.5
        assert video_state["last"]["durationSeconds"] <= 15
        assert video_state["last"]["width"] == live_canvas["bw"]
        assert video_state["last"]["height"] == live_canvas["bh"]
        assert page.locator("#recording-indicator").is_visible() is False
        assert page.text_content("#booth-record") == "Start recording"
        assert "Video saved:" in page.text_content("#booth-video-status")
        assert "Video saved (" in page.text_content("#status")

        playback = page.evaluate(
            """async () => {
                const rec = window.studio.photoBooth.getLastRecording();
                if (!rec) return {error: 'no recording'};
                const video = document.createElement('video');
                video.muted = true;
                video.playsInline = true;
                video.preload = 'auto';
                video.src = rec.url;
                const metadata = await new Promise((resolve) => {
                    video.addEventListener(
                        'loadedmetadata',
                        () => resolve({ok: true, error: ''}),
                        {once: true},
                    );
                    video.addEventListener(
                        'error',
                        () => resolve({
                            ok: false,
                            error: video.error?.message || 'video error',
                        }),
                        {once: true},
                    );
                    setTimeout(() => resolve({ok: false, error: 'timeout'}), 5000);
                });
                if (!metadata.ok) return {error: metadata.error};
                await new Promise((resolve) => {
                    video.addEventListener('seeked', resolve, {once: true});
                    try {
                        video.currentTime = 0.35;
                    } catch (err) {
                        resolve();
                    }
                    setTimeout(resolve, 1500);
                });
                await new Promise((resolve) =>
                    requestAnimationFrame(() => requestAnimationFrame(resolve))
                );
                const canvas = document.createElement('canvas');
                canvas.width = video.videoWidth;
                canvas.height = video.videoHeight;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(video, 0, 0);
                const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                let bright = 0;
                for (let i = 0; i < data.length; i += 4) {
                    if (data[i] + data[i + 1] + data[i + 2] > 180) bright += 1;
                }
                return {
                    error: '',
                    width: video.videoWidth,
                    height: video.videoHeight,
                    readyState: video.readyState,
                    brightRatio: bright / (data.length / 4),
                    duration: Number.isFinite(video.duration) ? video.duration : null,
                };
            }"""
        )
        assert playback["error"] == "", playback
        assert playback["width"] == live_canvas["bw"]
        assert playback["height"] == live_canvas["bh"]
        assert playback["readyState"] >= 2
        assert playback["brightRatio"] > 0.3  # cream solid background decoded

        assert page_errors == []
        assert console_errors == []
        browser.close()


def test_photo_booth_restores_studio_snapshot_and_reload_invalidates(studio, tmp_path):
    pattern = tmp_path / "restore_pattern.png"
    _write_split_png(pattern)
    think = json.loads((ROOT / "assets" / "poses" / "think.json").read_text("utf-8"))
    wave = json.loads((ROOT / "assets" / "poses" / "wave.json").read_text("utf-8"))

    with sync_playwright() as p:
        browser = _launch(p)
        context = browser.new_context(
            viewport={"width": 1400, "height": 900},
            accept_downloads=True,
        )
        page = context.new_page()
        page_errors, console_errors = _collect_errors(page)
        page.goto(studio.url, wait_until="load", timeout=30_000)
        page.wait_for_function(
            "() => Boolean(window.studio?.photoBooth && window.studio.getState().model)",
            timeout=60_000,
        )
        page.wait_for_timeout(350)

        # Establish a distinctive Studio session: posed/timeline content,
        # playhead, selected bone, cream background and an orbited camera.
        page.evaluate("doc => window.studio.applyPose(doc)", think)
        page.evaluate("doc => window.studio.applyTimeline(doc)", wave)
        page.evaluate("() => window.studio.setPlayhead(0.45)")
        page.evaluate("() => window.studio.selectBone('head')")
        page.evaluate(
            """() => {
                const input = document.getElementById('bg-color');
                input.value = '#f4efe6';
                input.dispatchEvent(new Event('input', {bubbles: true}));
            }"""
        )
        box = page.locator("#studio-canvas").bounding_box()
        assert box is not None
        sx = box["x"] + box["width"] * 0.9
        sy = box["y"] + box["height"] * 0.15
        page.mouse.move(sx, sy)
        page.mouse.down()
        page.mouse.move(sx - 75, sy + 28, steps=6)
        page.mouse.up()

        # Sample the camera and enter Photo Booth in the same synchronous JS
        # turn, while OrbitControls still has damping momentum.  This proves the
        # snapshot freezes exactly that frame and the restored camera does not
        # keep drifting after returning to Studio.
        before = page.evaluate(
            """() => {
                const result = {
                    pose: window.studio.getPose(),
                    timeline: window.studio.getTimeline(),
                    camera: window.studio.getCameraState(),
                    scrub: Number(document.getElementById('tl-scrub').value),
                    bone: document.getElementById('selected-bone').textContent.trim(),
                    expression: window.studio.getExpressionWeight('happy'),
                    model_id: window.studio.getState().modelId,
                    timeline_name: document.getElementById('tl-name').value,
                };
                document.getElementById('mode-photo-booth').click();
                return result;
            }"""
        )
        assert before["bone"] == "head"
        assert before["timeline"]["name"] == "Wave hello"

        # Enter Photo Booth, dirty every shared layer, then return to Studio.
        page.wait_for_function(
            """() => window.studio.photoBooth.isActive()
                && window.studio.getState().mode === 'photo-booth'""",
            timeout=5_000,
        )
        page.wait_for_timeout(300)
        assert page.evaluate("window.studio.getPose().joints") == {}
        assert page.text_content("#selected-bone").strip() == "None"

        page.click(".booth-tab[data-tab='pose']")
        page.click("#booth-gesture-list [data-gesture='wave']")
        page.wait_for_function(
            "() => window.studio.photoBooth.getState().gesture === 'wave'",
            timeout=5_000,
        )
        page.click(".booth-tab[data-tab='mood']")
        page.click("#booth-mood-list [data-mood='joyful']")
        page.wait_for_function(
            """() => {
                const m = window.studio.photoBooth.getState().mood;
                return m.name === 'joyful' && m.pending === '';
            }""",
            timeout=10_000,
        )
        page.click(".booth-tab[data-tab='background']")
        page.set_input_files("#booth-bg-image", str(pattern))
        page.wait_for_function(
            """() => {
                const b = window.studio.photoBooth.getState().background;
                return b.mode === 'image' && b.hasImage;
            }""",
            timeout=5_000,
        )
        page.click(".booth-tab[data-tab='camera']")
        page.click("#booth-view-buttons [data-view='face']")
        page.wait_for_timeout(450)

        page.click("#mode-studio")
        page.wait_for_function(
            """() => !window.studio.photoBooth.isActive()
                && window.studio.getState().mode === 'studio'""",
            timeout=5_000,
        )
        page.wait_for_timeout(350)

        assert page.evaluate("window.studio.getPose()") == before["pose"]
        assert page.evaluate("window.studio.getTimeline()") == before["timeline"]
        assert page.input_value("#tl-name") == before["timeline_name"]
        assert _approx(float(page.input_value("#tl-scrub")), before["scrub"], 1e-3)
        assert page.text_content("#selected-bone").strip() == before["bone"]
        after_camera = page.evaluate("window.studio.getCameraState()")
        assert _distance(
            after_camera["position"], before["camera"]["position"]
        ) <= 1e-3
        assert _distance(
            after_camera["quaternion"], before["camera"]["quaternion"]
        ) <= 1e-3
        assert _distance(
            after_camera["target"], before["camera"]["target"]
        ) <= 1e-3
        assert after_camera["fov"] == before["camera"]["fov"]
        assert after_camera["orbitEnabled"] is True
        assert page.evaluate(
            "window.studio.getExpressionWeight('happy')"
        ) == pytest.approx(before["expression"], abs=1e-6)
        assert page.evaluate(
            "document.getElementById('photo-backdrop').classList.contains('hidden')"
        )
        assert page.evaluate(
            "getComputedStyle(document.getElementById('left-panel')).display"
        ) != "none"

        # The top-left pixel proves the Studio scene background returned to
        # cream, not the transparent Photo Booth canvas/backdrop.
        corner = page.evaluate(
            """async () => {
                const img = new Image();
                img.src = window.studio.captureDataURL();
                await img.decode();
                const c = document.createElement('canvas');
                c.width = img.naturalWidth;
                c.height = img.naturalHeight;
                const ctx = c.getContext('2d');
                ctx.drawImage(img, 0, 0);
                return Array.from(ctx.getImageData(3, 3, 1, 1).data);
            }"""
        )
        assert abs(corner[0] - 244) <= 8
        assert abs(corner[1] - 239) <= 8
        assert abs(corner[2] - 230) <= 8
        assert corner[3] == 255

        # Snapshot also restores whether Studio was playing.
        page.evaluate("window.studio.play()")
        page.wait_for_timeout(180)
        assert page.evaluate("window.studio.getState().playing") is True
        page.click("#mode-photo-booth")
        page.wait_for_function("() => window.studio.photoBooth.isActive()", timeout=5_000)
        page.wait_for_timeout(160)
        page.click("#mode-studio")
        page.wait_for_function(
            "() => !window.studio.photoBooth.isActive()", timeout=5_000
        )
        page.wait_for_timeout(120)
        assert page.evaluate("window.studio.getState().playing") is True
        assert page.text_content("#tl-play") == "Pause"
        page.evaluate("window.studio.pause()")

        # Loading a small validated VRM while in Photo Booth exercises the
        # shared upload path, invalidates the saved Studio snapshot and applies
        # the Photo Booth model-load hooks.
        page.click("#mode-photo-booth")
        page.wait_for_function("() => window.studio.photoBooth.isActive()", timeout=5_000)
        page.wait_for_timeout(250)
        old_model_id = page.evaluate("window.studio.getState().modelId")
        page.set_input_files(
            "#vrm-file", str(ROOT / "tests" / "fixtures" / "synthetic_vrm1_reduced.vrm")
        )
        page.wait_for_function(
            """oldId => {
                const s = window.studio.getState();
                return s.model && s.modelId > oldId;
            }""",
            arg=old_model_id,
            timeout=30_000,
        )
        page.wait_for_timeout(450)
        assert page.evaluate("window.studio.photoBooth.isActive()") is True
        assert page.evaluate("window.studio.getState().mode") == "photo-booth"
        assert "loaded in Photo Booth" in page.text_content("#status")
        assert page.evaluate("window.studio.photoBooth.getState().frame") is not None
        assert page.evaluate("window.studio.photoBooth.getState().gesture") == ""
        assert page.evaluate("window.studio.photoBooth.getState().mood.name") == "idle"

        page.click("#mode-studio")
        page.wait_for_function(
            """() => !window.studio.photoBooth.isActive()
                && window.studio.getState().mode === 'studio'""",
            timeout=5_000,
        )
        page.wait_for_timeout(250)
        assert page.evaluate("window.studio.getPose().joints") == {}
        assert page.evaluate("window.studio.getTimeline().name") == "Photo Booth rest"
        assert page.text_content("#selected-bone").strip() == "None"
        reloaded_camera = page.evaluate("window.studio.getCameraState()")
        assert _distance(
            reloaded_camera["position"], before["camera"]["position"]
        ) > 0.01
        assert page.evaluate(
            "document.getElementById('photo-backdrop').classList.contains('hidden')"
        )

        assert page_errors == []
        assert console_errors == []
        browser.close()


def test_photo_booth_disables_video_when_capture_apis_missing(studio):
    with sync_playwright() as p:
        browser = _launch(p)
        cases = [
            (
                "MediaRecorder",
                "Object.defineProperty(window, 'MediaRecorder', "
                "{value: undefined, configurable: true, writable: true});",
                "MediaRecorder is not available",
            ),
            (
                "canvas.captureStream",
                "Object.defineProperty(HTMLCanvasElement.prototype, "
                "'captureStream', {value: undefined, configurable: true, writable: true});",
                "canvas.captureStream() is not available",
            ),
        ]
        for label, init_script, reason in cases:
            context = browser.new_context(viewport={"width": 1200, "height": 800})
            page = context.new_page()
            page.add_init_script(init_script)
            page_errors, console_errors = _collect_errors(page)
            page.goto(
                studio.url_for("photo-booth"), wait_until="load", timeout=30_000
            )
            page.wait_for_function(
                "() => Boolean(window.studio?.photoBooth)", timeout=30_000
            )
            page.wait_for_timeout(150)
            assert page.locator("#booth-record").is_disabled(), label
            assert page.text_content("#booth-record") == "Video unavailable"
            title = page.get_attribute("#booth-record", "title") or ""
            assert reason in title, (label, title)
            status = page.text_content("#booth-video-status") or ""
            assert "Video disabled:" in status and reason in status, (label, status)
            assert "warn" in (page.get_attribute("#booth-video-status", "class") or "")
            support = page.evaluate("window.studio.photoBooth.detectVideoSupport()")
            assert support["supported"] is False
            assert reason in support["reason"]
            assert support["mimeType"] == ""
            assert page_errors == []
            assert console_errors == []
            context.close()
        browser.close()


@pytest.mark.skipif(
    os.environ.get("EVELYN_PHOTO_BOOTH_HEADED") != "1",
    reason="set EVELYN_PHOTO_BOOTH_HEADED=1 to run the headed 15 s WebM check",
)
def test_photo_booth_headed_recording_hard_cap_and_playback_quality(studio, tmp_path):
    with sync_playwright() as p:
        browser = _launch(p, headless=False)
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            accept_downloads=True,
        )
        page = context.new_page()
        page_errors, console_errors = _collect_errors(page)
        page.goto(studio.url_for("photo-booth"), wait_until="load", timeout=30_000)
        _wait_photo_ready(page)
        page.wait_for_timeout(500)
        page.click(".booth-tab[data-tab='capture']")

        with page.expect_download(timeout=25_000) as download_info:
            page.click("#booth-record")
            page.wait_for_function(
                "() => window.studio.photoBooth.getState().video.recording === true",
                timeout=5_000,
            )
            page.wait_for_timeout(1_500)
            assert page.locator("#recording-indicator").is_visible()
            text = page.text_content("#recording-text")
            assert text.startswith("REC 0:0") and text.endswith("/ 0:15")
            assert page.text_content("#booth-record") == "Stop recording"
            page.screenshot(path=str(tmp_path / "photo_booth_headed_recording.png"))
            # Do not press Stop: wait for the hard 15 second cap to finalize.

        download = download_info.value
        video_path = tmp_path / download.suggested_filename
        download.save_as(str(video_path))
        raw = video_path.read_bytes()
        assert raw[:4] == b"\x1aE\xdf\xa3"
        assert len(raw) > 5_000

        page.wait_for_function(
            """() => {
                const v = window.studio.photoBooth.getState().video;
                return !v.recording && !v.finishing && Boolean(v.last);
            }""",
            timeout=5_000,
        )
        video_state = page.evaluate("window.studio.photoBooth.getState().video")
        last = video_state["last"]
        assert last["filename"] == download.suggested_filename
        assert last["size"] == len(raw)
        assert last["reason"] == "15 second limit reached"
        assert 14.5 <= last["durationSeconds"] <= 15.0
        assert page.text_content("#booth-record") == "Start recording"
        assert page.locator("#recording-indicator").is_visible() is False
        assert "15 second limit reached" in page.text_content("#booth-video-status")

        playback = page.evaluate(
            """async () => {
                const rec = window.studio.photoBooth.getLastRecording();
                const video = document.createElement('video');
                video.muted = true;
                video.playsInline = true;
                video.preload = 'auto';
                video.src = rec.url;
                const metadata = await new Promise((resolve) => {
                    video.addEventListener(
                        'loadedmetadata',
                        () => resolve({ok: true, error: ''}),
                        {once: true},
                    );
                    video.addEventListener(
                        'error',
                        () => resolve({
                            ok: false,
                            error: video.error?.message || 'video error',
                        }),
                        {once: true},
                    );
                    setTimeout(() => resolve({ok: false, error: 'timeout'}), 5000);
                });
                if (!metadata.ok) return {error: metadata.error};
                await new Promise((resolve) => {
                    video.addEventListener('seeked', resolve, {once: true});
                    try {
                        video.currentTime = 2.0;
                    } catch (err) {
                        resolve();
                    }
                    setTimeout(resolve, 2000);
                });
                await new Promise((resolve) =>
                    requestAnimationFrame(() => requestAnimationFrame(resolve))
                );
                const canvas = document.createElement('canvas');
                canvas.width = video.videoWidth;
                canvas.height = video.videoHeight;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(video, 0, 0);
                const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                let bright = 0;
                let modelPixels = 0;
                for (let i = 0; i < data.length; i += 4) {
                    const lum = data[i] + data[i + 1] + data[i + 2];
                    if (lum > 180) bright += 1;
                    // Background is slate #1b2030 (sum=102); anything clearly
                    // different is the rendered model / floor-free subject.
                    if (Math.abs(lum - 102) > 40) modelPixels += 1;
                }
                return {
                    error: '',
                    width: video.videoWidth,
                    height: video.videoHeight,
                    readyState: video.readyState,
                    duration: Number.isFinite(video.duration) ? video.duration : null,
                    brightRatio: bright / (data.length / 4),
                    modelRatio: modelPixels / (data.length / 4),
                };
            }"""
        )
        assert playback["error"] == "", playback
        assert playback["width"] == last["width"]
        assert playback["height"] == last["height"]
        assert playback["readyState"] >= 2
        assert playback["modelRatio"] > 0.02, playback
        assert page_errors == []
        assert console_errors == []
        browser.close()
