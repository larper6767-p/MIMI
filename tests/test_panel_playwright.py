"""Step 18a: browser smoke test for every tab, a slider and the secret field.

The test uses Playwright's bundled Chromium against the real local panel server.
It is marked ``slow`` and skips cleanly when the browser is not installed.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gui.panel_bridge import PanelBridge  # noqa: E402
from gui.panel_server import PanelServer  # noqa: E402


def _make_root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "state").mkdir()
    shutil.copy2(
        ROOT / "config" / "avatar.example.json",
        tmp_path / "config" / "avatar.json",
    )
    (tmp_path / "config" / "personality.json").write_text(
        json.dumps(
            {
                "name": "Test",
                "voice_id": "seedvoice",
                "tts_model": "s2.1-pro-free",
                "voice_speed": 1.0,
                "summarize_after": 20,
                "proactive_enabled": True,
                "proactive_idle_minutes": 10,
                "proactive_generate": True,
                "proactive_min_interval_minutes": 20,
                "proactive_daily_cap": 20,
                "proactive_quiet_start_hour": 23,
                "proactive_quiet_end_hour": 8,
                "proactive_dnd": False,
                "auto_extract_facts": True,
                "max_memory_facts": 50,
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "state" / "pet_state.json").write_text(
        json.dumps(
            {
                "face_size": 400,
                "volume": 0.7,
                "muted": False,
                "liveliness": 0.7,
                "behavior_director": True,
                "idle_enabled": True,
            }
        ),
        encoding="utf-8",
    )
    return tmp_path


def _status() -> dict:
    return {
        "cards": [
            {"id": "voice", "label": "Voice", "value": "configured", "status": "ok"},
            {"id": "brain", "label": "LLM", "value": "Test", "status": "ok"},
            {"id": "mic", "label": "Microphone", "value": "Default", "status": "ok"},
            {"id": "renderer", "label": "Renderer", "value": "vrm · 30 fps", "status": "ok"},
            {"id": "model", "label": "Model", "value": "Test", "status": "ok"},
            {"id": "fps", "label": "Frame rate target", "value": "30 fps", "status": "ok"},
        ],
        "doctor": [
            {"name": "voice id", "status": "ok", "detail": "configured", "required": True},
        ],
        "memory": {"facts": 2, "summaries": 1, "episodes": 1, "closeness": 12},
        "brain": {"status": "ok", "provider": "Test"},
        "app": {
            "renderer": "vrm",
            "fps": 30,
            "model": {
                "title": "Test",
                "licence": {},
                "calibration": {},
                "expression_tags": {},
            },
            "version": "test",
            "python": "3",
        },
        "licence": {},
        "calibration": {},
        "expression_tags": {},
    }


@pytest.mark.slow
def test_panel_all_tabs_slider_and_secret_in_a_real_browser(tmp_path, monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    # Saving a secret updates os.environ; monkeypatch restores it afterwards so
    # later tests do not inherit this session's voice id.
    monkeypatch.delenv("FISH_VOICE_ID", raising=False)
    root = _make_root(tmp_path)
    seen: dict[str, object] = {}
    bridge = PanelBridge(
        root,
        callbacks={"behaviour.liveliness": lambda v: seen.__setitem__("liveliness", v)},
        status_provider=_status,
    )
    server = PanelServer(ROOT, bridge, token="playwright-token").start()
    try:
        with sync_api.sync_playwright() as play:
            try:
                browser = play.chromium.launch()
            except Exception as exc:  # browser download not present
                pytest.skip(f"Playwright Chromium is unavailable: {exc}")
            page = browser.new_page(viewport={"width": 1240, "height": 900})

            errors: list[str] = []
            page.on(
                "console",
                lambda message: errors.append(message.text)
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: errors.append(str(error)))

            page.goto(server.url, wait_until="networkidle")
            page.wait_for_selector("#nav button")

            expected = [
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
            assert page.locator("#nav button").count() == len(expected)
            for group, title in expected:
                page.locator(f'#nav button[data-go="{group}"]').click()
                page.wait_for_function(
                    "(title) => document.querySelector('#page-title').textContent === title",
                    arg=title,
                )
                assert page.locator("#content .card, #content .placeholder").count() > 0

            page.locator('#nav button[data-go="behaviour"]').click()
            slider = page.locator('[data-slider="behaviour.liveliness"]')
            slider.evaluate(
                """el => {
                    el.value = '0.2';
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }"""
            )
            page.wait_for_function(
                "() => document.querySelector('#toast').textContent.includes('Applied')"
            )
            assert seen["liveliness"] == 0.2
            page.wait_for_timeout(100)

            page.on("dialog", lambda dialog: dialog.accept())
            page.locator("#reset-tab").click()
            page.wait_for_function(
                "() => document.querySelector('#toast').textContent.includes('Reset')"
            )
            assert seen["liveliness"] == 0.7
            page.wait_for_timeout(100)

            page.locator('[data-theme-set="dark"]').click()
            assert page.evaluate("document.documentElement.dataset.theme") == "dark"

            page.locator('#nav button[data-go="voice"]').click()
            secret_input = page.locator('[data-secret="voice.voice_id"]')
            secret_input.fill("not a voice id")
            page.locator('[data-secret-save="voice.voice_id"]').click()
            page.wait_for_function(
                "() => document.querySelector('#toast').textContent.includes('invalid voice id')"
            )
            assert secret_input.input_value() == "not a voice id"

            secret_input.fill("playwright-secret")
            page.locator('[data-secret-save="voice.voice_id"]').click()
            page.wait_for_function(
                "() => {"
                "  const node = document.querySelector('.secret-note');"
                "  return Boolean(node && node.textContent.includes('stored in .env'));"
                "}"
            )
            public_state = page.evaluate(
                """async () => {
                    const token = document.querySelector('meta[name="panel-token"]').content;
                    const response = await fetch('/api/state', {
                        headers: { 'X-Panel-Token': token }
                    });
                    return await response.text();
                }"""
            )
            assert "playwright-secret" not in public_state
            assert "FISH_VOICE_ID=playwright-secret" in (
                root / ".env"
            ).read_text(encoding="utf-8")

            # The invalid secret above deliberately produced one 400 response.
            unexpected = [error for error in errors if "400 (Bad Request)" not in error]
            assert unexpected == []
            page.wait_for_timeout(150)
            browser.close()
    finally:
        server.stop()
