"""Step 15: validated VRM user models, profiles, and recent-model state.

This module is the trust boundary for files the user drags onto the pet.  It
only reads bytes and parses the GLB JSON chunk; it never imports, unpacks, or
executes anything from the file.  Accepted files are copied into the local
``characters/vrm`` library under their SHA-1 name, and per-model calibration /
licence state lives beside them in ``<sha1>.profile.json``.

Everything here is standard-library-only so the validator and profile
round-trips can be tested without Qt, WebEngine, or a real VRM.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import shutil
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_PROFILES_DIR",
    "DEFAULT_RECENT_PATH",
    "MAX_VRM_BYTES",
    "PROFILE_VERSION",
    "TOUCH_ZONE_BONES",
    "ImportedVrm",
    "VrmFileInfo",
    "VrmValidationError",
    "ensure_model_profile",
    "format_license",
    "import_vrm",
    "load_profile",
    "load_recent_models",
    "profile_path_for",
    "remember_recent_model",
    "save_profile",
    "validate_vrm",
]

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROFILES_DIR = _PROJECT_ROOT / "characters" / "vrm"
DEFAULT_RECENT_PATH = _PROJECT_ROOT / "state" / "vrm_recent.json"

MAX_VRM_BYTES = 200 * 1024 * 1024
PROFILE_VERSION = 1

# These are the only public touch zones (Feature 13).  The mapping deliberately
# uses the nearest humanoid bone reported by the page; the head's upper cap is
# the pat zone, while the neck / upper torso is the face zone.
TOUCH_ZONE_BONES: dict[str, str] = {
    "head": "head",
    "leftEye": "head",
    "rightEye": "head",
    "jaw": "face",
    "neck": "face",
    "upperChest": "face",
    "chest": "face",
    "spine": "face",
    "hips": "face",
    "leftShoulder": "shoulders",
    "rightShoulder": "shoulders",
    "leftUpperArm": "shoulders",
    "rightUpperArm": "shoulders",
    "leftLowerArm": "shoulders",
    "rightLowerArm": "shoulders",
    "leftHand": "shoulders",
    "rightHand": "shoulders",
}

_GLB_MAGIC = b"glTF"
_GLB_JSON_CHUNK = 0x4E4F534A  # "JSON" little-endian
_VRM_EXTENSIONS = frozenset({"VRM", "VRMC_vrm"})


class VrmValidationError(ValueError):
    """A user file was rejected before it could reach the renderer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)


@dataclass(frozen=True)
class VrmFileInfo:
    """Validated metadata for one VRM file."""

    path: Path
    size: int
    sha1: str
    vrm_version: str
    title: str


@dataclass(frozen=True)
class ImportedVrm:
    """A validated source file after it has entered the local library."""

    file: VrmFileInfo
    model_path: Path
    profile_path: Path
    profile: dict[str, Any]
    first_import: bool


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def sha1_file(path: str | Path) -> str:
    """Return the lowercase SHA-1 hex digest of *path*."""
    digest = hashlib.sha1()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_glb_json(path: Path) -> dict[str, Any]:
    """Read only the GLB header and JSON chunk (never the binary payload)."""
    with path.open("rb") as handle:
        header = handle.read(12)
        if len(header) < 12 or header[:4] != _GLB_MAGIC:
            raise VrmValidationError(
                "bad_magic",
                "This is not a glTF/VRM file (the glTF magic bytes are missing).",
            )
        version, declared_length = struct.unpack_from("<II", header, 4)
        if version != 2:
            raise VrmValidationError(
                "unsupported_gltf",
                f"Unsupported glTF container version {version}; VRM needs glTF 2.0.",
            )
        if declared_length < 20:
            raise VrmValidationError(
                "invalid_glb", "The glTF header has an invalid file length."
            )

        offset = 12
        while offset + 8 <= declared_length:
            chunk_header = handle.read(8)
            if len(chunk_header) < 8:
                break
            chunk_length, chunk_type = struct.unpack("<II", chunk_header)
            offset += 8
            if chunk_length > declared_length - offset:
                raise VrmValidationError(
                    "invalid_glb", "A glTF chunk extends past the end of the file."
                )
            if chunk_type == _GLB_JSON_CHUNK:
                raw = handle.read(chunk_length)
                if len(raw) != chunk_length:
                    raise VrmValidationError(
                        "invalid_glb", "The glTF JSON chunk is truncated."
                    )
                try:
                    text = raw.rstrip(b" \t\r\n\x00").decode(
                        "utf-8", errors="strict"
                    )
                    data = json.loads(text)
                except (TypeError, ValueError) as exc:
                    raise VrmValidationError(
                        "invalid_json", f"The glTF JSON chunk is invalid: {exc}"
                    ) from exc
                if not isinstance(data, dict):
                    raise VrmValidationError(
                        "invalid_json", "The glTF JSON chunk must be an object."
                    )
                return data
            if chunk_length:
                handle.seek(chunk_length, os.SEEK_CUR)
            offset += chunk_length

    raise VrmValidationError(
        "missing_json", "The glTF file has no JSON chunk."
    )


