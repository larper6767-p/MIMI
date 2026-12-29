"""Step 10 tests: the pure-Python VRM JSON protocol."""

from __future__ import annotations

import base64
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_protocol import (  # noqa: E402
    COMMAND_TYPES,
    EVENT_TYPES,
    PROTOCOL_VERSION,
    Command,
    Event,
    ProtocolError,
    parse_command,
    parse_event,
)


def test_protocol_version_is_pinned() -> None:
    assert PROTOCOL_VERSION == 1
    assert "load_model" in COMMAND_TYPES
    assert "loaded" in EVENT_TYPES


def test_load_model_round_trips_as_json() -> None:
    command = Command.create(
        "load_model",
        path=r"C:\Users\me\Models\MIMI2.vrm",
        url="file:///C:/Users/me/Models/MIMI2.vrm",
        profile={"calibration": {"head_y": 1.6, "hips_y": 0.9}},
    )

    encoded = command.to_json()
    assert encoded.startswith('{"type":"load_model"')
    assert parse_command(encoded) == command


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("hit_test", {"x": 120.0, "y": 240.0}),
        ("set_intents", {
            "additive": {"head.yaw": 8.0, "eyes.x": 0.4},
            "override": {"mouth.open": 0.5},
            "pose": {
                "bones": {"head": {"x": 0.0, "y": 0.1, "z": 0.0}},
                "look_at": {"yaw": 0.4, "pitch": 0.0},
                "expressions": {"aa": 0.5},
                "auto_blink": False,
            },
        }),
        ("set_mood", {"mood": "joyful"}),
        ("set_expression", {"name": "happy", "weight": 0.75}),
        ("play_gesture", {"name": "nod", "args": {"strength": 0.5}}),
        ("set_frame", {"width": 600.0, "height": 900.0, "x": 10.0, "y": 20.0}),
        ("set_fps", {"fps": 60}),
        ("set_view", {"yaw": 90.0, "pitch": -12.0, "zoom": 0.8}),
        ("set_view", {
            "yaw": 0.0,
            "pitch": 3.0,
            "zoom": 0.2,
            "pan_x": 0.1,
            "pan_y": -0.2,
            "pan_z": 0.05,
            "ease_ms": 320.0,
        }),
        ("set_intents", {
            "hand_pose": {
                "leftIndexProximal": {"z": 0.3},
                "rightThumbDistal": {"z": -0.2},
            },
        }),
        ("play_pose_timeline", {
            "keys": [
                {
                    "t": 0.0,
                    "ease": "smooth",
                    "bones": {"head": {"y": 0.2}, "rightUpperArm": {"z": -0.4}},
                    "expressions": {"happy": 0.5},
                    "gaze": {"yaw": 0.1, "pitch": -0.2},
                },
                {"t": 1.0, "ease": "linear", "bones": {"head": {"y": -0.2}}},
            ],
            "name": "wave",
            "loops": 2,
            "speed": 1.5,
            "fade_in_ms": 250.0,
            "fade_out_ms": 250.0,
            "max_speed": 540.0,
        }),
        ("stop_pose", {"immediate": True}),
        ("zoom_at", {"x": 300.0, "y": 220.0, "steps": 1}),
        ("view_preset", {"name": "face"}),
        ("set_lighting", {
            "horizontal_angle": -32.0,
            "vertical_angle": 32.0,
            "intensity": 1.15,
            "color": "#ffccaa",
            "ambient_intensity": 0.4,
            "fill_intensity": 0.12,
            "rim_intensity": 0.35,
        }),
        ("dispose", {}),
    ],
)
def test_all_command_types_validate(kind: str, payload: dict) -> None:
    command = Command.create(kind, **payload)
    assert command.to_dict()["type"] == kind
    assert parse_command(command.to_json()) == command


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("ready", {"protocol": 1, "renderer": "vrm"}),
        ("loaded", {"capabilities": {"metaVersion": "1", "expressions": ["happy"]}}),
        ("error", {"message": "load failed", "detail": "HTTP 404"}),
        ("hit", {
            "bone": "head",
            "position": [0.1, 1.2, 0.3],
            "distance": 2.5,
            "inside": True,
            "zone": "head",
            "screen_x": 300.0,
            "screen_y": 120.0,
        }),
        ("hit", {
            "bone": "",
            "inside": False,
            "zone": "",
            "screen_x": 5.0,
            "screen_y": 6.0,
        }),
        ("frame_info", {
            "fps": 59.8,
            "draw_calls": 12,
            "triangles": 34567,
            "width": 600.0,
            "height": 900.0,
        }),
        ("model_bounds", {
            "x": 120.0,
            "y": 40.0,
            "width": 360.0,
            "height": 820.0,
        }),
        ("clip_finished", {"name": "wave"}),
        ("pose_started", {"name": "wave", "duration": 2.4}),
        ("pose_stopped", {}),
        ("view_state", {
            "yaw": 11.0,
            "pitch": 3.0,
            "zoom": 0.2,
            "pan_x": 0.1,
            "pan_y": -0.1,
            "pan_z": 0.0,
        }),
    ],
)
def test_all_event_types_validate(kind: str, payload: dict) -> None:
    event = Event.create(kind, **payload)
    assert event.to_dict()["type"] == kind
    assert parse_event(event.to_json()) == event


