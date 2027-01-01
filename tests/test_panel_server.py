"""Step 18a: local panel server token/origin/static-file tests."""

from __future__ import annotations

import json
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gui.panel_bridge import PanelBridge  # noqa: E402
from gui.panel_server import PanelServer  # noqa: E402

TOKEN = "test-panel-token"


def _make_root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "state").mkdir()
    shutil.copy2(
        ROOT / "config" / "avatar.example.json",
        tmp_path / "config" / "avatar.json",
    )
    personality = {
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
    (tmp_path / "config" / "personality.json").write_text(
        json.dumps(personality), encoding="utf-8"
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


def _request(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    body: bytes | None = None,
):
    request = urllib.request.Request(
        url,
        headers=headers or {},
        method=method,
        data=body,
    )
    try:
        return urllib.request.urlopen(request, timeout=8)
    except urllib.error.HTTPError as exc:
        return exc


@pytest.fixture()
def panel(tmp_path):
    root = _make_root(tmp_path)
    seen: dict[str, object] = {}
    bridge = PanelBridge(
        root,
        callbacks={"behaviour.liveliness": lambda v: seen.__setitem__("liveliness", v)},
        status_provider=lambda: {
            "cards": [],
            "doctor": [],
            "memory": {},
            "brain": {},
            "app": {"model": {"title": "Test"}},
            "licence": {},
            "calibration": {},
            "expression_tags": {},
        },
    )
    server = PanelServer(ROOT, bridge, token=TOKEN).start()
    try:
        yield server, seen, root
    finally:
        server.stop()


def _headers(server, *, token: str = TOKEN, origin: str | None = None):
    headers = {"X-Panel-Token": token} if token is not None else {}
    if origin is not None:
        headers["Origin"] = origin
    return headers


def test_index_injects_the_session_token_without_leaking_the_placeholder(panel):
    server, _seen, _root = panel

    response = _request(server.url)

    assert response.status == 200
    body = response.read().decode("utf-8")
    assert f'name="panel-token" content="{TOKEN}"' in body
    assert "__PANEL_TOKEN__" not in body
    assert "panel.js" in body


def test_api_requires_the_token(panel):
    server, _seen, _root = panel

    response = _request(server.url + "api/state", headers={})

    assert response.status == 401
    assert json.loads(response.read())["error"] == "bad token"


def test_api_rejects_a_foreign_origin_even_with_a_valid_token(panel):
    server, _seen, _root = panel

    response = _request(
        server.url + "api/state",
        headers=_headers(server, origin="http://evil.example"),
    )

    assert response.status == 403
    assert json.loads(response.read())["error"] == "bad origin"


def test_api_accepts_the_same_origin_and_returns_state(panel):
    server, _seen, _root = panel

    response = _request(
        server.url + "api/state",
        headers=_headers(server, origin=f"http://127.0.0.1:{server.port}"),
    )

    assert response.status == 200
    payload = json.loads(response.read())
    assert payload["ok"] is True
    assert len(payload["settings"]) == 85


def test_apply_and_undo_round_trip_through_the_http_api(panel):
    server, seen, root = panel
    origin = f"http://127.0.0.1:{server.port}"

    response = _request(
        server.url + "api/apply",
        method="POST",
        headers={**_headers(server, origin=origin), "Content-Type": "application/json"},
        body=json.dumps({"id": "behaviour.liveliness", "value": 0.25}).encode(),
    )

    assert response.status == 200
    assert json.loads(response.read())["applied"] is True
    assert seen["liveliness"] == 0.25
    state_file = json.loads((root / "state" / "pet_state.json").read_text(encoding="utf-8"))
    assert state_file["liveliness"] == 0.25

    response = _request(
        server.url + "api/undo",
        method="POST",
        headers={**_headers(server, origin=origin), "Content-Type": "application/json"},
        body=b"{}",
    )
    assert response.status == 200
    assert seen["liveliness"] == 0.7


def test_per_tab_reset_endpoint_restores_defaults(panel):
    server, seen, _root = panel
    origin = f"http://127.0.0.1:{server.port}"

    _request(
        server.url + "api/apply",
        method="POST",
        headers={**_headers(server, origin=origin), "Content-Type": "application/json"},
        body=json.dumps({"id": "behaviour.liveliness", "value": 0.2}).encode(),
    )
    response = _request(
        server.url + "api/reset_group",
        method="POST",
        headers={**_headers(server, origin=origin), "Content-Type": "application/json"},
        body=json.dumps({"group": "behaviour"}).encode(),
    )

    assert response.status == 200
    payload = json.loads(response.read())
    assert "behaviour.liveliness" in payload["changed"]
    assert seen["liveliness"] == 0.7


def test_secret_is_written_but_never_returned_by_the_api(panel):
    server, _seen, root = panel
    origin = f"http://127.0.0.1:{server.port}"

    response = _request(
        server.url + "api/apply",
        method="POST",
        headers={**_headers(server, origin=origin), "Content-Type": "application/json"},
        body=json.dumps({"id": "voice.voice_id", "value": "hidden-secret-123"}).encode(),
    )
    assert response.status == 200
    assert json.loads(response.read())["value"] == ""
    assert "FISH_VOICE_ID=hidden-secret-123" in (root / ".env").read_text(encoding="utf-8")

    response = _request(server.url + "api/state", headers=_headers(server))
    body = response.read().decode("utf-8")
    assert response.status == 200
    assert "hidden-secret-123" not in body


def test_static_panel_files_are_served_and_path_traversal_is_blocked(panel):
    server, _seen, _root = panel

    response = _request(server.url + "panel.js")
    assert response.status == 200
    assert "javascript" in (response.headers.get("Content-Type") or "")
    assert "panel-token" in response.read().decode("utf-8")

    response = _request(server.url + "fonts/../../config/settings_schema.json")
    assert response.status in (403, 404)
    assert b'"settings"' not in response.read()


def test_unknown_api_routes_and_oversized_bodies_fail_safely(panel):
    server, _seen, _root = panel
    origin = f"http://127.0.0.1:{server.port}"

    response = _request(server.url + "api/nope", headers=_headers(server, origin=origin))
    assert response.status == 404

    response = _request(
        server.url + "api/apply",
        method="POST",
        headers={**_headers(server, origin=origin), "Content-Type": "application/json"},
        body=b"{" + b"x" * (70 * 1024) + b"}",
    )
    assert response.status == 400


def test_model_preview_requires_authentication_and_known_entry(panel):
    server, _, _ = panel
    url = server.url.split("?")[0].rstrip("/") + "/api/library/preview/" + "0" * 40
    assert _request(url).status in {401, 403}
    assert _request(url, headers=_headers(server)).status == 404
