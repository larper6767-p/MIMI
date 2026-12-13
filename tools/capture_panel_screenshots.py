"""Capture every Step 18a panel tab in light and dark themes.

Run from the repository root:

    .\\.venv\\Scripts\\python.exe tools\\capture_panel_screenshots.py

Requires Playwright's Chromium (``python -m playwright install chromium``).
The script is read-only: it starts the local panel server with the real bridge
and never applies a setting.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gui.panel_bridge import PanelBridge  # noqa: E402
from gui.panel_server import PanelServer  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - dev-only helper
        print(f"Playwright is unavailable: {exc}")
        return 2

    out_dir = ROOT / "READMES" / "step18a"
    out_dir.mkdir(parents=True, exist_ok=True)
    groups = [
        ("home", "Home"),
        ("avatar", "Avatar"),
        ("face", "Face"),
        ("voice", "Voice"),
        ("behaviour", "Behaviour"),
        ("brain", "Brain"),
        ("calibration", "Calibration"),
        ("system", "System"),
        ("studio", "Studio"),
    ]

    server = PanelServer(ROOT, PanelBridge(ROOT)).start()
    try:
        with sync_playwright() as play:
            browser = play.chromium.launch()
            page = browser.new_page(viewport={"width": 1240, "height": 980})
            page.goto(server.url, wait_until="networkidle")
            page.wait_for_selector("#nav button")
            page.add_style_tag(
                content=(
                    ".sidebar { position: static !important; height: auto !important;"
                    " min-height: 100vh; }"
                )
            )
            for theme in ("light", "dark"):
                page.locator(f'[data-theme-set="{theme}"]').click()
                for group, title in groups:
                    page.locator(f'#nav button[data-go="{group}"]').click()
                    page.wait_for_function(
                        "(title) => document.querySelector('#page-title').textContent === title",
                        arg=title,
                    )
                    page.wait_for_timeout(120)
                    target = out_dir / f"{group}-{theme}.png"
                    page.screenshot(path=str(target), full_page=True)
                    print(target.relative_to(ROOT))
            browser.close()
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
