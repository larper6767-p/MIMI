"""An incoming OLE drag must reach the avatar through a transparent window."""
import sys

import pytest
from PySide6.QtCore import QPoint

import test_headless as headless
from avatar.silhouette import SilhouetteMask

use_offscreen_sprite = headless.use_offscreen_sprite


@pytest.mark.usefixtures("use_offscreen_sprite")
@pytest.mark.gui
@pytest.mark.skipif(sys.platform != "win32", reason="Windows OLE drag")
def test_only_ole_drag_can_reactivate_body_during_external_press(monkeypatch, tmp_path):
    app = headless.APP
    pet, _, _ = headless._vrm_pet(monkeypatch, tmp_path)
    try:
        pet._click_through_timer.stop()
        pet.set_vrm_click_through(True)
        pet._click_through_controller.transparent_delay_s = 0
        pet.show()
        face = pet._face_widget()
        pixels = bytearray(400)
        pixels[210] = 1
        monkeypatch.setattr(app, "apply_click_through", lambda widget, on: True)
        monkeypatch.setattr(app, "any_mouse_button_down", lambda: False)
        monkeypatch.setattr(app, "QCursor", type("Cursor", (), {"pos": lambda: face.mapToGlobal(QPoint(1, 1))}))
        pet._on_silhouette_mask(SilhouetteMask(20, 20, pixels, face.width(), face.height()))
        pet._tick_click_through()
        assert pet._click_through_active
        monkeypatch.setattr(app, "any_mouse_button_down", lambda: True)
        monkeypatch.setattr(app, "QCursor", type("Cursor", (), {"pos": lambda: face.mapToGlobal(face.rect().center() + QPoint(1, 1))}))
        for ole, transparent in [(False, True), (True, False)]:
            monkeypatch.setattr(app, "windows_ole_drag_active", lambda: ole)
            pet._tick_click_through()
            assert pet._click_through_active is transparent
    finally:
        pet.close()
