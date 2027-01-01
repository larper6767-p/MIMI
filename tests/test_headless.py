"""Headless Qt tests — run with:
    $env:QT_QPA_PLATFORM="offscreen"; $env:SDL_AUDIODRIVER="dummy"
    python -m pytest tests/test_headless.py -v

Stubs out she, core.*, keyboard so no hardware is needed.
"""
import sys
import types
import os

import pytest

pytestmark = pytest.mark.gui

# ── Stub out heavy deps before any app import ──────────────────────────────────

def _make_stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m

# keyboard
sys.modules["keyboard"] = _make_stub("keyboard",
    add_hotkey=lambda *a, **k: None,
    unhook_all=lambda: None)

# pygame
import unittest.mock as mock
pygame_stub = _make_stub("pygame",
    error=Exception,
    mixer=mock.MagicMock())
pygame_stub.mixer.music.get_busy = mock.MagicMock(return_value=False)
pygame_stub.mixer.music.stop = mock.MagicMock()
pygame_stub.mixer.init = mock.MagicMock()
pygame_stub.mixer.music.set_volume = mock.MagicMock()
sys.modules["pygame"] = pygame_stub

# core.*
class _FakeCfg:
    persona = {"name": "Marin", "system_prompt": "x", "greeting": None,
               "temperature": 0.9, "max_reply_length": 300, "max_tokens": 200,
               "mood_tags": False, "moods": [], "reminder": "",
               "proactive_enabled": False, "proactive_idle_minutes": 10,
               "proactive_messages": [], "closeness_enabled": False,
               "closeness_tiers": {}, "summarize_after": 20}
    sample_rate = 16000; whisper_model = "tiny"; whisper_device = "cpu"
    whisper_compute_type = "int8"; whisper_beam_size = 1; whisper_language = "en"
    whisper_vad_filter = True; whisper_condition_on_previous = False
    preset_voice_id = ""; tts_model = ""; emotion_template = None
    volume = 0.7; voice_speed = 1.0; tts_cache_enabled = False
    tts_cache_max_size = 10; audio_ducking_enabled = False; audio_ducking_volume = 0.3
    vad_threshold_multiplier = 3.0; min_audio_length = 0.5; max_history = 30
    llm_provider = "ollama"; local_model = ""
    wake_word_enabled = False; wake_word = ""; config_dir = None
    closeness_tiers = {}
    def load_memory(self): return []
    def save_memory(self, x): pass
    def reload(self): pass

class _FakeSpeaker:
    enabled = True
    volume = 0.7; speed = 1.0; cache = None
    def say(self, *a, **k): pass
    def stop(self): pass
    def is_playing(self): return False
    def set_volume(self, v): self.volume = v
    def set_speed(self, s): self.speed = s
    def set_emotion_template(self, t): pass
    def set_ducking(self, *a): pass
    def shutdown(self, **k): pass

class _FakeModel:
    temperature = 0.9; max_tokens = 200; repeat_penalty = 1.1; stop = []
    model_name = "fake"
    def get_token_stats(self): return {"prompt": 0, "completion": 0}

class _FakeMemory:
    def build_context_block(self): return ""
    def closeness_score(self): return 0
    def tier_name(self): return "Strangers"
    def get_facts(self): return []
    def log_turn(self, *a): pass
    def after_turn(self): pass
    def load_facts(self, f): pass
    def add_fact(self, f): pass
    def clear_facts(self): pass

class _FakeCompanion:
    config = _FakeCfg()
    speaker = _FakeSpeaker()
    model = _FakeModel()
    memory = _FakeMemory()
    history = []
    wake_detector = None
    turn_lock = __import__("threading").Lock()
    def start_turn(self): pass
    def apply_config(self): pass
    def shutdown(self): pass

# Patch she module
she_stub = _make_stub("she", VoiceCompanion=object)
sys.modules["she"] = she_stub

for mod in ["core.config","core.model","core.audio","core.memory","core.recording",
            "fishaudio","faster_whisper","sounddevice","ollama",
            "dotenv","pycaw","pycaw.pycaw"]:
    sys.modules[mod] = _make_stub(mod,
        Config=_FakeCfg, Speaker=_FakeSpeaker,
        ModelInterface=_FakeModel, MemoryManager=_FakeMemory,
        load_dotenv=lambda *a,**k: None,
        parse_mood_tag=lambda t: (None, t),
        split_sentences=lambda t, min_length=20: [t],
        next_fallback=lambda: "oops",
        record_until_silence=lambda **k: None,
        InterruptMonitor=mock.MagicMock,
        WakeWordDetector=mock.MagicMock,
        WhisperModel=mock.MagicMock,
        FishAudio=mock.MagicMock,
    )

