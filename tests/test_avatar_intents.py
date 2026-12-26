"""Step 1/20 tests: pure renderer-neutral avatar intent vocabulary.

No Qt, OpenGL, or browser-runtime imports are allowed here; the subprocess test
at the bottom enforces that for the pure modules.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar import intents  # noqa: E402

def test_intent_vocabulary_is_complete() -> None:
    names = intents.all_intents()
    assert len(names) == 23
    assert len(set(names)) == 23
    assert names == tuple(intents.INTENTS)
    for name in names:
        spec = intents.intent_spec(name)
        assert spec is not None
        assert spec.min_value <= spec.max_value
        assert spec.unit
    assert intents.intent_spec("nope") is None


def test_intent_ranges_document_the_decision() -> None:
    assert intents.INTENTS[intents.HEAD_YAW].min_value == -30.0
    assert intents.INTENTS[intents.HEAD_YAW].max_value == 30.0
    assert intents.INTENTS[intents.BODY_YAW].min_value == -10.0
    assert intents.INTENTS[intents.BODY_YAW].max_value == 10.0
    assert intents.INTENTS[intents.EYES_X].min_value == -1.0
    assert intents.INTENTS[intents.EYES_X].max_value == 1.0
    assert intents.INTENTS[intents.EYE_LEFT_OPEN].min_value == 0.0
    assert intents.INTENTS[intents.EYE_LEFT_OPEN].max_value == 1.9
    assert intents.INTENTS[intents.MOUTH_SMILE].min_value == -1.0
    assert intents.INTENTS[intents.MOUTH_SMILE].max_value == 1.0


def test_clamping() -> None:
    assert intents.clamp_intent(intents.HEAD_YAW, 99.0) == 30.0
    assert intents.clamp_intent(intents.HEAD_YAW, -99.0) == -30.0
    assert intents.clamp_intent(intents.EYES_X, 2.0) == 1.0
    assert intents.clamp_intent(intents.EYES_X, -2.0) == -1.0
    assert intents.clamp_intent(intents.EYE_LEFT_OPEN, -1.0) == 0.0
    assert intents.clamp_intent(intents.EYE_LEFT_OPEN, 9.0) == 1.9
    assert intents.clamp_intent(intents.MOUTH_SMILE, -9.0) == -1.0
    # Unknown names are returned unchanged; renderer maps drop them.
    assert intents.clamp_intent("nope", 99.0) == 99.0


def test_raw_live2d_escape_hatch_is_removed() -> None:
    for name in ("raw_name", "is_raw", "raw_param", "RAW_PREFIX"):
        assert not hasattr(intents, name), name


def test_pure_modules_do_not_import_qt_or_browser_runtime() -> None:
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
        "import avatar.intents, avatar.vrm_map; "
        "bad = [m for m in ('PySide6', 'OpenGL', 'playwright') if m in sys.modules]; "
        "assert not bad, bad"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
