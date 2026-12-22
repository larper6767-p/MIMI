"""Small atomic file-write helpers shared by the config layers.

A settings panel can be open while the pet is running, so every JSON/config
write must never leave a half-written file behind.  ``os.replace`` is atomic on
Windows and POSIX when the temporary file lives in the same directory.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

__all__ = ["atomic_write_json", "atomic_write_text"]


def atomic_write_text(path: str | Path, text: str) -> Path:
    """Write *text* to *path* via a sibling temp file and ``os.replace``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(
    path: str | Path, data: Mapping[str, Any] | list[Any]
) -> Path:
    """Serialise *data* with the project's stable JSON formatting, atomically."""
    text = json.dumps(
        data, indent=2, ensure_ascii=False, allow_nan=False
    ) + "\n"
    return atomic_write_text(path, text)