# ── Now import the actual app module ──────────────────────────────────────────
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SDL_AUDIODRIVER"] = "dummy"

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent / "src"))

from PySide6.QtWidgets import QApplication
_app = QApplication.instance() or QApplication(sys.argv[:1])

import app as APP


@pytest.fixture(autouse=True)
def use_offscreen_sprite(monkeypatch):
    """Keep offscreen Pet tests independent of the installed VRM and WebEngine."""
    monkeypatch.setitem(APP._avatar_cfg, "renderer", "sprite")
    monkeypatch.setattr(APP, "_FACE_RENDERER", "sprite")

# ── Tests ─────────────────────────────────────────────────────────────────────

SIZE   = APP.SIZE
WIDTH  = APP.WIDTH
BUBBLE_H = APP.BUBBLE_H
FACE_TOP = APP.FACE_TOP

APP._companion_ref = _FakeCompanion()


def _make_face():
    parent = __import__("PySide6.QtWidgets", fromlist=["QWidget"]).QWidget()
    face = APP.FaceLabel(parent)
    face.setGeometry((WIDTH - SIZE) // 2, FACE_TOP, SIZE, SIZE)
    return face, parent


def test_facelabel_dedup_same_key():
    """Same (mood, mouth_open) twice must not reload art."""
    face, _ = _make_face()
    face.update_art("idle", False, crossfade=False)
    key_after_first = face._key
    face.update_art("idle", False, crossfade=False)
    assert face._key == key_after_first, "Key changed on identical call"


def test_facelabel_dedup_different_mouth():
    """Changing mouth_open must trigger a new key."""
    face, _ = _make_face()
    face.update_art("idle", False, crossfade=False)
    key1 = face._key
    face.update_art("idle", True, crossfade=False)
    key2 = face._key
    assert key1 != key2, "Key did not change when mouth_open changed"


def test_facelabel_crossfade_no_crash():
    """Crossfade start, finish, then a second update during fade must not crash."""
    face, _ = _make_face()
    face.update_art("idle", False, crossfade=True)
    # Simulate another update while fade is in flight — should abort cleanly
    face.update_art("joyful", False, crossfade=True)
    # Force swap
    face._swap_immediately()
    assert face._overlay.isHidden()


def test_bubble_below_fits_in_window():
    """With pet at screen y=0, bubble-below position must stay inside window height."""
    pet = APP.Pet(on_click=lambda: None)
    # Simulate being at the top of the screen so _place_bubble goes below
    pet.move(0, 0)
    pet.on_start()
    pet.on_text("x" * 300)
    bub_bottom = pet.bubble.y() + pet.bubble.height()
    assert bub_bottom <= pet.height(), (
        f"Bubble bottom {bub_bottom} > window height {pet.height()}"
    )


def test_typing_label_hidden_after_on_text():
    """Typing indicator must be hidden once the first text token arrives."""
    pet = APP.Pet(on_click=lambda: None)
    pet.show()   # required for isVisible() to reflect widget state in offscreen mode
    pet.on_typing(True)
    assert pet.typing_label.isVisible(), "Indicator should be visible after on_typing(True)"
    pet.on_text("hello")
    assert not pet.typing_label.isVisible(), "Indicator should hide on first on_text()"


def test_voice_issue_keeps_text_and_adds_one_note():
    """A failed TTS sentence must not turn the bubble into a silent blank."""
    pet = APP.Pet(on_click=lambda: None)
    pet.show()
    pet.on_start()
    pet.on_text("I can't say this out loud.")
    pet.on_voice_issue("I can't say this out loud.")
    assert "I can't say this out loud." in pet.bubble_text
    assert "Voice unavailable" in pet.bubble_text
    pet.on_voice_issue("I can't say this out loud.")
    assert pet.bubble_text.lower().count("voice unavailable") == 1


def test_voice_issue_does_not_move_or_resize_the_model_window():
    pet = APP.Pet(on_click=lambda: None)
    pet.move(80, 80)
    pet.show()
    pet.on_start()
    pos_before = pet.pos()
    size_before = pet.size()
    pet.on_voice_issue("A line that never got voiced.")
    assert pet.pos() == pos_before
    assert pet.size() == size_before


def test_audio_busy_no_raise_uninit():
    """_audio_busy() must return False without raising when mixer may be uninit."""
    result = APP.Pet._audio_busy()
    assert result is False


def test_resolve_body_actions_uses_renderer_neutral_intents():
    from body_tags import Tag

    acts = APP._resolve_body_actions([
        Tag("look", "left", "[look:left]"),
        Tag("fx", "blush", "[fx:blush]"),
    ])

    assert acts[0]["intents"] == {"head.yaw": 8.0, "eyes.x": 0.4}
    assert "params" not in acts[0]
    assert acts[1]["intents"] == {}
    assert acts[1]["expression_any"] == ["blush", "Fcl_ALL_Blush"]
    assert "params" not in acts[1]


def test_vrm_alt_drag_emits_set_view_and_clamps(monkeypatch, tmp_path):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    monkeypatch.setattr(APP, "STATE_FILE", tmp_path / "pet_state.json")
    pet = APP.Pet(on_click=lambda: None)
    views = []

    def fake_set_view(*args):
        views.append(tuple(args))

    # Keep the real QWidget face (so Qt teardown stays safe) but give it the
    # VRM-only method the orbit branch checks for.
    pet.face.set_view = fake_set_view
    pet._vrm_view = APP.VrmView(0.0, 0.0, 1.0)

    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(10, 10),
        QPointF(100, 100),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
    )
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(50, 50),
        QPointF(1100, 1100),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(50, 50),
        QPointF(1100, 1100),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.AltModifier,
    )
    pet.mousePressEvent(press)
    pet.mouseMoveEvent(move)
    # Orbit commands are coalesced to one per animation frame; flush the
    # pending view instead of waiting for the event loop in this unit test.
    pet._flush_vrm_view()

    assert views
    yaw, pitch, zoom = views[-1][:3]
    assert pitch == 80.0
    assert -180.0 <= yaw < 180.0
    assert zoom == 1.0

    pet.mouseReleaseEvent(release)