def test_unknown_command_type_is_rejected() -> None:
    with pytest.raises(ProtocolError, match="unknown command type"):
        parse_command('{"type":"teleport","x":1}')


def test_unknown_event_type_is_rejected() -> None:
    with pytest.raises(ProtocolError, match="unknown event type"):
        Event.parse('{"type":"dance","steps":3}')


def test_missing_required_field_is_rejected() -> None:
    with pytest.raises(ProtocolError, match="missing field 'fps'"):
        Command.create("set_fps")


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ProtocolError, match="unknown field"):
        Command.create("dispose", secret=True)


def test_invalid_json_and_non_object_are_rejected() -> None:
    with pytest.raises(ProtocolError, match="invalid JSON"):
        parse_command("{not json")
    with pytest.raises(ProtocolError, match="JSON object"):
        parse_command("[1, 2, 3]")
    with pytest.raises(ProtocolError, match="field names must be strings"):
        parse_command({"type": "set_fps", 1: 60})


def test_wrong_field_types_are_rejected() -> None:
    with pytest.raises(ProtocolError, match="field 'mood'"):
        Command.create("set_mood", mood=3)
    with pytest.raises(ProtocolError, match="field 'fps'"):
        Command.create("set_fps", fps=True)
    with pytest.raises(ProtocolError, match="field 'fps'"):
        Command.create("set_fps", fps=0)
    with pytest.raises(ProtocolError, match="field 'width'"):
        Command.create("set_frame", width=-1, height=10)
    with pytest.raises(ProtocolError, match="field 'ease_ms'"):
        Command.create("set_view", yaw=0, pitch=0, zoom=1, ease_ms=-1)
    with pytest.raises(ProtocolError, match="field 'steps'"):
        Command.create("zoom_at", x=0, y=0, steps=500)
    with pytest.raises(ProtocolError, match="field 'name'"):
        Command.create("view_preset", name=3)
    with pytest.raises(ProtocolError, match="unknown axis"):
        Command.create(
            "set_intents", hand_pose={"leftIndexProximal": {"w": 1.0}}
        )
    with pytest.raises(ProtocolError, match="finite number"):
        Command.create(
            "set_intents", hand_pose={"leftIndexProximal": {"z": "x"}}
        )


def test_pose_timeline_rejects_unknown_ease_and_bad_keys() -> None:
    with pytest.raises(ProtocolError, match="unknown ease"):
        Command.create(
            "play_pose_timeline",
            keys=[{"t": 0, "ease": "bounce", "bones": {"head": {"y": 0.1}}}],
        )
    with pytest.raises(ProtocolError, match="field 'keys'"):
        Command.create("play_pose_timeline", keys="not-a-list")
    with pytest.raises(ProtocolError, match="unknown timeline key"):
        Command.create(
            "play_pose_timeline",
            keys=[{"t": 0, "surprise": 1}],
        )


def test_perf_and_progress_messages_validate() -> None:
    command = Command.create(
        "load_model",
        path="C:/models/a.vrm",
        rest_pose={"leftUpperArm": {"z": -1.0}},
        total_bytes=1024,
    )
    assert parse_command(command.to_json()) == command
    assert Command.create("set_perf", enabled=True)
    progress = Event.create(
        "load_progress", loaded=512, total=1024, percent=0.5
    )
    assert parse_event(progress.to_json()) == progress
    perf = Event.create("perf", name="frame", data={"fps": 60.0})
    assert parse_event(perf.to_json()) == perf
    clip = Command.create(
        "play_clip", name="wave", url="file:///animations/wave.vrma", loops=2
    )
    assert parse_command(clip.to_json()) == clip
    finished = Event.create("clip_finished", name="wave")
    assert parse_event(finished.to_json()) == finished


def test_non_finite_numbers_are_rejected() -> None:
    with pytest.raises(ProtocolError, match="field 'weight'"):
        Command.create("set_expression", name="happy", weight=math.nan)
    with pytest.raises(ProtocolError, match="field 'fps'"):
        Event.parse({"type": "frame_info", "fps": math.inf})