def _vrm_metadata(data: Mapping[str, Any]) -> tuple[str, str]:
    """Return ``(vrm_version, title)`` from a glTF JSON document."""
    used = data.get("extensionsUsed")
    extensions = data.get("extensions")
    names: set[str] = set()
    if isinstance(used, (list, tuple)):
        names.update(str(item) for item in used)
    if isinstance(extensions, Mapping):
        names.update(str(key) for key in extensions)

    if "VRMC_vrm" in names:
        version = "1"
        block = extensions.get("VRMC_vrm") if isinstance(extensions, Mapping) else None
    elif "VRM" in names:
        version = "0"
        block = extensions.get("VRM") if isinstance(extensions, Mapping) else None
    else:
        raise VrmValidationError(
            "missing_vrm_extension",
            "This glTF file has no VRM or VRMC_vrm extension, so it is not a VRM.",
        )

    meta = block.get("meta") if isinstance(block, Mapping) else None
    meta = meta if isinstance(meta, Mapping) else {}
    title = str(meta.get("title") or meta.get("name") or "").strip()
    return version, title


def validate_vrm(
    path: str | Path, *, max_bytes: int = MAX_VRM_BYTES
) -> VrmFileInfo:
    """Validate a user-supplied VRM before it is copied or loaded.

    Checks, in order: regular file, size <= ``max_bytes``, glTF magic/container,
    parseable JSON chunk, and the presence of ``VRM`` or ``VRMC_vrm``.  The
    returned ``VrmFileInfo`` includes the SHA-1 used for the local library name.
    """
    source = Path(path).expanduser()
    try:
        source = source.resolve()
    except OSError:
        pass
    if not source.is_file():
        raise VrmValidationError(
            "not_found", f"Model file not found: {source}"
        )
    if source.suffix.lower() != ".vrm":
        raise VrmValidationError(
            "not_vrm_file", f"Not a .vrm file: {source.name}"
        )
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise VrmValidationError(
            "not_readable", f"Could not read the model file: {exc}"
        ) from exc
    if size <= 0:
        raise VrmValidationError("empty", "The model file is empty.")
    if size > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise VrmValidationError(
            "too_large",
            f"The model is {size / (1024 * 1024):.1f} MB; "
            f"the limit is {limit_mb} MB.",
        )

    data = _read_glb_json(source)
    version, title = _vrm_metadata(data)
    return VrmFileInfo(
        path=source,
        size=size,
        sha1=sha1_file(source),
        vrm_version=version,
        title=title or source.stem,
    )


def profile_path_for(
    model_path: str | Path,
    profiles_dir: str | Path | None = None,
    *,
    sha1: str | None = None,
) -> Path:
    """Return the profile path for *model_path* inside the local library."""
    directory = Path(profiles_dir) if profiles_dir is not None else DEFAULT_PROFILES_DIR
    digest = sha1 or sha1_file(model_path)
    return directory / f"{digest}.profile.json"


def load_profile(path: str | Path | None) -> dict[str, Any]:
    """Load a profile, returning an empty mapping when it is absent/broken."""
    if path is None:
        return {}
    profile_path = Path(path)
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError) as exc:
        if profile_path.exists():
            logger.warning("[vrm] could not read profile %s: %s", profile_path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)


def save_profile(path: str | Path, profile: Mapping[str, Any]) -> Path:
    """Atomically write a profile JSON document."""
    profile_path = Path(path)
    _write_json_atomic(profile_path, profile)
    return profile_path


def ensure_model_profile(
    model_path: str | Path,
    profiles_dir: str | Path | None = None,
    *,
    sha1: str | None = None,
) -> tuple[Path, dict[str, Any], bool]:
    """Return ``(profile_path, profile, existed)`` for an already-local model."""
    model = Path(model_path).expanduser()
    digest = sha1 or sha1_file(model)
    profile_path = profile_path_for(model, profiles_dir, sha1=digest)
    existed = profile_path.is_file()
    return profile_path, load_profile(profile_path), existed


