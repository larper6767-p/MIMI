"""Step 15: restart-free swap rebuilds the BODY prompt and mood vocabulary."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

from avatar.renderer import Capabilities  # noqa: E402
from avatar.vrm_renderer import VrmRenderer  # noqa: E402


class _Signal:
    def __init__(self) -> None:
        self._callbacks: list[Any] = []

    def connect(self, callback: Any) -> None:
        self._callbacks.append(callback)

    def emit(self, *args: Any) -> None:
        for callback in self._callbacks:
            callback(*args)


class _FakeWidget:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.ready = _Signal()
        self.loaded = _Signal()
        self.error = _Signal()
        self.hit = _Signal()
        self.model_bounds = _Signal()
        self._width = 400
        self._height = 600

    def load_model(self, path: str, profile: dict | None = None) -> None:
        self.calls.append(("load_model", (path,), {"profile": profile}))

    def dispose(self) -> None:
        self.calls.append(("dispose", (), {}))

    def probe_hit(self, x: float, y: float) -> None:
        self.calls.append(("probe_hit", (x, y), {}))

    def set_frame(self, width: int, height: int, x: int | None = None, y: int | None = None) -> None:
        self.calls.append(("set_frame", (width, height), {"x": x, "y": y}))

    def set_view(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append(("set_view", args, kwargs))

    def set_intents(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append(("set_intents", args, kwargs))

    def set_mood(self, mood: str) -> None:
        self.calls.append(("set_mood", (mood,), {}))

    def set_expression(self, name: str, weight: float) -> None:
        self.calls.append(("set_expression", (name, weight), {}))

    def play_gesture(self, name: str, args: dict | None = None) -> None:
        self.calls.append(("play_gesture", (name,), {"args": args}))

    def set_fps(self, fps: int) -> None:
        self.calls.append(("set_fps", (fps,), {}))

    def set_auto_blink(self, enabled: bool) -> None:
        self.calls.append(("set_auto_blink", (enabled,), {}))

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height

    def absolute_visible_frame(self):
        return None

    def visible_frame(self, *args: Any, **kwargs: Any):
        return None

    def px_per_unit(self):
        return None


class _Companion:
    def __init__(self) -> None:
        self.calls: list[Capabilities] = []

    def reload_body_actions(self, caps: Capabilities) -> None:
        self.calls.append(caps)


class _BubbleTimer:
    def __init__(self) -> None:
        self.started: list[int] = []

    def start(self, ms: int) -> None:
        self.started.append(ms)


def _raw_caps(moods: list[str], title: str) -> dict[str, Any]:
    # ``moods`` is ignored by the page payload; the renderer derives it from
    # the expressions + config/vrm_moods.json.
    del moods
    return {
        "vrmVersion": "1",
        "metaVersion": "1",
        "title": title,
        "humanoidBones": ["head", "neck", "chest", "hips"],
        "expressions": ["happy", "sad", "aa"],
        "presetExpressions": ["happy", "sad"],
        "customExpressions": ["aa"],
        "hasLookAt": True,
        "springBoneCount": 0,
        "height": 1.8,
        "calibration": {
            "height": 1.8,
            "head_y": 1.6,
            "hips_y": 0.9,
            "framing": {
                "top": 1.7,
                "bottom": 0.0,
                "center_x": 0.0,
                "center_z": 0.0,
            },
        },
        "license": {
            "author": "BORI",
            "commercialUsage": "personalNonProfit",
            "allowRedistribution": True,
            "creditNotation": "required",
            "violent": False,
            "sexual": False,
        },
    }


def _renderer(tmp_path: Path, widget: _FakeWidget, callback) -> VrmRenderer:
    model = tmp_path / "initial.vrm"
    model.write_bytes(b"glTF")
    return VrmRenderer(
        widget=widget,
        model_path=model,
        map_path=str(ROOT / "config" / "avatar_maps" / "vrm.json"),
        fps=30,
        cursor_provider=lambda: None,
        start_timer=False,
        profile_path=tmp_path / "initial.profile.json",
        model_loaded_callback=callback,
    )


def test_swap_rebuilds_body_actions_and_moods(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app

    companion = _Companion()
    bubble_timer = _BubbleTimer()
    pet = type("PetStub", (), {})()
    pet._renderer_moods = set()
    pet.mood = "joyful"
    pet.face = type(
        "FaceStub",
        (),
        {"update_art": lambda self, *a, **k: None},
    )()
    statuses: list[str] = []
    pet.on_status = lambda message, speaking=False: statuses.append(message)
    pet.hide_timer = bubble_timer
    pet._remember_last_vrm_model = lambda path: app.Pet._remember_last_vrm_model(
        pet, path
    )
    pet._vrm_recent_path = lambda: app.Pet._vrm_recent_path(pet)

    monkeypatch.setattr(app, "_companion_ref", companion)
    monkeypatch.setattr(app, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(app, "STATE_FILE", tmp_path / "state" / "pet_state.json")

    widget = _FakeWidget()
    renderer = _renderer(
        tmp_path,
        widget,
        lambda caps, **kwargs: app.Pet._on_vrm_model_loaded(
            pet, caps, **kwargs
        ),
    )

    widget.ready.emit()
    widget.loaded.emit(_raw_caps(["idle", "joyful"], "First"))
    assert companion.calls[-1] is renderer.capabilities()
    assert pet._renderer_moods == set(renderer.capabilities().moods)
    assert "joyful" in pet._renderer_moods
    assert pet.mood == "idle"
    assert bubble_timer.started
    assert "Licence: First" in statuses[-1]
    assert "Author: BORI" in statuses[-1]
    assert "Credit: required" in statuses[-1]
    assert "sexual content: not allowed" in statuses[-1]

    # The licence belongs to the first load and is persisted in the profile.
    avatar = json.loads((tmp_path / "config" / "avatar.json").read_text("utf-8"))
    assert avatar["renderer"] == "vrm"
    assert Path(avatar["model"]).name == "initial.vrm"

    # Step 19: dirty all model-bound renderer state; swap_model must clear it
    # before issuing load_model for the replacement.
    renderer._active_pose_name = "wave"
    renderer._body_gesture_name = "cheer"
    renderer._body_gesture_ends_at = 123.0
    renderer._talking_pose_name = "nod"
    renderer._talking_pose_ends_at = 124.0
    renderer._talking_clip_active = True
    renderer._idle_clip_active = True
    renderer._motion_playing = True
    renderer._active_motion = "wave"
    assert renderer._hand_blender is not None
    assert renderer._hand_blender.set_pose("fist")
    renderer._pose_notices.append(
        {"name": "wave", "message": "old model notice", "missing_bones": ["upperChest"]}
    )

    second_model = tmp_path / "second.vrm"
    second_model.write_bytes(b"glTF")
    profile_path = tmp_path / "second.profile.json"
    assert renderer.swap_model(
        second_model,
        profile_path=profile_path,
        profile={"version": 1, "sha1": "x" * 40},
    )
    assert renderer._loaded_caps is None
    assert renderer._humanoid_bones == set()
    assert renderer._expressions == []
    assert renderer._expression_conflicts == {}
    assert renderer._active_pose_name == ""
    assert renderer._body_gesture_name == ""
    assert renderer._body_gesture_ends_at is None
    assert renderer._talking_pose_name == ""
    assert renderer._talking_pose_ends_at is None
    assert renderer._talking_clip_active is False
    assert renderer._idle_clip_active is False
    assert renderer._motion_playing is False
    assert renderer._active_motion == ""
    assert renderer._hand_pose_frame == {}
    assert renderer._hand_blender.target == "relaxed"
    assert renderer.pose_notices() == []
    names = [call[0] for call in widget.calls]
    # The old model stays visible until the page has the new one ready; the
    # renderer must not dispose it before issuing load_model.
    assert names[-1] == "load_model"
    assert "dispose" not in names[names.index("load_model", 1):]
    assert str(widget.calls[-1][1][0]) == str(second_model.resolve())

    widget.loaded.emit(_raw_caps(["idle"], "Second"))
    assert companion.calls[-1] is renderer.capabilities()
    assert pet._renderer_moods == set(renderer.capabilities().moods)
    assert renderer.capabilities().model_id == str(second_model.resolve())
    assert "Licence: Second" in statuses[-1]

    # Re-loading the same profile (e.g. a rest-pose/reframe path) never repeats
    # the licence bubble.
    widget.loaded.emit(_raw_caps(["idle"], "Second"))
    assert "Licence:" not in statuses[-1]

    saved = json.loads(profile_path.read_text("utf-8"))
    assert saved["license_shown"] is True
    assert saved["license"]["author"] == "BORI"
    assert saved["calibration"]["head_y"] == 1.6
    assert saved["calibration"]["framing"]["top"] == 1.7
    avatar = json.loads((tmp_path / "config" / "avatar.json").read_text("utf-8"))
    assert Path(avatar["model"]).name == "second.vrm"


def test_load_rejects_bad_magic_before_the_renderer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app

    class _Face:
        def __init__(self) -> None:
            self.swaps: list[Any] = []

        def swap_model(self, *args: Any, **kwargs: Any) -> bool:
            self.swaps.append((args, kwargs))
            return True

    statuses: list[str] = []
    timer = _BubbleTimer()
    pet = type("PetStub", (), {})()
    pet.face = _Face()
    pet.on_status = lambda message, speaking=False: statuses.append(message)
    pet.hide_timer = timer
    pet._is_vrm = lambda: True
    pet._vrm_import_in_flight = False
    pet._load_vrm_model_now = app.Pet._load_vrm_model_now.__get__(pet)
    pet._activate_imported_vrm = app.Pet._activate_imported_vrm.__get__(pet)

    bad = tmp_path / "bad.vrm"
    bad.write_bytes(b"NOPE" + b"\x00" * 40)
    monkeypatch.setattr(app, "DEFAULT_PROFILES_DIR", tmp_path / "library")

    assert app.Pet.load_vrm_model(pet, bad) is False
    assert pet.face.swaps == []
    assert "Couldn't load model" in statuses[-1]
    assert "glTF" in statuses[-1]
    assert timer.started


def test_drop_paths_accept_only_local_vrm_urls(tmp_path: Path) -> None:
    from PySide6.QtCore import QMimeData, QUrl

    import app

    model = tmp_path / "model.vrm"
    model.write_bytes(b"glTF")
    other = tmp_path / "notes.txt"
    other.write_text("no", encoding="utf-8")
    mime = QMimeData()
    mime.setUrls(
        [
            QUrl.fromLocalFile(str(model)),
            QUrl.fromLocalFile(str(other)),
            QUrl("https://example.invalid/model.vrm"),
        ]
    )
    assert [Path(path) for path in app.Pet._vrm_drop_paths(mime)] == [model]


def test_hit_probe_is_throttled_and_zone_is_cached(tmp_path: Path) -> None:
    widget = _FakeWidget()
    clock = [100.0]
    renderer = VrmRenderer(
        widget=widget,
        model_path=tmp_path / "model.vrm",
        map_path=str(ROOT / "config" / "avatar_maps" / "vrm.json"),
        fps=30,
        cursor_provider=lambda: None,
        clock=lambda: clock[0],
        start_timer=False,
    )
    (tmp_path / "model.vrm").write_bytes(b"glTF")
    widget.loaded.emit(_raw_caps(["idle"], "Model"))

    assert renderer.touch_zone_at(100.0, 100.0) is None
    probes = [call for call in widget.calls if call[0] == "probe_hit"]
    assert len(probes) == 1

    clock[0] += 0.01
    renderer.touch_zone_at(100.0, 100.0)
    probes = [call for call in widget.calls if call[0] == "probe_hit"]
    assert len(probes) == 1

    widget.hit.emit(
        "neck",
        {
            "inside": True,
            "zone": "face",
            "screen_x": 100.0,
            "screen_y": 100.0,
            "position": [0.0, 1.3, 0.1],
        },
    )
    assert renderer.touch_zone_at(102.0, 101.0) == "face"
    assert renderer.hit_test(102.0, 101.0) is True