def test_expression_weight_is_ratio_limited() -> None:
    assert Command.create("set_expression", name="happy", weight=1.0)
    with pytest.raises(ProtocolError, match="between 0 and 1"):
        Command.create("set_expression", name="happy", weight=1.01)


def test_lighting_command_validates_ranges_and_color() -> None:
    payload = {
        "horizontal_angle": -180.0,
        "vertical_angle": 90.0,
        "intensity": 2.0,
        "color": "#AABBCC",
        "ambient_intensity": 0.0,
        "fill_intensity": 2.0,
        "rim_intensity": 0.35,
    }
    command = Command.create("set_lighting", **payload)
    assert command.to_dict()["color"] == "#aabbcc"
    assert parse_command(command.to_json()) == command

    for field, value, match in (
        ("horizontal_angle", 181.0, "between -180 and 180"),
        ("vertical_angle", -91.0, "between -90 and 90"),
        ("intensity", 2.1, "between 0 and 2"),
        ("color", "white", "#rrggbb"),
        ("color", "#fff", "#rrggbb"),
        ("ambient_intensity", -0.1, "between 0 and 2"),
        ("fill_intensity", math.nan, "finite number"),
        ("rim_intensity", 3.0, "between 0 and 2"),
    ):
        with pytest.raises(ProtocolError, match=match):
            Command.create("set_lighting", **{**payload, field: value})


def test_intent_maps_must_contain_numbers() -> None:
    with pytest.raises(ProtocolError, match="field 'additive'"):
        Command.create("set_intents", additive={"head.yaw": "eight"})


def test_intent_pose_is_validated() -> None:
    with pytest.raises(ProtocolError, match="unknown pose"):
        Command.create("set_intents", pose={"bones": {}, "nope": 1})
    with pytest.raises(ProtocolError, match="unknown axis"):
        Command.create(
            "set_intents", pose={"bones": {"head": {"w": 1.0}}}
        )
    with pytest.raises(ProtocolError, match="field 'pose'"):
        Command.create(
            "set_intents", pose={"bones": {"head": {"x": math.nan}}}
        )
    with pytest.raises(ProtocolError, match="field 'pose'"):
        Command.create("set_intents", pose={"auto_blink": 1})


def test_hit_position_must_be_three_numbers() -> None:
    with pytest.raises(ProtocolError, match="exactly three"):
        Event.create("hit", bone="head", position=[1, 2])


def test_silhouette_mask_event_validates_and_round_trips() -> None:
    # 3x2 = 6 pixels -> one byte: bits 1,0,0,1,0,1 -> 0b10010100
    bits = base64.b64encode(bytes([0b10010100])).decode("ascii")
    event = Event.create(
        "silhouette_mask",
        width=3,
        height=2,
        bits=bits,
        viewport_width=300.0,
        viewport_height=200.0,
        coverage=0.5,
        hash="deadbeef",
    )
    assert parse_event(event.to_json()) == event
    assert event.payload["bits"] == bits

    # Optional fields may be omitted.
    minimal = Event.create(
        "silhouette_mask",
        width=3,
        height=2,
        bits=bits,
        viewport_width=300.0,
        viewport_height=200.0,
    )
    assert parse_event(minimal.to_json()) == minimal


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"width": 0, "height": 2, "bits": "gA=="}, "width"),
        ({"width": 3, "height": 2, "bits": "not base64!"}, "base64"),
        ({"width": 8, "height": 8, "bits": "gA=="}, "do not cover"),
        ({"width": 3, "height": 2, "bits": "gA==", "coverage": 1.5}, "coverage"),
    ],
)
def test_silhouette_mask_rejects_bad_payloads(payload, match) -> None:
    data = {
        "width": 3,
        "height": 2,
        "bits": "gA==",
        "viewport_width": 300.0,
        "viewport_height": 200.0,
        **payload,
    }
    with pytest.raises(ProtocolError, match=match):
        Event.create("silhouette_mask", **data)


def test_silhouette_mask_requires_the_viewport() -> None:
    with pytest.raises(ProtocolError, match="viewport_width"):
        Event.create(
            "silhouette_mask",
            width=3,
            height=2,
            bits="gA==",
            viewport_height=200.0,
        )


def test_direct_construction_validates_too() -> None:
    with pytest.raises(ProtocolError, match="unknown command type"):
        Command("not_a_command", {})
    with pytest.raises(ProtocolError, match="unknown field"):
        Event("ready", {"protocol": 1, "extra": True})


def test_protocol_module_does_not_import_qt() -> None:
    code = (
        "import sys; import avatar.vrm_protocol; "
        "assert not any(n.startswith(('PySide6','PyQt')) for n in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert result.returncode == 0, result.stderr
