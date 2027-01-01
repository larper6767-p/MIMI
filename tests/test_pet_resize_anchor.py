"""Live panel size changes must keep the avatar planted on screen."""
from threading import Thread

import pytest
from PySide6.QtCore import QPoint

import test_headless as headless

use_offscreen_sprite = headless.use_offscreen_sprite


@pytest.mark.gui
def test_panel_size_keeps_bottom_center():
    pet = headless.APP.Pet(on_click=lambda: None)
    try:
        face = pet._face_widget()

        def anchor():
            return face.mapToGlobal(QPoint(face.width() // 2, face.height()))

        original = anchor()
        for size in (200, 900, 410, 400):
            pet._set_face_size(size)
            assert anchor() == original
    finally:
        pet.hide()

@pytest.mark.gui
def test_panel_worker_queues_resize_until_gui_handles_events():
    pet = headless.APP.Pet(on_click=lambda: None)
    try:
        initial = pet.face_size
        target = 200 if initial != 200 else 900
        worker = Thread(target=pet.panel_size_requested.emit, args=(target,))
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive()
        assert pet.face_size == initial
        headless._app.processEvents()
        assert pet.face_size == target
        assert pet._face_widget().width() == target
    finally:
        pet.hide()
