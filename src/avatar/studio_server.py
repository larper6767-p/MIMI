"""Local web server for the Step 17 Web Studio.

Serves the standalone Studio page, the body spec/hand-pose data, pose-library
files, and a validated-model upload endpoint on ``127.0.0.1`` only.  No remote
URLs and no third-party server.  The tray's "Open Studio" action and
``tools/studio.py`` both call :func:`open_studio`.

The upload endpoint runs the same :func:`avatar.vrm_models.validate_vrm` checks
as the pet's model picker, then streams the bytes back to the page from a
temporary location.  The Studio never reads arbitrary paths from the browser.
"""

from __future__ import annotations

import json
import logging
import math
import re
import tempfile
import threading
import uuid
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import unquote, urlparse

from avatar.body_spec import (
    BodySpecError,
    body_spec_prompt,
    load_body_spec,
    validate_pose,
    validate_timeline,
)
from avatar.vrm_animations import VrmAnimationError, load_animation_manifest
from avatar.vrm_gestures import VrmGestureError, load_gesture_manifest
from avatar.vrm_hands import HandPoseError, load_hand_poses
from avatar.vrm_map import load_vrm_map
from avatar.vrm_models import MAX_VRM_BYTES, VrmValidationError, validate_vrm
from avatar.vrm_moods import face_safe_weights, load_vrm_moods

__all__ = [
    "StudioServer",
    "open_studio",
    "StudioError",
    "PHOTO_BOOTH_MODE",
]

logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_POSE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")
_MAX_JSON_BYTES = 2 * 1024 * 1024
PHOTO_BOOTH_MODE = "photo-booth"
_MODE_ALIASES = {
    "studio": "studio",
    "": "studio",
    "photo-booth": PHOTO_BOOTH_MODE,
    "photo_booth": PHOTO_BOOTH_MODE,
    "photobooth": PHOTO_BOOTH_MODE,
}


class StudioError(ValueError):
    """A Studio request is invalid."""


def _read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _pose_library(root: Path) -> list[dict[str, Any]]:
    folder = root / "assets" / "poses"
    entries: list[dict[str, Any]] = []
    if not folder.is_dir():
        return entries
    for path in sorted(folder.glob("*.json")):
        try:
            data = _read_json_file(path)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("[studio] skipping pose %s: %s", path.name, exc)
            continue
        if not isinstance(data, Mapping):
            continue
        entries.append(
            {
                "filename": path.name,
                "name": str(data.get("name") or path.stem),
                "tags": list(data.get("tags") or []),
                "description": str(data.get("description") or ""),
                "when_to_use": str(data.get("when_to_use") or ""),
                "kind": "timeline" if "keys" in data else "pose",
            }
        )
    return entries


def _clip_label(name: str) -> str:
    return " ".join(part.capitalize() for part in name.replace("-", "_").split("_"))


def _root_body_inputs(root: Path) -> tuple[dict[str, Any], Any]:
    spec_path = root / "config" / "body_spec.json"
    hand_path = root / "config" / "vrm_hand_poses.json"
    spec = load_body_spec(spec_path if spec_path.is_file() else None)
    hands = load_hand_poses(hand_path if hand_path.is_file() else None)
    return spec, hands


def _photo_booth_catalog(root: Path) -> dict[str, Any]:
    """Validated Photo Booth data: gesture timelines, VRMA clips and moods."""
    gestures: list[dict[str, Any]] = []
    gesture_manifest = root / "assets" / "poses" / "gestures" / "manifest.json"
    if gesture_manifest.is_file():
        try:
            spec, hands = _root_body_inputs(root)
            for gesture in load_gesture_manifest(
                gesture_manifest, spec=spec, hand_library=hands
            ):
                document = gesture.timeline
                gestures.append(
                    {
                        "name": gesture.name,
                        "file": gesture.path.name,
                        "display_name": str(document.get("name") or gesture.name),
                        "description": str(document.get("description") or ""),
                        "kind": gesture.kind,
                        "tags": list(gesture.tags),
                        "aliases": list(gesture.aliases),
                        "duration": float(gesture.duration),
                        "timeline": document,
                    }
                )
        except (VrmGestureError, BodySpecError, HandPoseError, OSError) as exc:
            logger.warning("[studio] could not load gesture catalog: %s", exc)

    clips: list[dict[str, Any]] = []
    animation_manifest = root / "assets" / "animations" / "manifest.json"
    if animation_manifest.is_file():
        try:
            for clip in load_animation_manifest(animation_manifest):
                clips.append(
                    {
                        "name": clip.name,
                        "label": _clip_label(clip.name),
                        "file": clip.path.name,
                        "url": f"/assets/animations/{clip.path.name}",
                        "tags": list(clip.tags),
                        "source": clip.source,
                        "author": clip.author,
                        "license": clip.license,
                    }
                )
        except (VrmAnimationError, OSError) as exc:
            logger.warning("[studio] could not load animation catalog: %s", exc)

    mood_map = load_vrm_moods(root / "config" / "vrm_moods.json")
    moods = [
        {
            "name": mood.name,
            "expressions": dict(mood.expressions),
            "intents": dict(mood.intents),
            "speaking_max_weight": float(mood.speaking_max_weight),
        }
        for mood in mood_map.moods.values()
    ]
    return {
        "gestures": gestures,
        "clips": clips,
        "moods": moods,
        "crossfade_k": float(mood_map.crossfade_k),
        "face_safe": {
            "eye_open_floor": float(mood_map.eye_open_floor),
            "speaking_mouth_budget": float(mood_map.speaking_mouth_budget),
            "idle_mouth_budget": float(mood_map.idle_mouth_budget),
        },
    }


