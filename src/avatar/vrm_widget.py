"""Qt WebEngine host for the VRM web renderer (Phase 2, Step 10).

The widget is intentionally thin: it hosts ``web/vrm``, exposes a QWebChannel
bridge, and translates the pure-Python protocol into signals.  ``VrmRenderer``
(Step 11) wraps it with the ``AvatarRenderer`` implementation and rest pose.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QUrl, QUrlQuery, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QWidget

from avatar.silhouette import SilhouetteMask
from avatar.vrm_protocol import (
    PROTOCOL_VERSION,
    Command,
    ProtocolError,
    parse_event,
)

__all__ = ["VrmBridge", "VrmWidget"]

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_WEB_ROOT = _PROJECT_ROOT / "web" / "vrm"
_INDEX = _WEB_ROOT / "index.html"


class VrmBridge(QObject):
    """QWebChannel object named ``bridge`` in the page."""

    command = Signal(str)
    event = Signal(str)

    @Slot(str)
    def receive(self, message: str) -> None:
        """Receive one JSON event from JavaScript."""
        self.event.emit(message)


class VrmPage(QWebEnginePage):
    """Page subclass that surfaces JavaScript console output in the log."""

    def javaScriptConsoleMessage(
        self, level, message: str, line: int, source: str
    ) -> None:
        logger.info("[vrm/js] %s (%s:%s)", message, source, line)


class VrmWidget(QWebEngineView):
    """Transparent QWebEngineView that renders a VRM through ``web/vrm``."""

    ready = Signal()
    loaded = Signal(dict)
    error = Signal(str, str)
    hit = Signal(str, dict)
    frame_info = Signal(dict)
    model_bounds = Signal(dict)
    load_progress = Signal(dict)
    perf = Signal(dict)
    clip_finished = Signal(str)
    pose_started = Signal(str)
    pose_stopped = Signal()
    pose_notice = Signal(dict)
    view_state = Signal(dict)
    # Step 16h: a decoded SilhouetteMask, or None while the page has no model.
    silhouette_mask = Signal(object)
    protocol_error = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        pixel_ratio: float | None = None,
        antialias: bool | None = None,
    ) -> None:
        super().__init__(parent)
        self._ready = False
        self._pending: list[str] = []
        self._model_path: Path | None = None
        self._capabilities: dict[str, Any] = {}

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent;")
        # Model drops belong to the Pet window; the page must not swallow them.
        self.setAcceptDrops(False)

        self.setPage(VrmPage(self))
        page = self.page()
        page.setBackgroundColor(QColor(0, 0, 0, 0))
        settings = page.settings()
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
        )
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True
        )
        settings.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, False)

        self._bridge = VrmBridge(self)
        self._channel = QWebChannel(page)
        self._channel.registerObject("bridge", self._bridge)
        page.setWebChannel(self._channel)
        self._bridge.event.connect(self._on_event)
        page.loadFinished.connect(self._on_load_finished)

        if not _INDEX.is_file():
            raise FileNotFoundError(f"VRM web page is missing: {_INDEX}")
        url = QUrl.fromLocalFile(str(_INDEX))
        query = QUrlQuery()
        if pixel_ratio is not None:
            query.addQueryItem("pixel_ratio", f"{float(pixel_ratio):g}")
        if antialias is not None:
            query.addQueryItem("antialias", "1" if antialias else "0")
        if not query.isEmpty():
            url.setQuery(query)
        self.load(url)

    # ── public API ───────────────────────────────────────────────────────────

    @property
    def capabilities(self) -> dict[str, Any]:
        """Capabilities reported by the last ``loaded`` event."""
        return dict(self._capabilities)

    def load_model(
        self,
        path: str | Path,
        profile: Mapping[str, Any] | None = None,
        rest_pose: Mapping[str, Mapping[str, float]] | None = None,
    ) -> None:
        """Ask the page to load ``path``; the file must be a real ``.vrm``.

        ``profile`` carries the saved Step-15 calibration/licence block.  The
        page applies its framing before it reports ``loaded`` so a hot-swap
        starts at the user's established framing instead of jumping.
        """
        model = Path(path).expanduser().resolve()
        if not model.is_file():
            raise FileNotFoundError(f"VRM model not found: {model}")
        if model.suffix.lower() != ".vrm":
            raise ValueError(f"Not a .vrm file: {model}")
        self._model_path = model
        payload: dict[str, Any] = {
            "path": str(model),
            "url": model.as_uri(),
            "total_bytes": float(model.stat().st_size),
        }
        if profile:
            payload["profile"] = dict(profile)
        if rest_pose:
            payload["rest_pose"] = {
                str(bone): dict(axes) for bone, axes in rest_pose.items()
            }
        # A stale silhouette must never keep the *new* model clickable (or
        # block the desktop) while the page is loading it.
        self.silhouette_mask.emit(None)
        self._send(Command.create("load_model", **payload))

    def probe_hit(
        self, x: float, y: float, *, precise: bool = False
    ) -> None:
        """Ask the page to test a widget-local point and emit ``hit``.

        Hover uses the page's cheap projected-bounds/bone test; ``precise``
        requests the full skinned-mesh raycast for a click/press.
        """
        payload: dict[str, Any] = {"x": float(x), "y": float(y)}
        if precise:
            payload["precise"] = True
        self._send(Command.create("hit_test", **payload))

    def set_intents(
        self,
        additive: Mapping[str, float] | None = None,
        override: Mapping[str, float] | None = None,
        pose: Mapping[str, Any] | None = None,
        hand_pose: Mapping[str, Mapping[str, float]] | None = None,
    ) -> None:
        payload: dict[str, Any] = {}
        if additive is not None:
            payload["additive"] = dict(additive)
        if override is not None:
            payload["override"] = dict(override)
        if pose is not None:
            payload["pose"] = dict(pose)
        if hand_pose:
            payload["hand_pose"] = {
                name: dict(axes) for name, axes in hand_pose.items()
            }
        self._send(Command.create("set_intents", **payload))

    def set_mood(self, mood: str) -> None:
        self._send(Command.create("set_mood", mood=mood))

    def set_expression(self, name: str, weight: float = 1.0) -> None:
        self._send(Command.create("set_expression", name=name, weight=weight))

    def play_gesture(
        self, name: str, args: Mapping[str, Any] | None = None
    ) -> None:
        payload: dict[str, Any] = {"name": name}
        if args is not None:
            payload["args"] = dict(args)
        self._send(Command.create("play_gesture", **payload))

    def set_frame(
        self,
        width: float,
        height: float,
        x: float | None = None,
        y: float | None = None,
    ) -> None:
        payload: dict[str, Any] = {"width": width, "height": height}
        if x is not None:
            payload["x"] = x
        if y is not None:
            payload["y"] = y
        self._send(Command.create("set_frame", **payload))

    def set_fps(self, fps: int) -> None:
        self._send(Command.create("set_fps", fps=int(fps)))

    def set_perf(self, enabled: bool) -> None:
        """Enable/disable the page's performance counters and logging."""
        self._send(Command.create("set_perf", enabled=bool(enabled)))

    def set_lighting(self, lighting: Mapping[str, Any]) -> None:
        """Apply the full directional key/support light rig to the page."""
        self._send(Command.create("set_lighting", **dict(lighting)))

    def play_clip(self, name: str, url: str, loops: int = 1) -> None:
        """Ask the page to crossfade to a VRMA clip."""
        self._send(
            Command.create(
                "play_clip", name=str(name), url=str(url), loops=int(loops)
            )
        )

    def stop_clip(self) -> None:
        """Fade out the active VRMA clip."""
        self._send(Command.create("stop_clip"))

    def play_pose_timeline(
        self,
        keys: Sequence[Mapping[str, Any]],
        *,
        loops: int = 1,
        speed: float = 1.0,
        fade_in_ms: float = 250.0,
        fade_out_ms: float = 250.0,
        max_speed: float = 540.0,
        name: str = "",
    ) -> None:
        """Send expanded pose keys (relative bone degrees) to the page."""
        payload: dict[str, Any] = {
            "keys": [dict(key) for key in keys],
            "loops": int(loops),
            "speed": float(speed),
            "fade_in_ms": float(fade_in_ms),
            "fade_out_ms": float(fade_out_ms),
            "max_speed": float(max_speed),
        }
        if name:
            payload["name"] = str(name)
        self._send(Command.create("play_pose_timeline", **payload))

    def stop_pose(self, *, immediate: bool = False) -> None:
        """Fade out (or immediately clear) the pose timeline layer."""
        self._send(Command.create("stop_pose", immediate=bool(immediate)))

    def set_view(
        self,
        yaw: float,
        pitch: float,
        zoom: float,
        pan_x: float = 0.0,
        pan_y: float = 0.0,
        pan_z: float = 0.0,
        ease_ms: float = 0.0,
    ) -> None:
        """Orbit/pan the camera around the model (Steps 12c, 16c)."""
        payload: dict[str, Any] = {
            "yaw": float(yaw),
            "pitch": float(pitch),
            "zoom": float(zoom),
            "pan_x": float(pan_x),
            "pan_y": float(pan_y),
            "pan_z": float(pan_z),
        }
        if ease_ms:
            payload["ease_ms"] = float(ease_ms)
        self._send(Command.create("set_view", **payload))

    def view_preset(self, name: str) -> None:
        """Frame a body region: full_body, upper_body, face or hands."""
        self._send(Command.create("view_preset", name=str(name)))

    def zoom_at(self, x: float, y: float, steps: int) -> None:
        """Wheel-zoom toward the point under a widget-local cursor."""
        self._send(
            Command.create(
                "zoom_at", x=float(x), y=float(y), steps=int(steps)
            )
        )

    def _make_mouse_transparent(self) -> None:
        """Let Pet receive mouse input through the web view and its children.

        QWebEngineView hosts a focus proxy and (on some platforms) an extra
        render widget.  ``WA_TransparentForMouseEvents`` must be set on each of
        them, not just the view, or the child still swallows the event.
        """
        targets: list[QWidget] = [self]
        proxy = self.focusProxy()
        if isinstance(proxy, QWidget):
            targets.append(proxy)
        targets.extend(self.findChildren(QWidget))
        for target in targets:
            target.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            target.setAcceptDrops(False)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._make_mouse_transparent()

    def dispose(self) -> None:
        """Release the page-side model and clear pending commands."""
        self.silhouette_mask.emit(None)
        self._pending.clear()
        if self._ready:
            self._send(Command.create("dispose"))

    # ── internals ────────────────────────────────────────────────────────────

    def _send(self, command: Command) -> None:
        message = command.to_json()
        if self._ready:
            self._bridge.command.emit(message)
        else:
            self._pending.append(message)

    def _flush_pending(self) -> None:
        pending, self._pending = self._pending, []
        for message in pending:
            self._bridge.command.emit(message)

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            self.error.emit("The VRM web page could not be loaded.", str(_INDEX))
            return
        self._make_mouse_transparent()

    def _on_event(self, message: str) -> None:
        try:
            event = parse_event(message)
        except ProtocolError as exc:
            logger.warning("[vrm] protocol error: %s", exc)
            self.protocol_error.emit(str(exc))
            return

        if event.kind == "ready":
            protocol = int(event.payload["protocol"])
            if protocol != PROTOCOL_VERSION:
                self.protocol_error.emit(
                    f"VRM protocol mismatch: page={protocol}, host={PROTOCOL_VERSION}"
                )
                return
            self._ready = True
            self.ready.emit()
            self._flush_pending()
        elif event.kind == "loaded":
            self._capabilities = dict(event.payload["capabilities"])
            self.loaded.emit(dict(self._capabilities))
        elif event.kind == "error":
            self.error.emit(
                str(event.payload["message"]),
                str(event.payload.get("detail", "")),
            )
        elif event.kind == "hit":
            self.hit.emit(
                str(event.payload.get("bone", "")), dict(event.payload)
            )
        elif event.kind == "frame_info":
            self.frame_info.emit(dict(event.payload))
        elif event.kind == "model_bounds":
            self.model_bounds.emit(dict(event.payload))
        elif event.kind == "load_progress":
            self.load_progress.emit(dict(event.payload))
        elif event.kind == "perf":
            self.perf.emit(dict(event.payload))
        elif event.kind == "clip_finished":
            self.clip_finished.emit(str(event.payload["name"]))
        elif event.kind == "pose_started":
            self.pose_started.emit(str(event.payload.get("name", "")))
        elif event.kind == "pose_stopped":
            self.pose_stopped.emit()
        elif event.kind == "pose_notice":
            self.pose_notice.emit(dict(event.payload))
        elif event.kind == "view_state":
            self.view_state.emit(dict(event.payload))
        elif event.kind == "silhouette_mask":
            try:
                mask = SilhouetteMask.from_event(event.payload)
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("[vrm] invalid silhouette mask: %s", exc)
                return
            self.silhouette_mask.emit(mask)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.dispose()
        super().closeEvent(event)
