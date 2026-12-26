"""Step 17 local Studio server: API, upload validation and pose save tests."""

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

from avatar.studio_server import StudioServer  # noqa: E402

# Use a regular-byte committed fixture instead of characters/MIMI2.vrm: the
# latter is Git LFS-backed and is only an unvalidated pointer in plain CI
# checkouts, which the server (correctly) rejects with 400.
MODEL = ROOT / "tests" / "fixtures" / "synthetic_vrm1_reduced.vrm"


@pytest.fixture()
def studio(tmp_path):
    (tmp_path / "config" / "avatar_maps").mkdir(parents=True)
    shutil.copy(ROOT / "config" / "body_spec.json", tmp_path / "config")
    shutil.copy(ROOT / "config" / "vrm_hand_poses.json", tmp_path / "config")
    shutil.copy(
        ROOT / "config" / "avatar_maps" / "vrm.json",
        tmp_path / "config" / "avatar_maps",
    )
    (tmp_path / "assets" / "poses").mkdir(parents=True)
    shutil.copy(
        ROOT / "assets" / "poses" / "think.json", tmp_path / "assets" / "poses"
    )
    server = StudioServer(tmp_path).start()
    try:
        yield server
    finally:
        server.stop()


def _get(url, raw=False):
    with urllib.request.urlopen(url, timeout=20) as response:
        body = response.read()
        return response.status, body if raw else json.loads(body)


def _post(url, payload: bytes, headers=None):
    request = urllib.request.Request(
        url,
        data=payload,
        headers=headers or {},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_server_binds_localhost_and_serves_spec(studio):
    assert studio.url.startswith("http://127.0.0.1:")
    status, data = _get(f"http://127.0.0.1:{studio._httpd.server_address[1]}/api/body_spec")
    assert status == 200
    assert data["spec"]["version"] == 1
    assert "head" in data["spec"]["parts"]
    assert data["hand_poses"]["poses"]["fist"]["Index"] > 0.5
    assert "BODY SPEC v1" in data["prompt"]
    assert data["rest_pose"]["leftUpperArm"]["z"] == pytest.approx(-65.0)


def test_pose_library_list_and_load(studio):
    port = studio._httpd.server_address[1]
    status, data = _get(f"http://127.0.0.1:{port}/api/poses")
    assert status == 200
    assert [entry["filename"] for entry in data["poses"]] == ["think.json"]
    entry = data["poses"][0]
    assert entry["name"] == "Think"
    assert entry["kind"] == "pose"
    assert "pensive" in entry["tags"]
    status, loaded = _get(f"http://127.0.0.1:{port}/api/poses/think.json")
    assert status == 200
    assert loaded["document"]["name"] == "Think"


def test_pose_name_traversal_is_rejected(studio):
    port = studio._httpd.server_address[1]
    with pytest.raises(urllib.error.HTTPError) as info:
        _get(f"http://127.0.0.1:{port}/api/poses/..%2F..%2Fconfig%2Fbody_spec.json")
    assert info.value.code == 400


def test_save_pose_and_timeline_round_trip(studio):
    port = studio._httpd.server_address[1]
    pose = {
        "version": 1,
        "name": "Test pose",
        "joints": {"head.yaw": 12, "leftArm.raise": 20},
        "hands": {"left": "open"},
    }
    status, result = _post(
        f"http://127.0.0.1:{port}/api/poses",
        json.dumps({"filename": "test_pose", "document": pose}).encode(),
        {"Content-Type": "application/json"},
    )
    assert status == 200
    assert result["kind"] == "pose"
    assert (studio.root / "assets" / "poses" / "test_pose.json").is_file()

    timeline = {
        "version": 1,
        "name": "Test timeline",
        "keys": [
            {"t": 0, "ease": "smooth", "pose": {"joints": {"head.yaw": 0}}},
            {"t": 1, "ease": "smooth", "pose": {"joints": {"head.yaw": 20}}},
        ],
    }
    status, result = _post(
        f"http://127.0.0.1:{port}/api/poses",
        json.dumps({"filename": "test_timeline.json", "document": timeline}).encode(),
        {"Content-Type": "application/json"},
    )
    assert status == 200
    assert result["kind"] == "timeline"
    saved = json.loads(
        (studio.root / "assets" / "poses" / "test_timeline.json").read_text(
            encoding="utf-8"
        )
    )
    assert saved["duration"] == pytest.approx(1.0)
    assert saved["keys"][1]["pose"]["joints"]["head.yaw"] == pytest.approx(20.0)


def test_save_rejects_bad_filename(studio):
    port = studio._httpd.server_address[1]
    status, result = _post(
        f"http://127.0.0.1:{port}/api/poses",
        json.dumps({"filename": "../escape", "document": {"version": 1}}).encode(),
        {"Content-Type": "application/json"},
    )
    assert status == 400
    assert "filename" in result["error"]


@pytest.mark.skipif(not MODEL.is_file(), reason="synthetic VRM fixture is not present")
def test_upload_validates_vrm_and_streams_it_back(studio):
    port = studio._httpd.server_address[1]
    raw = MODEL.read_bytes()
    status, result = _post(
        f"http://127.0.0.1:{port}/api/validate",
        raw,
        {
            "Content-Type": "application/octet-stream",
            "X-Filename": MODEL.name,
        },
    )
    assert status == 200
    assert result["ok"] is True
    assert result["filename"] == MODEL.name
    assert result["size"] == len(raw)
    assert result["sha1"]
    status, body = _get(
        f"http://127.0.0.1:{port}{result['url']}",
        raw=True,
    )
    assert status == 200
    assert body == raw


def test_upload_rejects_non_vrm(studio):
    port = studio._httpd.server_address[1]
    status, result = _post(
        f"http://127.0.0.1:{port}/api/validate",
        b"definitely not a glb",
        {
            "Content-Type": "application/octet-stream",
            "X-Filename": "fake.vrm",
        },
    )
    assert status == 400
    assert result["ok"] is False
    assert result["error"]
