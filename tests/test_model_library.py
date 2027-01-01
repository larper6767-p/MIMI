"""The panel's private model copies and startup choice survive a restart."""
import io
import json
import shutil
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.config import load_avatar_config, write_avatar_config
from avatar.factory import _resolve_vrm_model_path
from avatar.model_library import ModelLibrary
from avatar.vrm_models import MAX_VRM_BYTES


def model(title, version="1"):
    ext = "VRM" if version == "0" else "VRMC_vrm"
    doc = {"asset": {"version": "2.0"}, "extensions": {ext: {"meta": {"name": title}}}}
    bones = {"hips": {"node": 0}, "head": {"node": 1}}
    if version == "0":
        bones = [dict(bone=key, **value) for key, value in bones.items()]
    doc["extensions"][ext]["humanoid"] = {"humanBones": bones}
    doc["nodes"] = [{"mesh": 0, "children": [1]}, {}]
    doc["meshes"] = [{"primitives": [{"attributes": {"POSITION": 0}}]}]
    doc["accessors"] = [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}]
    doc["buffers"] = [{"byteLength": 36}]
    doc["bufferViews"] = [{"buffer": 0, "byteLength": 36}]
    raw = json.dumps(doc).encode()
    raw += b" " * (-len(raw) % 4)
    binary = struct.pack("<I4s9f", 36, b"BIN\x00", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    header = struct.pack("<4sIIII", b"glTF", 2, 20 + len(raw) + len(binary), len(raw), 0x4E4F534A)
    return header + raw + binary


def add(lib, data, name="Two words.VRM"):
    return lib.add(io.BytesIO(data), len(data), name)


def test_model_lifecycle(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    write_avatar_config(cfg, {"library_dir": "custom/models", "renderer": "vrm"})
    bundled = _resolve_vrm_model_path({"root": tmp_path})
    bundled.parent.mkdir()
    bundled.write_bytes(model("Bundled"))
    original = (cfg / "avatar.json").read_bytes()
    loaded = []
    lib = ModelLibrary(tmp_path, loaded.append)
    assert lib.state()["models"][0]["default"]
    assert "Already" in add(lib, bundled.read_bytes())
    assert (cfg / "avatar.json").read_bytes() == original
    source = tmp_path / "Two words.VRM"
    source.write_bytes(model("Luna", "0"))
    with source.open("rb") as stream:
        lib.add(stream, source.stat().st_size, source.name)
    source.unlink()
    assert "Already" in add(lib, model("Luna", "0"))
    add(lib, model("Luna"))
    bundled_row, first, second = lib.state()["models"]
    assert first["id"] != second["id"]
    assert first["version"] == "0"
    assert first["filename"] == "Two words.VRM"
    assert not loaded
    lib.action("default", first["id"])
    assert not loaded
    restarted = ModelLibrary(tmp_path, loaded.append)
    assert restarted.state()["models"][1]["default"]
    path = _resolve_vrm_model_path({**load_avatar_config(cfg), "root": tmp_path})
    assert path.parent == tmp_path / "custom/models"
    assert path.read_bytes() == model("Luna", "0")
    restarted.action("load", first["id"])
    assert loaded[0].model_path == path
    for row in (first, bundled_row):
        with pytest.raises(ValueError):
            restarted.action("remove", row["id"])
    restarted.action("remove", second["id"])
    assert len(restarted.state()["models"]) == 2
    assert bundled.read_bytes() == model("Bundled")


def test_reject_and_rollback(tmp_path, monkeypatch):
    lib = ModelLibrary(tmp_path)
    for raw in (b"", b"junk", model("No")[:-5]):
        with pytest.raises(ValueError):
            add(lib, raw)
    with pytest.raises(ValueError, match="skeleton"):
        add(lib, model("Bad").replace(b'"humanoid"', b'"badbones"'))
    with pytest.raises(ValueError):
        lib.add(io.BytesIO(), MAX_VRM_BYTES + 1, "bad.vrm")
    with pytest.raises(ValueError):
        lib.action("remove", "../other")
    def full(rows):
        raise OSError("disk full")
    monkeypatch.setattr(lib, "_save", full)
    with pytest.raises(OSError, match="disk full"):
        add(lib, model("Test"))
    assert not list(lib.folder.glob("*.vrm"))


@pytest.mark.slow
def test_panel_library_windows(tmp_path):
    from test_panel_playwright import _make_root, _status, PanelBridge, PanelServer
    sync = pytest.importorskip("playwright.sync_api")
    root = _make_root(tmp_path)
    loaded = []
    bridge = PanelBridge(root, status_provider=_status, actions={"library.load": loaded.append})
    server = PanelServer(ROOT, bridge).start()
    try:
        with sync.sync_playwright() as play:
            try:
                browser = play.chromium.launch()
            except sync.Error as exc:
                pytest.skip(str(exc))
            page = browser.new_page(viewport={"width": 1200, "height": 850})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(server.url, wait_until="networkidle")
            page.locator('#nav [data-go="avatar"]').click()
            page.locator("#model-file").set_input_files(
                {"name": "Sky Star.VRM", "mimeType": "application/octet-stream", "buffer": model("Sky Star")}
            )
            page.locator(".model-row").wait_for()
            page.locator('[data-model-action="default"]').click()
            page.locator(".model-name span").get_by_text("Default").wait_for()
            page.wait_for_function("""() => document.querySelector('[data-setting="avatar.model"] input')
                ?.value.toLowerCase().endsWith(".vrm")""")
            page.locator(".model-drop").evaluate("""(el, bytes) => {
                const data = new DataTransfer();
                data.items.add(new File([new Uint8Array(bytes)], "Shiro.vrm"));
                el.dispatchEvent(new DragEvent("drop", {dataTransfer:data, bubbles:true, cancelable:true}));
            }""", list(model("Shiro", "0")))
            page.locator(".model-row").nth(1).wait_for()
            page.locator('[data-model-action="load"]').first.click()
            page.locator(".avatar-inspector").wait_for()
            page.locator("[data-cancel]").click()
            assert not loaded
            page.locator('[data-model-action="remove"]:enabled').last.click()
            page.locator('dialog [value="cancel"]').click()
            assert page.locator(".model-row").count() == 2
            page.locator('[data-model-action="remove"]:enabled').last.click()
            page.locator('dialog [value="accept"]').click()
            page.get_by_text("Removed from library.", exact=True).wait_for()
            assert page.locator(".model-row").count() == 1
            assert not errors
            browser.close()
    finally:
        server.stop()

def test_preview_is_catalog_only_and_detects_disk_changes(tmp_path):
    lib = ModelLibrary(tmp_path)
    data = model("Portrait")
    add(lib, data)
    entry = lib.state()["models"][0]
    assert lib.preview(entry["id"]) == data
    with pytest.raises(ValueError):
        lib.preview("../config/avatar.json")
    with pytest.raises(ValueError):
        lib.preview("0" * 40)
    path = lib.folder / (entry["id"] + ".vrm")
    path.write_bytes(data[:-1] + b"x")
    with pytest.raises(ValueError, match="changed"):
        lib.preview(entry["id"])


@pytest.mark.slow
def test_windows_3d_preview_cancel_and_load(tmp_path):
    from test_panel_playwright import _make_root, _status, PanelBridge, PanelServer
    sync = pytest.importorskip("playwright.sync_api")
    source = _resolve_vrm_model_path({"root": ROOT})
    if not source.is_file():
        pytest.skip("Bundled avatar unavailable")
    root = _make_root(tmp_path)
    loaded = []
    bridge = PanelBridge(root, status_provider=_status, actions={"library.load": loaded.append})
    with source.open("rb") as stream:
        bridge.library.add(stream, source.stat().st_size, "My model.VRM")
    server = PanelServer(ROOT, bridge).start()
    try:
        with sync.sync_playwright() as play:
            try:
                browser = play.chromium.launch(args=["--enable-unsafe-swiftshader"])
            except sync.Error as exc:
                pytest.skip(str(exc))
            page = browser.new_page(viewport={"width": 1220, "height": 880})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(server.url, wait_until="networkidle")
            page.locator('#nav [data-go="avatar"]').click()
            page.locator('[data-model-action="inspect"]').click()
            page.locator("[data-load]:enabled").wait_for(timeout=60000)
            assert "triangles" in page.locator("[data-geometry]").inner_text()
            assert "head" in page.locator("[data-bone-list]").text_content()
            page.locator("[data-reset-view]").click()
            page.keyboard.press("Escape")
            assert not loaded
            assert not page.locator(".avatar-inspector").count()
            page.locator('[data-model-action="load"]').click()
            page.locator("[data-load]:enabled").wait_for(timeout=60000)
            assert not loaded
            page.locator("[data-load]").click()
            page.get_by_text("Loading model\u2026", exact=True).wait_for()
            assert len(loaded) == 1
            assert loaded[0].model_path.is_file()
            assert not page.locator(".avatar-inspector").count()
            assert not errors
            browser.close()
    finally:
        server.stop()
