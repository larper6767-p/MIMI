"""Step 12c slow test: orbit the VRM camera and capture four yaw views.

Set ``VRM_SCREENSHOT_DIR`` to save the artifacts used in the PR; otherwise they
go to pytest's temporary directory.  Skipped when MIMI2.vrm, Playwright, or its
Chromium browser is unavailable.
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

_MIMI2 = ROOT / "characters" / "MIMI2.vrm"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not _MIMI2.exists(), reason="MIMI2.vrm not present"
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


def test_four_yaw_views_render_distinct_images(tmp_path: Path) -> None:
    out_dir = Path(os.environ.get("VRM_SCREENSHOT_DIR", tmp_path))
    out_dir.mkdir(parents=True, exist_ok=True)
    server, base = _serve()
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - optional browser install
                pytest.skip(f"Chromium unavailable: {exc}")
            page = browser.new_page(viewport={"width": 500, "height": 700})
            page.goto(
                f"{base}/web/vrm/index.html", wait_until="domcontentloaded"
            )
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
            # A neutral background makes the saved PNGs readable while the
            # model itself stays transparent.
            page.evaluate("document.body.style.background = '#20232b'")
            page.wait_for_timeout(250)

            default_png = page.screenshot()
            (out_dir / "view_default.png").write_bytes(default_png)

            images: list[bytes] = []
            bounds: list[dict] = []
            for yaw in (0, 90, 180, 270):
                page.evaluate(
                    """yaw => window.handleCommand(
                        JSON.stringify({type:'set_view',yaw,pitch:3,zoom:1})
                    )""",
                    yaw,
                )
                page.wait_for_timeout(250)
                png = page.screenshot()
                (out_dir / f"view_yaw_{yaw:03d}.png").write_bytes(png)
                images.append(png)
                bounds.append(page.evaluate("window.vrmModelScreenBounds()"))

            assert len(set(images)) == 4
            assert default_png not in images
            box_keys = {
                (round(float(b["x"]), 1), round(float(b["width"]), 1))
                for b in bounds
                if b
            }
            assert len(box_keys) > 1
            browser.close()
    finally:
        server.shutdown()