def _profile_for_import(
    info: VrmFileInfo, target: Path, existing: Mapping[str, Any]
) -> dict[str, Any]:
    profile = dict(existing)
    profile.update(
        {
            "version": PROFILE_VERSION,
            "sha1": info.sha1,
            "source_name": info.path.name,
            "model_file": target.name,
            "size": info.size,
            "vrm_version": info.vrm_version,
            "title": info.title,
            "imported_at": str(profile.get("imported_at") or _now_iso()),
        }
    )
    return profile


def import_vrm(
    source: str | Path,
    library_dir: str | Path | None = None,
) -> ImportedVrm:
    """Validate *source*, copy it into the local library, and update its profile.

    A source that is already the library copy is accepted without a second
    copy.  The returned profile is already persisted so the caller can read it
    back before the asynchronous page load finishes.
    """
    info = validate_vrm(source)
    library = (
        Path(library_dir).expanduser().resolve()
        if library_dir is not None
        else DEFAULT_PROFILES_DIR
    )
    library.mkdir(parents=True, exist_ok=True)
    target = library / f"{info.sha1}.vrm"
    first_import = not target.is_file()

    if info.path != target and first_import:
        tmp = target.with_name(target.name + ".tmp")
        shutil.copyfile(info.path, tmp)
        os.replace(tmp, target)
    elif info.path != target and not target.is_file():  # pragma: no cover
        raise VrmValidationError("copy_failed", "Could not copy the model file.")

    profile_path = library / f"{info.sha1}.profile.json"
    profile = _profile_for_import(info, target, load_profile(profile_path))
    save_profile(profile_path, profile)
    return ImportedVrm(
        file=info,
        model_path=target,
        profile_path=profile_path,
        profile=profile,
        first_import=first_import,
    )


def load_recent_models(path: str | Path | None = None) -> list[str]:
    """Return recent model paths, newest first, without duplicate entries."""
    state_path = Path(path) if path is not None else DEFAULT_RECENT_PATH
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return []
    entries = data.get("models") if isinstance(data, Mapping) else data
    if not isinstance(entries, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, str) or not entry:
            continue
        key = os.path.normcase(entry)
        if key in seen:
            continue
        seen.add(key)
        out.append(entry)
    return out


def remember_recent_model(
    path: str | Path | None,
    model_path: str | Path,
    *,
    max_items: int = 8,
) -> list[str]:
    """Put *model_path* first in the recent list and persist it."""
    state_path = Path(path) if path is not None else DEFAULT_RECENT_PATH
    target = str(Path(model_path).expanduser().resolve())
    entries = [target]
    target_key = os.path.normcase(target)
    for entry in load_recent_models(state_path):
        if os.path.normcase(entry) == target_key:
            continue
        entries.append(entry)
        if len(entries) >= max_items:
            break
    _write_json_atomic(state_path, {"version": 1, "models": entries})
    return entries


def format_license(
    license_info: Mapping[str, Any] | None,
    *,
    title: str = "",
) -> str:
    """Format VRM licence metadata for the first-load speech bubble."""
    info = license_info if isinstance(license_info, Mapping) else {}
    if not info:
        return "Licence: not provided by this model."
    author = str(info.get("author") or info.get("authors") or "unknown")
    commercial = str(info.get("commercialUsage") or "unspecified")
    avatar = str(info.get("avatarPermission") or "unspecified")
    redistribution = "allowed" if info.get("allowRedistribution") else "not allowed"
    modification = str(info.get("modification") or "unspecified")
    credit = str(info.get("creditNotation") or "unspecified")
    violent = "allowed" if info.get("violent") else "not allowed"
    sexual = "allowed" if info.get("sexual") else "not allowed"

    lines = [f"Licence: {title}" if title else "Licence"]
    lines.append(f"Author: {author}")
    lines.append(f"Allowed uses: {commercial}; avatar: {avatar}")
    lines.append(f"Redistribution: {redistribution}; modification: {modification}")
    lines.append(f"Credit: {credit}")
    lines.append(f"Violent content: {violent}; sexual content: {sexual}")
    url = str(info.get("licenseUrl") or "").strip()
    if url:
        lines.append(url)
    return "\n".join(lines)