def _optional_string_set(raw: Any, field: str) -> set[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) > 256:
        raise StudioError(f"{field} must be an array of at most 256 names")
    out: set[str] = set()
    for item in raw:
        if isinstance(item, str) and 0 < len(item) <= 64:
            out.add(item)
    return out


def _sanitize_conflicts(raw: Any) -> dict[str, dict[str, float]]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise StudioError("conflicts must be a JSON object")
    if len(raw) > 128:
        raise StudioError("too many conflict entries")
    out: dict[str, dict[str, float]] = {}
    for expression, values in raw.items():
        if (
            not isinstance(expression, str)
            or not expression.strip()
            or len(expression) > 64
            or not isinstance(values, Mapping)
        ):
            continue
        try:
            eye = float(values.get("eye", 0.0))
            mouth = float(values.get("mouth", 0.0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(eye) and math.isfinite(mouth)):
            continue
        out[expression.strip()] = {
            "eye": min(10.0, max(0.0, eye)),
            "mouth": min(10.0, max(0.0, mouth)),
        }
    return out


class StudioServer:
    """A tiny local HTTP server with a bounded, validated API."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
    ) -> None:
        self.root = Path(root) if root is not None else _PROJECT_ROOT
        self.host = host
        self.port = int(port)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._tmp = tempfile.TemporaryDirectory(prefix="evelyn-studio-")
        self._models: dict[str, dict[str, Any]] = {}

    @property
    def url(self) -> str:
        return self.url_for("studio")

    def url_for(self, mode: str = "studio") -> str:
        port = self._httpd.server_address[1] if self._httpd else self.port
        base = f"http://{self.host}:{port}/web/studio/index.html"
        canonical = _MODE_ALIASES.get(str(mode or "studio").strip().lower())
        if canonical is None:
            raise ValueError("mode must be 'studio' or 'photo-booth'")
        return f"{base}?mode={canonical}" if canonical == PHOTO_BOOTH_MODE else base

    @property
    def photo_booth_url(self) -> str:
        return self.url_for(PHOTO_BOOTH_MODE)

    def start(self) -> "StudioServer":
        if self._httpd is not None:
            return self
        server = self

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, directory=str(server.root), **kwargs)

            def log_message(self, fmt: str, *args: Any) -> None:
                logger.debug("[studio] " + fmt, *args)

            def end_headers(self) -> None:
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                super().end_headers()

            def do_GET(self) -> None:  # noqa: N802
                if self._api_get():
                    return
                super().do_GET()

            def do_POST(self) -> None:  # noqa: N802
                if self._api_post():
                    return
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

            def _json(self, status: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(int(status))
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _text(self, status: int, text: str) -> None:
                body = text.encode("utf-8")
                self.send_response(int(status))
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_body(self, limit: int) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    raise StudioError("empty request")
                if length > limit:
                    raise StudioError("request too large")
                return self.rfile.read(length)

            def _api_get(self) -> bool:
                path = unquote(urlparse(self.path).path)
                if path == "/api/health":
                    self._json(HTTPStatus.OK, {"ok": True, "root": str(server.root)})
                    return True
                if path == "/api/body_spec":
                    try:
                        spec = load_body_spec()
                        hands = load_hand_poses()
                    except (BodySpecError, HandPoseError) as exc:
                        self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                        return True
                    self._json(
                        HTTPStatus.OK,
                        {
                            "spec": spec,
                            "hand_poses": {
                                "poses": {k: dict(v) for k, v in hands.poses.items()},
                                "joint_max_deg": dict(hands.joint_max_deg),
                                "axis": hands.axis,
                                "sign": hands.sign,
                            },
                            "prompt": body_spec_prompt(spec),
                            "rest_pose": server._rest_pose(),
                        },
                    )
                    return True
                if path == "/api/poses":
                    self._json(HTTPStatus.OK, {"poses": _pose_library(server.root)})
                    return True
                if path == "/api/photo_booth":
                    try:
                        payload = _photo_booth_catalog(server.root)
                    except (BodySpecError, HandPoseError, ValueError, OSError) as exc:
                        logger.warning("[studio] photo booth catalog failed: %s", exc)
                        self._json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "catalog_unavailable", "message": str(exc)},
                        )
                        return True
                    self._json(HTTPStatus.OK, payload)
                    return True
                if path.startswith("/api/poses/"):
                    filename = path[len("/api/poses/"):]
                    if not filename.endswith(".json") or not _POSE_NAME.match(filename[:-5]):
                        self._json(HTTPStatus.BAD_REQUEST, {"error": "bad_name"})
                        return True
                    target = (server.root / "assets" / "poses" / filename).resolve()
                    if target.parent != (server.root / "assets" / "poses").resolve():
                        self._json(HTTPStatus.BAD_REQUEST, {"error": "bad_path"})
                        return True
                    try:
                        payload = _read_json_file(target)
                    except (OSError, json.JSONDecodeError):
                        self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                        return True
                    self._json(HTTPStatus.OK, {"filename": filename, "document": payload})
                    return True
                if path.startswith("/api/model/"):
                    token = path[len("/api/model/"):]
                    entry = server._models.get(token)
                    if entry is None:
                        self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                        return True
                    data = entry["bytes"]
                    name = entry["filename"]
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header(
                        "Content-Disposition", f'inline; filename="{name}"'
                    )
                    self.end_headers()
                    self.wfile.write(data)
                    return True
                if path == "/":
                    self.send_response(HTTPStatus.FOUND)
                    self.send_header("Location", "/web/studio/index.html")
                    self.end_headers()
                    return True
                return False

            def _api_post(self) -> bool:
                path = unquote(urlparse(self.path).path)
                if path == "/api/validate":
                    try:
                        data = self._read_body(MAX_VRM_BYTES + 1024)
                    except StudioError as exc:
                        self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return True
                    filename = str(self.headers.get("X-Filename") or "model.vrm")
                    safe = Path(filename).name or "model.vrm"
                    if not safe.lower().endswith(".vrm"):
                        safe += ".vrm"
                    tmp_path = Path(server._tmp.name) / f"{uuid.uuid4().hex}.vrm"
                    try:
                        tmp_path.write_bytes(data)
                        info = validate_vrm(tmp_path)
                    except VrmValidationError as exc:
                        self._json(
                            HTTPStatus.BAD_REQUEST,
                            {"ok": False, "error": exc.code, "message": str(exc)},
                        )
                        return True
                    except OSError as exc:
                        self._json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"ok": False, "error": "io", "message": str(exc)},
                        )
                        return True
                    token = uuid.uuid4().hex
                    server._models[token] = {
                        "bytes": data,
                        "filename": safe,
                        "sha1": info.sha1,
                    }
                    self._json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "url": f"/api/model/{token}",
                            "filename": safe,
                            "sha1": info.sha1,
                            "size": len(data),
                        },
                    )
                    return True
                if path == "/api/photo_booth/mood":
                    try:
                        body = json.loads(self._read_body(_MAX_JSON_BYTES))
                    except (StudioError, json.JSONDecodeError) as exc:
                        self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return True
                    try:
                        result = server._resolve_photo_booth_mood(body)
                    except StudioError as exc:
                        self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return True
                    except (OSError, ValueError) as exc:
                        logger.warning("[studio] mood resolve failed: %s", exc)
                        self._json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "mood_unavailable", "message": str(exc)},
                        )
                        return True
                    self._json(HTTPStatus.OK, result)
                    return True
                if path == "/api/poses":
                    try:
                        body = json.loads(self._read_body(_MAX_JSON_BYTES))
                    except (StudioError, json.JSONDecodeError) as exc:
                        self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return True
                    try:
                        result = server._save_pose(body)
                    except StudioError as exc:
                        self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return True
                    self._json(HTTPStatus.OK, result)
                    return True
                return False

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="evelyn-studio",
            daemon=True,
        )
        self._thread.start()
        logger.info("[studio] serving %s at %s", self.root, self.url)
        return self

    def _rest_pose(self) -> dict[str, dict[str, float]]:
        try:
            data = _read_json_file(self.root / "config" / "avatar_maps" / "vrm.json")
        except (OSError, json.JSONDecodeError):
            return {}
        rest = data.get("rest_pose") if isinstance(data, Mapping) else None
        if not isinstance(rest, Mapping):
            return {}
        out: dict[str, dict[str, float]] = {}
        for bone, axes in rest.items():
            if not isinstance(bone, str) or bone.startswith("_"):
                continue
            if not isinstance(axes, Mapping):
                continue
            converted: dict[str, float] = {}
            for axis, value in axes.items():
                if axis in ("x", "y", "z"):
                    try:
                        converted[axis] = float(value)
                    except (TypeError, ValueError):
                        continue
            if converted:
                out[bone] = converted
        return out

    def _photo_booth_mood_path(self) -> Path:
        return self.root / "config" / "vrm_moods.json"

    def _resolve_photo_booth_mood(self, body: Any) -> dict[str, Any]:
        """Reuse the main app's mood -> face-safe weights -> intent pose path."""
        if not isinstance(body, Mapping):
            raise StudioError("body must be a JSON object")
        raw_name = body.get("mood")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise StudioError("mood must be a non-empty name")
        name = raw_name.strip().lower()
        if len(name) > 64:
            raise StudioError("mood name is too long")
        mood_map = load_vrm_moods(self._photo_booth_mood_path())
        spec = mood_map.spec(name)
        if spec is None:
            raise StudioError(f"unknown mood: {name}")
        conflicts = _sanitize_conflicts(body.get("conflicts"))
        weights = face_safe_weights(
            spec,
            conflicts,
            speaking=False,
            eye_open_floor=mood_map.eye_open_floor,
            speaking_mouth_budget=mood_map.speaking_mouth_budget,
            idle_mouth_budget=mood_map.idle_mouth_budget,
        )
        expressions = _optional_string_set(body.get("expressions"), "expressions")
        bones = _optional_string_set(
            body.get("humanoid_bones", body.get("bones")), "humanoid_bones"
        )
        has_lookat = bool(body.get("has_lookat", False))
        vrm_map = load_vrm_map(self.root / "config" / "avatar_maps" / "vrm.json")
        pose = vrm_map.intents_to_pose(
            additive=spec.intents,
            humanoid_bones=bones,
            expressions=expressions,
            has_lookat=has_lookat,
            expression_layer=weights,
        )
        return {
            "ok": True,
            "mood": spec.name,
            "pose": pose.to_dict(),
            "face_safe_expressions": dict(weights),
            "crossfade_k": float(mood_map.crossfade_k),
        }

    def _save_pose(self, body: Any) -> dict[str, Any]:
        if not isinstance(body, Mapping):
            raise StudioError("body must be a JSON object")
        document = body.get("document")
        if not isinstance(document, Mapping):
            raise StudioError("document must be a JSON object")
        raw_name = str(body.get("filename") or document.get("name") or "pose")
        name = raw_name.strip()
        if name.lower().endswith(".json"):
            name = name[:-5]
        if not _POSE_NAME.match(name):
            raise StudioError("filename must be 1-64 letters, digits, spaces, _ or -")
        filename = name if name.endswith(".json") else f"{name}.json"
        if len(filename) > 69:
            raise StudioError("filename is too long")
        spec = load_body_spec()
        hands = load_hand_poses()
        if "keys" in document:
            clean, warnings = validate_timeline(
                document, spec, hand_library=hands
            )
            kind = "timeline"
        else:
            clean, warnings = validate_pose(document, spec, hand_library=hands)
            kind = "pose"
        for key in ("name", "description", "when_to_use", "tags"):
            if key in document:
                clean[key] = document[key]
        clean["version"] = 1
        target = (self.root / "assets" / "poses" / filename).resolve()
        folder = (self.root / "assets" / "poses").resolve()
        if target.parent != folder:
            raise StudioError("bad path")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(clean, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return {
            "ok": True,
            "filename": filename,
            "kind": kind,
            "warnings": warnings,
        }

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._models.clear()
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def __enter__(self) -> "StudioServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()


_SERVER: StudioServer | None = None


def open_studio(
    root: str | Path | None = None,
    *,
    browse: bool = True,
    port: int = 0,
    mode: str = "studio",
) -> StudioServer:
    """Start (or reuse) the local Studio server and open the system browser."""
    global _SERVER
    if _SERVER is None:
        _SERVER = StudioServer(root, port=port).start()
    url = _SERVER.url_for(mode)
    if browse:
        webbrowser.open(url)
    return _SERVER
