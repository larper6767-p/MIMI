"""Qt window that hosts the local control panel (Step 18a).

A normal, non-always-on-top window with a single ``QWebEngineView``.  The page
is served from ``PanelServer`` on ``127.0.0.1``; closing the window stops that
server and destroys the web view, so an idle panel costs the pet nothing.
"""

from __future__ import annotations

import logging
import webbrowser
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMainWindow

from gui.panel_bridge import PanelBridge
from gui.panel_server import PanelServer

logger = logging.getLogger(__name__)

__all__ = ["PanelWindow"]


class PanelWindow(QMainWindow):
    """One control-panel window (and its private local server)."""

    def __init__(
        self,
        bridge: PanelBridge,
        root: str | Path,
        *,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlag(Qt.Window, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowTitle("Evelyn · Control Panel")
        self.setMinimumSize(900, 650)
        self.resize(1120, 780)

        self.bridge = bridge
        self.server = PanelServer(root, bridge).start()
        self.view = QWebEngineView(self)
        settings = self.view.settings()
        for attr, value in (
            ("NavigateOnDropEnabled", False),
            ("JavascriptCanOpenWindows", False),
            ("LocalContentCanAccessRemoteUrls", False),
            ("LocalContentCanAccessFileUrls", False),
            ("PluginsEnabled", False),
        ):
            flag = getattr(QWebEngineSettings.WebAttribute, attr, None)
            if flag is not None:
                try:
                    settings.setAttribute(flag, value)
                except Exception:
                    pass
        self.view.page().setBackgroundColor(QColor("#fbf7f2"))
        self.setCentralWidget(self.view)
        self.view.load(QUrl(self.server.url))
        self.view.loadFinished.connect(self._on_load_finished)

    @property
    def url(self) -> str:
        return self.server.url

    def open_in_browser(self) -> str:
        """Open the same per-session panel URL in the user's browser."""
        webbrowser.open(self.server.url)
        return self.server.url

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            logger.warning("[panel] page failed to load: %s", self.server.url)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            self.server.stop()
        finally:
            self.view.deleteLater()
            super().closeEvent(event)
