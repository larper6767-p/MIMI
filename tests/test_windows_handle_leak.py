"""Windows USER-object handle regression tests.

The old Live2D-frame retry code scheduled two fresh ``QTimer.singleShot``
objects every 400 ms whenever the VRM renderer could not return a frame
(``visible_frame() -> None``).  Each generation doubled the previous one, so a
process exhausted its 10,000-object USER quota within a few seconds and Qt
spammed ``QEventDispatcherWin32::registerTimer: Failed to create a timer``.

The retry code was removed with Live2D, but this Windows-only test guards the
contract: creating a Pet with a non-measurable renderer and repeating 20 VRM
load/swap completions must not grow the process USER-object count.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.windows, pytest.mark.gui]

ROOT = Path(__file__).resolve().parents[1]

_SCRIPT = r"""
import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

repo = Path(os.environ["HANDLE_TEST_ROOT"])
sys.path.insert(0, str(repo / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.argv = ["app.py"]

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication, QLabel

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32.GetCurrentProcess.argtypes = []
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
user32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
user32.GetGuiResources.restype = wintypes.DWORD
process = kernel32.GetCurrentProcess()


def counts():
    return (
        int(user32.GetGuiResources(process, 1)),
        int(user32.GetGuiResources(process, 0)),
    )


qapp = QApplication.instance() or QApplication(["handle-leak-test"])
import app  # noqa: E402

from core.win_resources import gui_resource_counts  # noqa: E402

assert gui_resource_counts() is not None
assert counts()[0] > 0

tmp = Path(os.environ["HANDLE_TEST_TMP"])
app.STATE_FILE = tmp / "pet_state.json"
app.CONFIG_DIR = tmp / "config"
app._companion_ref = None


class FakeRenderer:
    # A renderer whose frame cannot be measured (old retry trigger).
    def __init__(self, parent):
        self.parent = parent
        self.widget = QLabel(parent)
        self._moods = ["idle", "joyful"]
        self._scale = 1.0
        self._offset = (0.0, 0.0)

    def known_moods(self):
        return list(self._moods)

    def capabilities(self):
        return SimpleNamespace(moods=list(self._moods), meta={})

    def update_art(self, *args, **kwargs):
        pass

    def visible_frame(self, *args, **kwargs):
        return None

    def get_model_scale(self):
        return self._scale

    def get_model_offset(self):
        return self._offset

    def set_model_scale(self, value):
        self._scale = float(value)

    def set_model_offset(self, x, y):
        self._offset = (float(x), float(y))

    def swap_model(self, *args, **kwargs):
        return True

    def dispose(self):
        pass

    def apply_frame(self, *args, **kwargs):
        return True

    def px_per_unit(self):
        return None

    def feed_cursor(self, *args, **kwargs):
        pass

    def set_idle_enabled(self, *args, **kwargs):
        pass

    def set_fps(self, *args, **kwargs):
        pass

    def set_behavior_director(self, *args, **kwargs):
        pass

    def set_liveliness(self, *args, **kwargs):
        pass

    def note_speech_start(self, *args, **kwargs):
        pass

    def set_mouth_envelope(self, *args, **kwargs):
        pass

    def clear_mouth_envelope(self, *args, **kwargs):
        pass

    def apply_body_actions(self, *args, **kwargs):
        pass

    def set_intents(self, *args, **kwargs):
        pass

    def play_touch_gesture(self, *args, **kwargs):
        pass

    def play_motion(self, *args, **kwargs):
        return True

    def stop_motion(self):
        pass

    def motion_is_playing(self):
        return False

    def reload_emotions(self):
        pass

    def is_body_enabled(self):
        return True

    def set_body_log_enabled(self, *args, **kwargs):
        pass

    def set_snapshot_publisher(self, *args, **kwargs):
        pass

    def apply_frame_from_rect(self, *args, **kwargs):
        pass


app.create_renderer = lambda cfg, parent=None: FakeRenderer(parent)


def pump(milliseconds):
    end = time.monotonic() + milliseconds / 1000.0
    while time.monotonic() < end:
        qapp.processEvents(QEventLoop.AllEvents, 5)
        time.sleep(0.004)


pet = app.Pet(on_click=lambda: None)
pet.show()
pump(250)
baseline = counts()

# The old retry loop doubled timers every 400 ms, so 2.3 s produced dozens of
# extra USER objects even with no model loaded.
pump(2300)
after_idle = counts()
idle_delta = after_idle[0] - baseline[0]
assert idle_delta <= 10, (
    "USER objects grew while idle: "
    f"{baseline} -> {after_idle} (delta {idle_delta})"
)

caps = SimpleNamespace(moods=["idle", "joyful"], meta={})
imported = SimpleNamespace(
    file=SimpleNamespace(title="FakeModel"),
    model_path=tmp / "fake.vrm",
    profile_path=None,
    profile={},
)
for _ in range(20):
    assert pet._activate_imported_vrm(imported)
    pet._on_vrm_model_loaded(caps)
    pump(15)
pump(400)
after_loads = counts()
load_delta = after_loads[0] - after_idle[0]
assert load_delta <= 10, (
    "USER objects grew over 20 repeated model completions: "
    f"{after_idle} -> {after_loads} (delta {load_delta})"
)

if hasattr(pet, "stop_timers"):
    pet.stop_timers()
pet.close()
pump(150)
print(
    "HANDLE_REGRESSION_OK "
    f"baseline={baseline} idle={after_idle} loads={after_loads}",
    flush=True,
)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows USER objects only")
def test_windows_gui_resource_helper_reports_process_counts():
    src = str(ROOT / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from core.win_resources import (
        available,
        debug_enabled,
        debug_interval_s,
        gui_resource_counts,
        log_gui_resources,
    )

    assert available() is True
    assert debug_interval_s(30.0) > 0
    counts = gui_resource_counts()
    assert counts is not None
    assert counts[0] > 0
    assert counts[1] >= 0
    assert isinstance(debug_enabled(), bool)
    # Logging must never raise regardless of the debug gate.
    assert log_gui_resources("unit test") == counts


@pytest.mark.skipif(sys.platform != "win32", reason="Windows USER objects only")
def test_pet_window_does_not_leak_user_objects_on_idle_or_repeated_loads(tmp_path):
    env = dict(os.environ)
    env["HANDLE_TEST_ROOT"] = str(ROOT)
    env["HANDLE_TEST_TMP"] = str(tmp_path)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["SDL_AUDIODRIVER"] = "dummy"
    env.pop("EVELYN_HANDLE_DEBUG", None)
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    assert "HANDLE_REGRESSION_OK" in result.stdout
    assert "registerTimer" not in result.stderr