def _vrm_mouse_event(
    kind, local, global_pos, modifiers, button, buttons
):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    return QMouseEvent(
        kind,
        QPointF(*local),
        QPointF(*global_pos),
        button,
        buttons,
        modifiers,
    )


def _vrm_pet(monkeypatch, tmp_path):
    from PySide6.QtCore import Qt

    monkeypatch.setattr(APP, "STATE_FILE", tmp_path / "pet_state.json")
    pet = APP.Pet(on_click=lambda: None)
    views = []

    def fake_set_view(*args):
        views.append(tuple(args))

    pet.face.set_view = fake_set_view
    pet._vrm_view = APP.VrmView(0.0, 0.0, 1.0)
    return pet, views, Qt


@pytest.mark.parametrize("enabled", [False, True])
def test_transparent_gap_keeps_input_until_real_exit(monkeypatch, tmp_path, enabled):
    from PySide6.QtCore import QEvent, QPoint

    monkeypatch.setattr(APP, "click_through_supported", lambda: True)
    monkeypatch.setattr(APP, "apply_click_through", lambda widget, on: True)
    monkeypatch.setattr(APP, "any_mouse_button_down", lambda: False)
    pet, _, _ = _vrm_pet(monkeypatch, tmp_path)
    try:
        pet.set_vrm_click_through(enabled)
        pet._click_through_timer.start()
        pet.show()
        pet._hovering = True
        pet._sync_slot_visibility()
        point = pet._face_widget().mapToGlobal(QPoint(10, 10))
        monkeypatch.setattr(APP, "QCursor", types.SimpleNamespace(pos=lambda: point))
        pet.leaveEvent(QEvent(QEvent.Leave))
        assert pet._hovering
        assert pet.input_bubble.isVisible()

        # The desktop now owns mouse delivery. There is no second Qt Leave.
        point = pet.mapToGlobal(QPoint(-5, -5))
        pet._tick_click_through()
        assert not pet._hovering
        assert not pet.input_bubble.isVisible()

        if enabled:
            # A transparent window gets no Enter when returning via the bar.
            pet._click_through_active = True
            point = pet.input_bubble.mapToGlobal(pet.input_bubble.rect().center())
            pet._tick_click_through()
            assert pet.input_bubble.isVisible()
            assert not pet._click_through_active
    finally:
        pet.close()


def test_click_through_adopts_and_clears_the_silhouette(monkeypatch, tmp_path):
    from avatar.silhouette import SilhouetteMask

    pet, _, _ = _vrm_pet(monkeypatch, tmp_path)
    pet._click_through_timer.stop()
    pet.set_vrm_click_through(False)
    mask = SilhouetteMask(
        4, 4, bytes([1, 0, 0, 0]) * 4, 400.0, 400.0
    )
    pet._on_silhouette_mask(mask)
    assert pet._silhouette is mask
    pet._on_silhouette_mask(None)
    assert pet._silhouette is None
    assert pet._click_through_active is False


