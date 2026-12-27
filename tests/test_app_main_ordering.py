"""Regression tests for app.main() startup ordering.

Commit 24c7b78 (PR #40) replaced a raw state-file read in ``main()`` with
``pet._read_pet_state()`` but left the call *above* ``pet = Pet(...)``.  Since
``pet`` is assigned later in the same function, Python treats it as a local
variable and every launch of that code raises ``UnboundLocalError`` before the
GUI can start.  The existing test-suite never invoked ``main()`` because it is
the GUI entry point, so the break survived several merges.

Two checks guard the invariant:

* a fast AST check that ``pet`` is assigned before its first direct use in
  ``main()``;
* a headless subprocess smoke test that calls ``main()`` with fake Qt,
  companion, audio, and I/O objects, then stops at a fake ``app.exec()``.  It
  exercises the real ``main()`` body end to end without a display, audio
  device, model download, or real user state.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _main_direct_events(tree: ast.Module, name: str) -> list[tuple[int, int, str]]:
    """Return direct ``name`` load/store events inside ``main()``.

    Nested functions/lambdas are skipped because their bodies run later; this
    check is about the straight-line execution of ``main()`` itself.
    """
    main = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    events: list[tuple[int, int, str]] = []

    def visit(node: ast.AST) -> None:
        if node is not main and isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            return
        if isinstance(node, ast.Name) and node.id == name:
            kind = "store" if isinstance(node.ctx, (ast.Store, ast.Del)) else "load"
            events.append((node.lineno, node.col_offset, kind))
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(main)
    events.sort()
    return events


def test_main_assigns_pet_before_first_use():
    source = (ROOT / "src" / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="src/app.py")

    main = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    direct_globals = {
        name
        for node in ast.walk(main)
        if isinstance(node, ast.Global)
        for name in node.names
    }
    assert "pet" not in direct_globals, (
        "main() declares pet global; this ordering check expects a local pet"
    )

    events = _main_direct_events(tree, "pet")
    assert events, "main() no longer references pet"
    assert any(kind == "store" for _, _, kind in events), "main() never assigns pet"
    assert any(kind == "load" for _, _, kind in events), "main() never uses pet"
    first_line, _, first_kind = events[0]
    assert first_kind == "store", (
        f"main() uses local 'pet' at line {first_line} before assigning it; "
        "this would raise UnboundLocalError on launch"
    )


_MAIN_SMOKE_SCRIPT = r"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

root = Path(os.environ["MAIN_SMOKE_ROOT"])
tmp = Path(os.environ["MAIN_SMOKE_TMP"])
sys.path.insert(0, str(root / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.pop("EVELYN_HANDLE_DEBUG", None)
sys.argv = ["app.py"]

import app

events = []


class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class FakeBus:
    def __init__(self):
        for name in (
            "start", "text", "mood", "body", "end", "status", "proact",
            "typing", "listening", "vision", "voice_issue", "notice",
            "textinput",
        ):
            setattr(self, name, FakeSignal())


class FakeConfig:
    def __init__(self, config_dir=None, state_dir=None):
        self.config_dir = Path(config_dir or (tmp / "config"))
        self.state_dir = Path(state_dir or (tmp / "state"))
        self.persona = {"name": "Smoke Test"}
        self.proactive_idle_minutes = 10

    def pick_greeting(self):
        return ""


class FakeSpeaker:
    enabled = True
    volume = 0.7

    def __init__(self):
        self.on_sentence_start = None

    def set_volume(self, value):
        self.volume = float(value)

    def announce_voice_setup(self):
        pass

    def say(self, *args, **kwargs):
        pass

    def stop(self):
        pass

    def is_playing(self):
        return False

    def shutdown(self, **kwargs):
        pass


class FakeMemory:
    def set_notice_callback(self, callback):
        pass


class FakeCompanion:
    def __init__(self, config, bus):
        events.append("companion_created")
        self.config = config
        self.bus = bus
        self.speaker = FakeSpeaker()
        self.memory = FakeMemory()
        self.model = SimpleNamespace(model_name="fake")
        self.vector_store = None
        self.wake_detector = None
        self.vision = None
        self.interrupt_monitor = None

    def start_turn(self):
        pass

    def shutdown(self, timeout=None):
        events.append("companion_shutdown")


class FakeFace:
    pass


class FakePet:
    def __init__(self, on_click):
        events.append("pet_created")
        self.on_click = on_click
        self._notify_user = lambda message: None
        self._control_panel_opener = None
        self.face = FakeFace()
        self.face_size = 400
        self._has_renderer = False
        self.behavior_state = None

    def _read_pet_state(self):
        events.append("pet_state_read")
        return {}

    def _write_pet_state(self, state, label="state"):
        events.append("pet_state_write")
        return True

    def save_position(self):
        return True

    def restore_position(self, screen):
        events.append("pet_restore_position")

    def show(self):
        events.append("pet_shown")

    def open_control_panel(self):
        pass

    def stop_timers(self):
        events.append("pet_stop_timers")

    def _is_vrm(self):
        return False

    # Bus slots connected by main().
    def on_start(self):
        pass

    def on_text(self, *args):
        pass

    def on_mood(self, *args):
        pass

    def on_end(self):
        pass

    def on_status(self, *args):
        pass

    def on_vision_flash(self, *args):
        pass

    def on_voice_issue(self, *args):
        pass

    def on_notice(self, *args):
        pass

    def on_typing(self, *args):
        pass

    def on_proactive(self, *args):
        pass

    def on_listening(self, *args):
        pass

    def prompt_text_input(self, *args):
        pass

    def on_body(self, *args):
        pass


class FakeProactive:
    def __init__(self, companion, minutes):
        pass

    def reset(self):
        pass

    def stop(self):
        pass

    def set_interval_minutes(self, value):
        pass


class FakeApp:
    def __init__(self, argv):
        self.argv = argv

    def setQuitOnLastWindowClosed(self, value):
        pass

    def primaryScreen(self):
        return None

    def exec(self):
        events.append("app_exec")
        return 0

    def quit(self):
        pass


class FakeAction:
    def __init__(self, *args, **kwargs):
        self._checked = False
        self.toggled = FakeSignal()

    def setChecked(self, value):
        self._checked = bool(value)


class FakeMenu:
    def __init__(self, *args, **kwargs):
        self.actions = []

    def addAction(self, *args, **kwargs):
        action = args[0] if args else FakeAction()
        if not isinstance(action, FakeAction):
            action = FakeAction(*args, **kwargs)
        self.actions.append(action)
        return action

    def addSeparator(self):
        pass

    def addMenu(self, label):
        menu = FakeMenu()
        self.actions.append(menu)
        return menu


class FakeTrayIcon:
    MessageIcon = SimpleNamespace(Information=0)

    def __init__(self, icon, parent):
        self.icon = icon
        self.parent = parent

    def setContextMenu(self, menu):
        pass

    def show(self):
        pass

    def showMessage(self, *args, **kwargs):
        pass


# Replace hardware/IO/GUI boundaries; keep main(), Bus wiring, shutdown
# coordination, and the real startup control flow.
app.ensure_env_keys = lambda root: None
app.Bus = FakeBus
app.Config = FakeConfig
app.PetCompanion = FakeCompanion
app.Pet = FakePet
app.ProactiveTimer = FakeProactive
app.QApplication = FakeApp
app.QAction = FakeAction
app.QMenu = FakeMenu
app.QSystemTrayIcon = FakeTrayIcon
app.QIcon = lambda *args, **kwargs: None
app.load_pixmap = lambda *args, **kwargs: None
app._ui_art.configure = lambda **kwargs: None
app.stop_tqdm_monitor = lambda *args, **kwargs: True
app.shutdown_webengine = lambda *args, **kwargs: True
app.shutdown_keyboard = lambda *args, **kwargs: True
app.prepare_keyboard = lambda *args, **kwargs: None
app._KEYBOARD_AVAILABLE = False
app._TEXT_INPUT_CFG = None
app._VISION_CFG = None
app._interruption_cfg = None
app._FACE_RENDERER = "sprite"

import vision.screen_capture as screen_capture

screen_capture.find_hotkey_collisions = lambda mapping: []

try:
    app.main()
except SystemExit as exc:
    exit_code = exc.code
else:
    raise AssertionError("main() returned without reaching sys.exit()")

assert exit_code == 0, f"main() exited with {exit_code!r}"
assert "pet_created" in events, events
assert events.index("pet_created") < events.index("pet_state_read"), events
assert "app_exec" in events, events
assert "pet_stop_timers" in events, events
print("MAIN_SMOKE_OK " + ",".join(events))
"""


def test_main_runs_end_to_end_with_fake_headless_dependencies(tmp_path):
    env = dict(os.environ)
    env["MAIN_SMOKE_ROOT"] = str(ROOT)
    env["MAIN_SMOKE_TMP"] = str(tmp_path)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["SDL_AUDIODRIVER"] = "dummy"
    env.pop("EVELYN_HANDLE_DEBUG", None)
    result = subprocess.run(
        [sys.executable, "-c", _MAIN_SMOKE_SCRIPT],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    assert "MAIN_SMOKE_OK" in result.stdout
    assert "pet_created" in result.stdout
