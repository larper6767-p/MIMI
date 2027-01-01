"""Local VRM catalog. Called only from the panel's HTTP worker threads."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import shutil
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from avatar.config import load_avatar_config, write_avatar_config
from avatar.factory import _resolve_vrm_model_path
from avatar.vrm_models import MAX_VRM_BYTES, validate_vrm, _read_glb_json
from avatar.vrm_models import ImportedVrm, load_profile, profile_path_for
from core.atomic import atomic_write_text

_lock = threading.RLock()


def _portrait(doc, block, path):
    """Read just the embedded VRM portrait and limit its size before sending it to Qt."""
    try:
        from PIL import Image

        meta = block.get("meta", {})
        if "thumbnailImage" in meta:
            image_id = meta["thumbnailImage"]
        elif "texture" in meta:
            texture = meta["texture"]
            if texture < 0:
                return None
            image_id = doc["textures"][texture]["source"]
        else:
            return None
        view = doc["bufferViews"][doc["images"][image_id]["bufferView"]]
        offset = view.get("byteOffset", 0)
        size = view["byteLength"]
        if view.get("buffer", 0) != 0 or offset < 0 or not 0 < size <= 8 * 1024 * 1024:
            return None
        with path.open("rb") as stream:
            stream.seek(12)
            json_size = struct.unpack("<I", stream.read(4))[0]
            stream.seek(20 + json_size)
            length, kind = struct.unpack("<I4s", stream.read(8))
            if kind != b"BIN\x00" or offset + size > length:
                return None
            stream.seek(offset, 1)
            raw = stream.read(size)
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > 4096 * 4096:
                return None
            image.thumbnail((112, 112))
            out = io.BytesIO()
            image.convert("RGB").save(out, format="JPEG", quality=86)
            return base64.b64encode(out.getvalue()).decode("ascii")
    except (ImportError, KeyError, IndexError, TypeError, ValueError, OSError, struct.error):
        return None


class ModelLibrary:
    def __init__(self, root, activate=None, current=None):
        self.root = Path(root).resolve()
        self.config = self.root / "config"
        cfg = load_avatar_config(self.config)
        folder = Path(cfg.get("library_dir") or "characters/library").expanduser()
        self.folder = (self.root / folder).resolve()
        self.builtin = _resolve_vrm_model_path({"root": self.root})
        self.index = self.folder / "library.json"
        self.activate = activate
        self.current = current
        self.pending = None
        self.pending_until = 0.0
        self._builtin_info = None

    def _read(self):
        if not self.index.exists():
            return {}
        rows = json.loads(self.index.read_text(encoding="utf8"))
        if not isinstance(rows, dict) or any(
            not re.fullmatch("[a-f0-9]{40}", key) or not isinstance(row, dict)
            for key, row in rows.items()
        ):
            raise ValueError("Invalid model library index.")
        return rows

    def _save(self, rows):
        atomic_write_text(self.index, json.dumps(rows, ensure_ascii=False, indent=2))

    def _path(self, key):
        if key == "builtin":
            return self.builtin
        path = self.folder / f"{key}.vrm"
        if not re.fullmatch("[a-f0-9]{40}", key) or path.is_symlink():
            raise ValueError("Invalid library entry.")
        return path

    @staticmethod
    def _metadata(info, filename, added):
        doc = _read_glb_json(info.path)
        if not isinstance(doc.get("asset"), dict) or doc["asset"].get("version") != "2.0":
            raise ValueError("The model needs glTF 2.0 metadata.")
        ext = "VRMC_vrm" if info.vrm_version == "1" else "VRM"
        extensions = doc.get("extensions")
        if not isinstance(extensions, dict) or not isinstance(extensions.get(ext), dict):
            raise ValueError("Missing VRM metadata block.")
        # An extension declaration alone also matches metadata-only GLBs.
        block = extensions[ext]
        human = block.get("humanoid")
        bones = human.get("humanBones") if isinstance(human, dict) else None
        nodes = doc.get("nodes")
        if not isinstance(nodes, list) or not nodes or not isinstance(bones, (list, dict)) or not bones:
            raise ValueError("The VRM has no humanoid skeleton.")
        if isinstance(bones, list):
            bones = {bone.get("bone"): bone for bone in bones if isinstance(bone, dict)}
        if "hips" not in bones or "head" not in bones:
            raise ValueError("Missing required hips or head bones.")
        for bone in bones.values():
            node = bone.get("node") if isinstance(bone, dict) else None
            if type(node) is not int or not 0 <= node < len(nodes):
                raise ValueError("Invalid VRM bone reference.")
        meshes = doc.get("meshes")
        if not isinstance(meshes, list) or not meshes:
            raise ValueError("The model has no mesh.")
        for mesh in meshes:
            primitives = mesh.get("primitives") if isinstance(mesh, dict) else None
            if not isinstance(primitives, list) or not primitives:
                raise ValueError("The VRM contains an empty mesh.")
        if not doc.get("buffers"):
            raise ValueError("The VRM contains no geometry buffer.")
        with info.path.open("rb") as handle:
            handle.seek(8)
            declared, json_length = struct.unpack("<II", handle.read(8))
            if declared != info.size or 20 + json_length > declared:
                raise ValueError("Invalid VRM container length.")
            buffers = doc.get("buffers", [])
            if not isinstance(buffers, list) or any(not isinstance(buf, dict) for buf in buffers):
                raise ValueError("Invalid model buffers.")
            if buffers and not buffers[0].get("uri"):
                handle.seek(20 + json_length)
                header = handle.read(8)
                if len(header) != 8:
                    raise ValueError("Missing VRM binary data.")
                length, kind = struct.unpack("<I4s", header)
                expected = buffers[0].get("byteLength")
                if type(expected) is not int or not 0 < expected <= length:
                    raise ValueError("Invalid VRM buffer length.")
                if kind != b"BIN\x00" or 28 + json_length + length > declared:
                    raise ValueError("Truncated VRM binary data.")
        for kind in ("buffers", "images"):
            items = doc.get(kind, [])
            if not isinstance(items, list):
                raise ValueError("Invalid model resource list.")
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("Invalid model resource.")
                uri = item.get("uri", "")
                if not isinstance(uri, str) or (uri and not uri.lower().startswith("data:")):
                    raise ValueError("The model must include its textures and buffers.")
        return dict(portrait=_portrait(doc, extensions[ext], info.path),
                    name=info.title[:160], filename=filename, size=info.size,
                    version=info.vrm_version, added=added, sha1=info.sha1)

    def _builtin(self):
        if self.builtin.is_file() and self._builtin_info is None:
            info = validate_vrm(self.builtin)
            self._builtin_info = self._metadata(info, self.builtin.name, None)
        return self._builtin_info

    def add(self, stream, length, filename):
        if not filename.lower().endswith(".vrm"):
            raise ValueError("Choose a .vrm file.")
        if not 0 < length <= MAX_VRM_BYTES:
            raise ValueError(f"Choose a nonempty VRM up to {MAX_VRM_BYTES // 1048576} MB.")
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free < length:
            raise ValueError("Insufficient disk space for this model.")
        out = tempfile.NamedTemporaryFile(dir=self.folder, suffix=".vrm", delete=False)
        temp = Path(out.name)
        try:
            with out:
                remaining = length
                while remaining:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("Upload interrupted. Try again.")
                    out.write(chunk)
                    remaining -= len(chunk)
            info = validate_vrm(temp)
            row = self._metadata(info, filename, datetime.now(timezone.utc).isoformat())
            if row["name"] == temp.stem:
                row["name"] = Path(filename).stem
            with _lock:
                rows = self._read()
                if (self._builtin() or {}).get("sha1") == info.sha1:
                    return "Already in your library as the bundled model."
                target = self._path(info.sha1)
                if info.sha1 in rows and target.is_file():
                    return "Already in your library."
                if target.exists():
                    raise ValueError("A file already occupies this library location.")
                rows[info.sha1] = row
                os.replace(temp, target)
                try:
                    self._save(rows)
                except Exception:
                    target.unlink()
                    raise
                return "Added to your library."
        finally:
            temp.unlink(missing_ok=True)

    def state(self):
        with _lock:
            rows = self._read()
            if self._builtin():
                rows = {"builtin": self._builtin_info, **rows}
            cfg = load_avatar_config(self.config)
            default = _resolve_vrm_model_path({**cfg, "root": self.root}).resolve()
            current = self.current() if self.current else None
            def matches(path, candidate):
                if not candidate:
                    return False
                if path == candidate:
                    return True
                # Earlier imports used a digest filename in the profile directory.
                return (path == self.builtin and self._builtin_info is not None
                        and candidate.name == self._builtin_info["sha1"] + ".vrm")

            if current == self.pending or time.monotonic() >= self.pending_until:
                self.pending = None
            return {"models": [
                dict(row, id=key, default=matches(path, default), active=matches(path, current),
                     missing=not path.is_file(), pending=path == self.pending)
                for key, row in rows.items() for path in [self._path(key)]
            ], "canLoad": self.activate is not None}

    def preview(self, key):
        """Read only catalogued VRMs on a panel worker, never an arbitrary path."""
        with _lock:
            row = self._builtin() if key == "builtin" else self._read().get(key)
            if not row:
                raise ValueError("Model no longer in the library.")
            path = self._path(key)
            if not path.is_file() or not 0 < path.stat().st_size <= MAX_VRM_BYTES:
                raise ValueError("Model file is missing or exceeds the size limit.")
        # Release the catalog lock before the large read. Verify the exact bytes
        # sent to the browser so a replaced file cannot bypass import checks.
        with path.open("rb") as source:
            data = source.read(MAX_VRM_BYTES + 1)
        if len(data) != row["size"] or hashlib.sha1(data).hexdigest() != row["sha1"]:
            raise ValueError("Model changed on disk. Import it again.")
        return data

    def action(self, action, key):
        with _lock:
            entry = next((row for row in self.state()["models"] if row["id"] == key), None)
            if entry is None:
                raise ValueError("Model no longer in the library.")
            path = self._path(key)
            if action == "remove":
                if key == "builtin" or entry["default"] or entry["active"] or entry["pending"]:
                    raise ValueError("Choose another active and default model before removing this one.")
                rows = self._read()
                previous = rows.copy()
                del rows[key]
                self._save(rows)
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    self._save(previous)
                    raise
                return "Removed from library."
            info = validate_vrm(path)
            if info.sha1 != entry["sha1"]:
                raise ValueError("Model changed on disk. Import it again.")
            if action == "default":
                cfg = load_avatar_config(self.config)
                cfg["model"] = str(path.relative_to(self.root) if path.is_relative_to(self.root) else path)
                cfg["library_default"] = True
                cfg["renderer"] = "vrm"
                write_avatar_config(self.config, cfg)
                return "Startup model saved."
            if action == "load" and self.activate:
                if self.pending is not None:
                    raise ValueError("Wait for the current model to finish loading.")
                profile = profile_path_for(path, self.root / "characters" / "vrm", sha1=info.sha1)
                imported = ImportedVrm(info, path, profile, load_profile(profile), False)
                self.activate(imported)
                self.pending = path
                self.pending_until = time.monotonic() + 60
                return "Loading model…"
            raise ValueError("Loading requires a running VRM avatar.")