# click_through_supported() is intentionally Windows-only; the pure
# controller policy is already covered cross-platform in test_click_through.py.
@pytest.mark.skipif(
    sys.platform != "win32",
    reason="click-through window style is Windows-only",
)
def test_click_through_policy_uses_the_global_cursor(monkeypatch, tmp_path):
    from PySide6.QtCore import QPoint

    from avatar.silhouette import SilhouetteMask

    pet, _, _ = _vrm_pet(monkeypatch, tmp_path)
    pet._click_through_timer.stop()
    pet.set_vrm_click_through(True)
    pet._click_through_controller.transparent_delay_s = 0.0
    pet.setGeometry(0, 0, 320, 420)
    pet.show()
    _app.processEvents()
    face = pet._face_widget()

    class _FakeCursor:
        point = QPoint()

        @classmethod
        def pos(cls):
            return cls.point

    monkeypatch.setattr(APP, "QCursor", _FakeCursor)
    monkeypatch.setattr(APP, "any_mouse_button_down", lambda: False)
    states = []
    monkeypatch.setattr(
        APP, "apply_click_through",
        lambda widget, on: states.append(bool(on)) or True,
    )

    pixels = bytearray(20 * 20)
    pixels[10 * 20 + 10] = 1
    _FakeCursor.point = QPoint(2, 2)
    pet._on_silhouette_mask(
        SilhouetteMask(
            20, 20, pixels, float(face.width()), float(face.height())
        )
    )
    # The adoption tick already ran with the fake cursor; start the assertions
    # from a known interactive state.
    pet._click_through_controller.reset()
    pet._click_through_active = False
    states.clear()

    # Empty corner: the click belongs to the desktop.
    _FakeCursor.point = QPoint(2, 2)
    pet._tick_click_through()
    assert pet._click_through_active is True

    # Over her middle: the window is interactive again, immediately.
    _FakeCursor.point = face.mapToGlobal(
        QPoint(face.width() // 2, face.height() // 2)
    )
    pet._tick_click_through()
    assert pet._click_through_active is False
    assert states == [True, False]
    pet.close()


def test_vrm_shift_drag_pans_and_preserves_orbit(monkeypatch, tmp_path):
    from PySide6.QtCore import QEvent, Qt

    pet, views, _ = _vrm_pet(monkeypatch, tmp_path)
    press = _vrm_mouse_event(
        QEvent.Type.MouseButtonPress,
        (10, 10),
        (100, 100),
        Qt.KeyboardModifier.ShiftModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
    )
    move = _vrm_mouse_event(
        QEvent.Type.MouseMove,
        (50, 40),
        (140, 130),
        Qt.KeyboardModifier.ShiftModifier,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
    )
    pet.mousePressEvent(press)
    assert pet._panning is True
    assert pet._orbiting is False
    pet.mouseMoveEvent(move)
    pet._flush_vrm_view()

    assert views
    yaw, pitch, zoom, pan_x, pan_y, pan_z, ease_ms = views[-1]
    assert (yaw, pitch, zoom) == (0.0, 0.0, 1.0)
    # A right/down drag moves the model with the cursor: the target goes the
    # opposite way on screen.
    assert pan_x < 0.0
    assert pan_y > 0.0
    assert ease_ms == 0.0
    assert pet._vrm_view.pan_x < 0.0


def test_vrm_ctrl_drag_defers_orbit_until_the_pointer_moves(monkeypatch, tmp_path):
    from PySide6.QtCore import QEvent, Qt

    pet, views, _ = _vrm_pet(monkeypatch, tmp_path)
    monkeypatch.setattr(pet, "_touch_usable", lambda: True)
    monkeypatch.setattr(pet, "_touch_zone_at", lambda fx, fy, cfg: None)

    press = _vrm_mouse_event(
        QEvent.Type.MouseButtonPress,
        (10, 10),
        (100, 100),
        Qt.KeyboardModifier.ControlModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
    )
    tiny = _vrm_mouse_event(
        QEvent.Type.MouseMove,
        (12, 11),
        (102, 101),
        Qt.KeyboardModifier.ControlModifier,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
    )
    big = _vrm_mouse_event(
        QEvent.Type.MouseMove,
        (30, 25),
        (120, 115),
        Qt.KeyboardModifier.ControlModifier,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
    )
    pet.mousePressEvent(press)
    # Ctrl+click stays a poke until the drag actually exceeds the threshold.
    assert pet._orbit_pending is True
    assert pet._orbiting is False
    assert pet._touch.armed is True

    pet.mouseMoveEvent(tiny)
    assert pet._orbit_pending is True
    assert pet._orbiting is False
    assert pet._touch.armed is True
    assert not views

    pet.mouseMoveEvent(big)
    assert pet._orbit_pending is False
    assert pet._orbiting is True
    # The press became a camera drag: the poke must be cancelled.
    assert pet._touch.armed is False
    pet._flush_vrm_view()
    assert views


def test_vrm_ctrl_click_without_movement_still_uses_touch(monkeypatch, tmp_path):
    from PySide6.QtCore import QEvent, Qt

    pet, views, _ = _vrm_pet(monkeypatch, tmp_path)
    monkeypatch.setattr(pet, "_touch_usable", lambda: True)
    monkeypatch.setattr(pet, "_touch_zone_at", lambda fx, fy, cfg: None)
    released = []
    monkeypatch.setattr(
        pet, "_touch_release", lambda e: released.append(True) or True
    )

    press = _vrm_mouse_event(
        QEvent.Type.MouseButtonPress,
        (10, 10),
        (100, 100),
        Qt.KeyboardModifier.ControlModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
    )
    release = _vrm_mouse_event(
        QEvent.Type.MouseButtonRelease,
        (10, 10),
        (100, 100),
        Qt.KeyboardModifier.ControlModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
    )
    pet.mousePressEvent(press)
    assert pet._touch.armed is True
    pet.mouseReleaseEvent(release)
    assert released == [True]
    assert pet._orbit_pending is False
    assert not views


def test_sprite_fallback_shift_and_ctrl_dispatch(monkeypatch, tmp_path):
    from PySide6.QtCore import QEvent, Qt

    monkeypatch.setattr(APP, "STATE_FILE", tmp_path / "pet_state.json")
    pet = APP.Pet(on_click=lambda: None)
    monkeypatch.setattr(pet, "_is_vrm", lambda: False)
    assert pet._is_vrm() is False
    armed = []
    monkeypatch.setattr(
        pet, "_touch_arm", lambda e, ctrl: armed.append(bool(ctrl))
    )

    shift_press = _vrm_mouse_event(
        QEvent.Type.MouseButtonPress,
        (10, 10),
        (100, 100),
        Qt.KeyboardModifier.ShiftModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
    )
    pet.mousePressEvent(shift_press)
    # Sprite fallback has no camera pan/orbit; shift is ignored.
    assert pet._panning is False
    assert pet._orbit_pending is False
    assert armed[-1] is False

    ctrl_press = _vrm_mouse_event(
        QEvent.Type.MouseButtonPress,
        (10, 10),
        (100, 100),
        Qt.KeyboardModifier.ControlModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
    )
    pet.mousePressEvent(ctrl_press)
    assert pet._panning is False
    assert pet._orbit_pending is False
    assert armed[-1] is True


def test_current_renderer_caps_refreshes_from_getter():
    companion = APP.PetCompanion.__new__(APP.PetCompanion)
    stale, fresh = object(), object()
    companion._renderer_caps = stale
    companion._renderer_caps_getter = lambda: fresh

    assert companion._current_renderer_caps() is fresh
    assert companion._renderer_caps is fresh


def test_current_renderer_caps_falls_back_when_getter_fails():
    companion = APP.PetCompanion.__new__(APP.PetCompanion)
    stale = object()
    companion._renderer_caps = stale

    def boom():
        raise RuntimeError("renderer torn down")

    companion._renderer_caps_getter = boom
    assert companion._current_renderer_caps() is stale


def test_gui_building_blocks_are_reexported():
    """app.py keeps its public imports stable while gui/ owns the widgets."""
    from gui import bus as gui_bus
    from gui import runtime as gui_runtime
    from gui import widgets as gui_widgets

    assert APP.Bus is gui_bus.Bus
    assert APP.FaceLabel is gui_widgets.FaceLabel
    assert APP.TypingIndicator is gui_widgets.TypingIndicator
    assert APP.StatusIndicator is gui_widgets.StatusIndicator
    assert APP.TouchZoneOverlay is gui_widgets.TouchZoneOverlay
    assert APP.BubbleTail is gui_widgets.BubbleTail
    assert APP.ProactiveTimer is gui_runtime.ProactiveTimer
    assert APP.WakeWordThread is gui_runtime.WakeWordThread

