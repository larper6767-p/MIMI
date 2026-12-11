"""Standalone transparent VRM preview (Phase 2, Step 10).

Usage:
    python tools/vrm_preview.py C:\\path\\to\\MIMI2.vrm

This is a renderer smoke test, not the companion app.  It goes through
``VrmRenderer`` so the preview shows the same rest pose as the app.  Press
Escape to close.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from avatar.vrm_renderer import VrmRenderer  # noqa: E402
from avatar.vrm_widget import VrmWidget  # noqa: E402


class VrmPreviewWindow(QWidget):
    """Frameless transparent host for the VRM web view."""

    def __init__(self, model_path: Path) -> None:
        super().__init__()
        self._model_path = model_path
        self._error_shown = False

        self.setWindowTitle(f"VRM preview - {model_path.name}")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)

        self.view = VrmWidget(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

        # VrmRenderer owns the load flow and applies the configured rest pose
        # on its loaded signal.  Connecting it before the preview's own slots
        # guarantees the pose is queued before the window reports "loaded".
        self.renderer = VrmRenderer(self.view, model_path=model_path)

        self.view.ready.connect(self._on_ready)
        self.view.loaded.connect(self._on_loaded)
        self.view.error.connect(self._on_error)
        self.view.protocol_error.connect(self._on_protocol_error)

        shortcut = QShortcut(QKeySequence("Escape"), self)
        shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        shortcut.activated.connect(self.close)
        self._escape_shortcut = shortcut
        self.resize(640, 900)
        screen = QApplication.primaryScreen()
        if screen is not None:
            frame = self.frameGeometry()
            frame.moveCenter(screen.availableGeometry().center())
            self.move(frame.topLeft())

    def _on_ready(self) -> None:
        print(
            f"[vrm] page ready, VrmRenderer loading {self._model_path}",
            flush=True,
        )

    def _on_loaded(self, capabilities: dict) -> None:
        print("[vrm] model loaded", flush=True)
        print(f"[vrm] capabilities: {capabilities}", flush=True)
        self.setWindowTitle(f"VRM preview - {self._model_path.name} - loaded")

    def _on_error(self, message: str, detail: str) -> None:
        print(f"[vrm] error: {message} {detail}".rstrip(), file=sys.stderr, flush=True)
        if self._error_shown:
            return
        self._error_shown = True
        QMessageBox.critical(self, "VRM preview", f"{message}\n\n{detail}".rstrip())

    def _on_protocol_error(self, message: str) -> None:
        print(f"[vrm] protocol error: {message}", file=sys.stderr, flush=True)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.renderer.dispose()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render one VRM on a transparent standalone window."
    )
    parser.add_argument("model", type=Path, help="Path to a .vrm file")
    args = parser.parse_args(argv)

    model = args.model.expanduser().resolve()
    if not model.is_file():
        parser.error(f"VRM model not found: {model}")
    if model.suffix.lower() != ".vrm":
        parser.error(f"Not a .vrm file: {model}")

    QCoreApplication.setAttribute(
        Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True
    )
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Evelyn VRM Preview")

    window = VrmPreviewWindow(model)
    window.show()
    window.raise_()
    window.activateWindow()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
