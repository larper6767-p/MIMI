"""Step 16i: capture every mood while speaking into one labelled grid.

Writes ``READMES/step16i/moods_speaking.png``: 11 tiles (idle + the ten moods),
each with the face-safe mood weights and a lip-sync ``aa`` of 0.4.  Requires
MIMI2.vrm, Playwright, Chromium, and Pillow.
"""

from __future__ import annotations

import http.server
import io
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_moods import face_safe_weights, load_vrm_moods  # noqa: E402

MODEL = ROOT / "characters" / "MIMI2.vrm"
OUT = ROOT / "READMES" / "step16i" / "moods_speaking.png"
SIZE = 360
COLUMNS = 4


class _Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass


def main() -> int:
    from PIL import Image, ImageDraw
    from playwright.sync_api import sync_playwright

    moods = load_vrm_moods()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    tiles: list[tuple[str, Image.Image]] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": SIZE, "height": SIZE})
            page.goto(f"{base}/web/vrm/index.html", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.handleCommand === 'function'"
            )
            page.evaluate(
                """([path, url]) => window.handleCommand(JSON.stringify({
                  type: 'load_model', path, url,
                }))""",
                [str(MODEL), f"{base}/characters/MIMI2.vrm"],
            )
            page.wait_for_function(
                "() => window.vrm && window.vrm.scene"
                " && window.vrm.scene.parent && window.vrmLoadedGeneration >= 1",
                timeout=60000,
            )
            page.evaluate(
                "() => window.handleCommand(JSON.stringify("
                "{type:'set_intents', pose:{auto_blink:false}}))"
            )
            page.evaluate(
                "() => window.handleCommand(JSON.stringify("
                "{type:'view_preset', name:'face'}))"
            )
            page.wait_for_timeout(600)
            conflicts = page.evaluate("() => window.vrmExpressionConflicts()")
            for mood in moods.mood_names():
                weights = face_safe_weights(
                    moods.spec(mood),
                    conflicts,
                    speaking=True,
                    eye_open_floor=moods.eye_open_floor,
                    speaking_mouth_budget=moods.speaking_mouth_budget,
                    idle_mouth_budget=moods.idle_mouth_budget,
                )
                page.evaluate(
                    "(weights) => window.vrmApplyFace(weights)",
                    {**weights, "aa": 0.4, "blink": 0.0},
                )
                page.wait_for_timeout(120)
                png = page.locator("#vrm-canvas").screenshot()
                tiles.append((mood, Image.open(io.BytesIO(png)).convert("RGBA")))
            browser.close()
    finally:
        server.shutdown()

    rows = (len(tiles) + COLUMNS - 1) // COLUMNS
    label_h = 22
    grid = Image.new(
        "RGBA", (COLUMNS * SIZE, rows * (SIZE + label_h)), (24, 20, 40, 255)
    )
    draw = ImageDraw.Draw(grid)
    for index, (name, tile) in enumerate(tiles):
        x = (index % COLUMNS) * SIZE
        y = (index // COLUMNS) * (SIZE + label_h)
        grid.alpha_composite(tile, (x, y + label_h))
        draw.text((x + 8, y + 4), name, fill=(240, 235, 255, 255))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    grid.convert("RGB").save(OUT)
    print(f"wrote {OUT} ({grid.width}x{grid.height})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
