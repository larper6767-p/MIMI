"""Step 12c: the VRM web view must not swallow Pet's mouse input."""

from __future__ import annotations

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
