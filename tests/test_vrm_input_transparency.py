"""Step 12c: the VRM web view must not swallow Pet's mouse input."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def test_vrm_widget_and_children_are_transparent_to_mouse():
    app = QApplication.instance() or QApplication([])
    from avatar.vrm_widget import VrmWidget

    parent = QWidget()
    parent.resize(400, 400)
    view = VrmWidget(parent)
    view.setGeometry(0, 0, 400, 400)
    parent.show()
    view.show()
    for _ in range(10):
        app.processEvents()

    try:
        center = QPoint(200, 200)
        assert view.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert parent.childAt(center) is not view
        proxy = view.focusProxy()
        if proxy is not None:
            assert proxy.testAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
        for child in view.findChildren(QWidget):
            assert child.testAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
    finally:
        view.dispose()
        parent.close()
        app.processEvents()


def test_vrm_widget_decodes_silhouette_events():
    app = QApplication.instance() or QApplication([])
    from avatar.silhouette import SilhouetteMask
    from avatar.vrm_widget import VrmWidget

    parent = QWidget()
    parent.resize(400, 400)
    view = VrmWidget(parent)
    view.setGeometry(0, 0, 400, 400)
    masks = []
    view.silhouette_mask.connect(masks.append)
    try:
        bits = base64.b64encode(bytes([0b10000000])).decode("ascii")
        view._on_event(json.dumps({
            "type": "silhouette_mask",
            "width": 3,
            "height": 2,
            "bits": bits,
            "viewport_width": 300,
            "viewport_height": 200,
            "coverage": 1 / 6,
            "hash": "cafe",
        }))
        assert len(masks) == 1
        assert isinstance(masks[0], SilhouetteMask)
        assert masks[0].contains(10.0, 10.0)
        assert not masks[0].contains(200.0, 10.0)

        # The same bits are fine for another 6-pixel mask.
        view._on_event(json.dumps({
            "type": "silhouette_mask",
            "width": 3,
            "height": 2,
            "bits": bits,
            "viewport_width": 300,
            "viewport_height": 200,
        }))
        assert len(masks) == 2
        # A payload whose bits cannot cover width x height is rejected by the
        # protocol before it reaches the widget.
        view._on_event(json.dumps({
            "type": "silhouette_mask",
            "width": 8,
            "height": 8,
            "bits": bits,
            "viewport_width": 300,
            "viewport_height": 200,
        }))
        assert len(masks) == 2
    finally:
        view.dispose()
        parent.close()
        app.processEvents()
