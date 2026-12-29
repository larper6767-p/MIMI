"""Step 22 Photo Booth catalog/mood API and launch-path tests.

The catalog and mood endpoint are tested against the real project data so the
test fails if the Studio endpoint drifts from the main app's face-safe mood
mapping path.  Launch tests exercise the URL mode helper, open_studio(), the
tools/studio.py flag and the tray callback without starting a visible browser.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar import studio_server  # noqa: E402
from avatar.studio_server import StudioServer  # noqa: E402
from avatar.vrm_map import load_vrm_map  # noqa: E402
from avatar.vrm_moods import face_safe_weights, load_vrm_moods  # noqa: E402


@pytest.fixture(scope="module")
def photo_server():
    server = StudioServer(ROOT).start()
    try:
        yield server
    finally:
        server.stop()


def _origin(server: StudioServer) -> str:
    return server.url.split("/web/studio/", 1)[0]


def _get_json(server: StudioServer, path: str) -> dict:
    with urllib.request.urlopen(_origin(server) + path, timeout=10) as response:
        assert response.status == 200
        return json.load(response)


def _post_json(server: StudioServer, path: str, payload: object) -> tuple[int, dict]:
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        _origin(server) + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_url_for_modes_and_photo_booth_static_assets(photo_server):
    base = photo_server.url
    assert base.endswith("/web/studio/index.html")
    assert "?" not in base
    assert photo_server.url_for() == base
    assert photo_server.url_for("studio") == base
    assert photo_server.url_for("") == base
    for alias in ("photo-booth", "photo_booth", "photobooth", " Photo-Booth "):
        assert photo_server.url_for(alias) == base + "?mode=photo-booth"
    assert photo_server.photo_booth_url == base + "?mode=photo-booth"
    with pytest.raises(ValueError, match="mode must be"):
        photo_server.url_for("video-editor")

    # The mode URLs are served from the same local server and expose the
    # animation loader module used by the Photo Booth VRMA clips.
    with urllib.request.urlopen(base + "?mode=photo-booth", timeout=10) as response:
        html = response.read().decode("utf-8")
    assert response.status == 200
    assert 'id="mode-photo-booth"' in html
    assert 'id="photo-booth-panel"' in html
    assert 'id="recording-indicator"' in html
    assert "@pixiv/three-vrm-animation" in html

    animation_module = (
        _origin(photo_server)
        + "/web/vendor/three-vrm-animation/three-vrm-animation.module.min.js"
    )
    with urllib.request.urlopen(animation_module, timeout=10) as response:
        module_body = response.read()
    assert response.status == 200
    assert len(module_body) > 1000


def test_catalog_lists_gestures_clips_and_moods(photo_server):
    catalog = _get_json(photo_server, "/api/photo_booth")

    gestures = catalog["gestures"]
    assert len(gestures) == 12
    assert len({item["name"] for item in gestures}) == 12
    wave = next(item for item in gestures if item["name"] == "wave")
    assert wave["display_name"] == "Wave hello"
    assert wave["duration"] > 0
    assert len(wave["timeline"]["keys"]) >= 2
    assert wave["file"] == "wave.json"
    for item in gestures:
        assert isinstance(item["kind"], str) and item["kind"]
        assert item["duration"] > 0
        assert item["timeline"]["keys"]

    clips = catalog["clips"]
    assert [item["name"] for item in clips] == [
        "idle_a",
        "idle_b",
        "nod",
        "shake",
        "tilt",
    ]
    assert clips[0]["label"] == "Idle A"
    for clip in clips:
        assert clip["url"] == f"/assets/animations/{clip['file']}"
        with urllib.request.urlopen(
            _origin(photo_server) + clip["url"], timeout=10
        ) as response:
            payload = response.read()
        assert response.status == 200
        assert len(payload) > 100

    moods = catalog["moods"]
    assert len(moods) == 11
    mood_names = [item["name"] for item in moods]
    assert "idle" in mood_names and "joyful" in mood_names and "relaxed" in mood_names
    for mood in moods:
        assert isinstance(mood["expressions"], dict)
        assert isinstance(mood["intents"], dict)
        assert 0 <= mood["speaking_max_weight"] <= 1
    assert catalog["crossfade_k"] > 0
    assert set(catalog["face_safe"]) == {
        "eye_open_floor",
        "speaking_mouth_budget",
        "idle_mouth_budget",
    }


def test_mood_endpoint_matches_main_face_safe_intent_path(photo_server):
    conflicts = {
        "happy": {"eye": 10.0, "mouth": 10.0},
        "relaxed": {"eye": 2.0, "mouth": 1.0},
    }
    payload = {
        "mood": " Joyful ",
        "conflicts": conflicts,
        "expressions": ["happy", "relaxed", "blink", "aa", "not_on_model"],
        "humanoid_bones": ["head", "chest", "not_a_bone"],
        "has_lookat": True,
    }
    status, result = _post_json(photo_server, "/api/photo_booth/mood", payload)
    assert status == 200
    assert result["ok"] is True
    assert result["mood"] == "joyful"
    assert result["crossfade_k"] == pytest.approx(
        load_vrm_moods(ROOT / "config" / "vrm_moods.json").crossfade_k
    )

    moods = load_vrm_moods(ROOT / "config" / "vrm_moods.json")
    spec = moods.spec("joyful")
    assert spec is not None
    weights = face_safe_weights(
        spec,
        conflicts,
        speaking=False,
        eye_open_floor=moods.eye_open_floor,
        speaking_mouth_budget=moods.speaking_mouth_budget,
        idle_mouth_budget=moods.idle_mouth_budget,
    )
    assert any(
        weights[name] < configured - 1e-9
        for name, configured in spec.expressions.items()
    ), "conflict budgets must reduce at least one mood expression weight"
    assert result["face_safe_expressions"] == weights

    vrm_map = load_vrm_map(ROOT / "config" / "avatar_maps" / "vrm.json")
    expected_pose = vrm_map.intents_to_pose(
        additive=spec.intents,
        humanoid_bones=set(payload["humanoid_bones"]),
        expressions=set(payload["expressions"]),
        has_lookat=True,
        expression_layer=weights,
    ).to_dict()
    assert result["pose"] == expected_pose
    assert set(result["pose"]) >= {"bones", "expressions", "look_at"}

    # Optional fields default cleanly (idle mood has no dramatic expression
    # changes, so only compare against the same direct path).
    idle_spec = moods.spec("idle")
    assert idle_spec is not None
    status, idle_result = _post_json(
        photo_server, "/api/photo_booth/mood", {"mood": "idle", "has_lookat": False}
    )
    assert status == 200
    idle_weights = face_safe_weights(
        idle_spec,
        {},
        speaking=False,
        eye_open_floor=moods.eye_open_floor,
        speaking_mouth_budget=moods.speaking_mouth_budget,
        idle_mouth_budget=moods.idle_mouth_budget,
    )
    idle_expected = vrm_map.intents_to_pose(
        additive=idle_spec.intents,
        humanoid_bones=None,
        expressions=None,
        has_lookat=False,
        expression_layer=idle_weights,
    ).to_dict()
    assert idle_result["pose"] == idle_expected
    assert idle_result["face_safe_expressions"] == idle_weights


@pytest.mark.parametrize(
    "payload, match",
    [
        ({"mood": "not-a-mood"}, "unknown mood"),
        ({"mood": ""}, "non-empty name"),
        ({"mood": 123}, "non-empty name"),
        ({"mood": "x" * 65}, "too long"),
        ({"mood": "joyful", "conflicts": []}, "conflicts must be a JSON object"),
        ({"mood": "joyful", "expressions": "happy"}, "expressions must be an array"),
        ({"mood": "joyful", "humanoid_bones": {"head": True}}, "humanoid_bones"),
    ],
)
def test_mood_endpoint_rejects_bad_requests(photo_server, payload, match):
    status, result = _post_json(photo_server, "/api/photo_booth/mood", payload)
    assert status == 400
    assert match.lower() in result["error"].lower()


def test_mood_endpoint_rejects_non_object_and_invalid_json(photo_server):
    status, result = _post_json(photo_server, "/api/photo_booth/mood", ["joyful"])
    assert status == 400
    assert "json object" in result["error"].lower()
    status, result = _post_json(photo_server, "/api/photo_booth/mood", b"{not json")
    assert status == 400
    assert "error" in result


def test_open_studio_passes_mode_to_url_and_browser(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url))
    fake = SimpleNamespace(
        url_for=lambda mode="studio": (
            "http://127.0.0.1:9999/web/studio/index.html"
            + ("?mode=photo-booth" if mode == "photo-booth" else "")
        )
    )
    monkeypatch.setattr(studio_server, "_SERVER", fake)
    assert studio_server.open_studio(browse=True, mode="photo-booth") is fake
    assert opened == ["http://127.0.0.1:9999/web/studio/index.html?mode=photo-booth"]
    studio_server.open_studio(browse=False, mode="photo-booth")
    studio_server.open_studio(browse=True)
    assert opened[-1] == "http://127.0.0.1:9999/web/studio/index.html"


def test_tools_studio_cli_photo_booth_flag(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "step22_studio_tool", ROOT / "tools" / "studio.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    instances = []

    class FakeServer:
        def __init__(self, root, port=0):
            self.root = root
            self.port = port
            self.stopped = False
            self.mode = None
            instances.append(self)

        def start(self):
            return self

        def url_for(self, mode="studio"):
            self.mode = mode
            suffix = "?mode=photo-booth" if mode == "photo-booth" else ""
            return f"http://127.0.0.1:5555/web/studio/index.html{suffix}"

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(module, "StudioServer", FakeServer)
    monkeypatch.setattr(
        module.time,
        "sleep",
        lambda _seconds: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url))

    assert module.main(["--photo-booth"]) == 0
    assert len(instances) == 1
    assert instances[0].mode == "photo-booth"
    assert instances[0].stopped is True
    assert opened == ["http://127.0.0.1:5555/web/studio/index.html?mode=photo-booth"]
    assert "?mode=photo-booth" in capsys.readouterr().out

    assert module.main(["--no-browser"]) == 0
    assert instances[-1].mode == "studio"
    assert instances[-1].stopped is True
    assert len(opened) == 1, "--no-browser must not open the system browser"


def test_tray_wires_open_photo_booth_callback():
    source = (ROOT / "src" / "app.py").read_text(encoding="utf-8")
    assert "def _open_photo_booth() -> None:" in source
    assert 'open_studio(mode="photo-booth")' in source
    assert 'tray_menu.addAction("Open Studio", _open_studio)' in source
    assert 'tray_menu.addAction("Open Photo Booth", _open_photo_booth)' in source


def test_control_panel_wires_studio_and_photo_booth_actions():
    source = (ROOT / "src" / "app.py").read_text(encoding="utf-8")
    assert '"studio.open_studio": open_studio_workspace("studio", "Studio")' in source
    assert '"studio.open_photo_booth": open_studio_workspace(' in source
    assert '"photo-booth", "Photo Booth"' in source
    assert "open_studio(ROOT, mode=mode)" in source
