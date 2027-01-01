"""Local-only HTTP server for the Step 18a control panel.

The server binds ``127.0.0.1`` on an ephemeral port, serves only files under
``web/panel/``, and protects every ``/api/*`` request with a per-session token
plus an Origin check.  There are no remote URLs, CDNs, or third-party services.

The page receives its token through the served HTML (same origin); a malicious
web page cannot read it because of the browser's same-origin policy, and cannot
send the custom token header without a preflighted CORS grant (which this
server never sends).
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from core.settings import SettingsError
from gui.panel_bridge import PanelBridge

logger = logging.getLogger(__name__)

__all__ = ["PanelServer"]

_MAX_BODY = 64 * 1024
_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}


class _PanelHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        root: Path,
        bridge: PanelBridge,
        token: str,
    ) -> None:
        self.root = Path(root)
        self.panel_dir = self.root / "web" / "panel"
        self.bridge = bridge
        self.token = token
        super().__init__(address, handler)


class _PanelHandler(BaseHTTPRequestHandler):
    server: _PanelHTTPServer
    server_version = "EvelynPanel/1"
    sys_version = ""

    # Keep the console clean; the app logs through its own logger.
    def log_message(self, fmt: str, *args: Any) -> None:
        logger.debug("[panel] " + fmt, *args)

    # ── helpers ──────────────────────────────────────────────────────────────

    def _origin_ok(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True  # non-browser local clients; the token still applies
        parsed = urlparse(origin)
        if parsed.scheme != "http":
            return False
        if parsed.port != self.server.server_address[1]:
            return False
        return parsed.hostname in ("127.0.0.1", "localhost")

    def _token_ok(self) -> bool:
        supplied = self.headers.get("X-Panel-Token") or ""
        return hmac.compare_digest(str(supplied), str(self.server.token))

    def _authorized(self) -> bool:
        if not self._origin_ok():
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "bad origin"})
            return False
        if not self._token_ok():
            self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "bad token"})
            return False
        return True

    def _common_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")

    def _write_body(self, body: bytes) -> None:
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            # The page can be closed while a refresh is in flight.  That is
            # normal and must not print a traceback from the server thread.
            logger.debug("[panel] client closed before the response finished")

    def _send_json(self, status: HTTPStatus | int, payload: Mapping[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self._common_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    def _send_bytes(
        self,
        status: HTTPStatus | int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        self.send_response(int(status))
        self._common_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self._write_body(body)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > _MAX_BODY:
            # Drain a modest oversized body so the client can read our 400
            # instead of seeing a connection reset.  Truly huge bodies are
            # dropped with the connection.
            if length <= _MAX_BODY * 8:
                self.rfile.read(length)
            else:
                self.close_connection = True
            raise SettingsError("request body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise SettingsError(f"invalid JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise SettingsError("JSON body must be an object")
        return data

    def _serve_file(self, relative: str) -> bool:
        panel_dir = self.server.panel_dir.resolve()
        target = (panel_dir / relative).resolve()
        if target != panel_dir and panel_dir not in target.parents:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "bad path"})
            return True
        if not target.is_file():
            return False
        if target.name == "index.html":
            html = target.read_text(encoding="utf-8")
            html = html.replace("__PANEL_TOKEN__", self.server.token)
            body = html.encode("utf-8")
            self._send_bytes(
                HTTPStatus.OK,
                body,
                _CONTENT_TYPES[".html"],
                extra_headers={
                    "Content-Security-Policy": (
                        f"default-src 'self'; script-src 'self' 'nonce-{self.server.token}'; "
                        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                        "font-src 'self'; connect-src 'self' blob: data:; "
                        "frame-ancestors 'none'; base-uri 'none'"
                    )
                },
            )
            return True
        body = target.read_bytes()
        content_type = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._send_bytes(HTTPStatus.OK, body, content_type)
        return True

    # ── GET ──────────────────────────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            if not self._serve_file("index.html"):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "index missing"})
            return
        if path.startswith("/api/"):
            if not self._authorized():
                return
            try:
                if path.startswith("/api/library/preview/"):
                    key = path.rsplit("/", 1)[1]
                    try:
                        body = self.server.bridge.library.preview(key)
                    except (ValueError, OSError) as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
                        return
                    self._send_bytes(HTTPStatus.OK, body, "model/gltf-binary")
                    return
                if path == "/api/library":
                    self._send_json(HTTPStatus.OK, self.server.bridge.library.state())
                    return
                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"ok": True, "version": 1})
                    return
                if path == "/api/state":
                    self._send_json(HTTPStatus.OK, {"ok": True, **self.server.bridge.state()})
                    return
                if path == "/api/status":
                    self._send_json(HTTPStatus.OK, {"ok": True, **self.server.bridge.status()})
                    return
            except Exception as exc:  # noqa: BLE001 - report to the page
                logger.exception("[panel] GET %s failed", path)
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "unknown endpoint"})
            return
        if path.startswith("/vendor/") or path in ("/studio/viewport.js", "/studio/inspect.js"):
            web = self.server.panel_dir.parent
            target = (web / path.lstrip("/")).resolve()
            allowed = (web / "vendor" if path.startswith("/vendor/") else web / "studio").resolve()
            if target.is_relative_to(allowed) and target.suffix == ".js" and target.is_file():
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), _CONTENT_TYPES[".js"])
                return
        if path.startswith("/fonts/") or path.startswith("/icons/") or path in (
            "/panel.css",
            "/panel.js",
        ):
            if self._serve_file(path.lstrip("/")):
                return
        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})

    # ── POST ─────────────────────────────────────────────────────────────────

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if not path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            return
        if not self._authorized():
            return
        try:
            if path == "/api/library/upload":
                from urllib.parse import unquote
                name = unquote(self.headers.get("X-Model-Name", "")).replace(chr(92), "/").split("/")[-1]
                self.connection.settimeout(60)
                message = self.server.bridge.library.add(
                    self.rfile, int(self.headers.get("Content-Length", "0")), name
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "message": message})
                return
            body = self._read_json()
            if path == "/api/library":
                message = self.server.bridge.library.action(body.get("action"), body.get("id"))
                result = {"ok": True, "message": message}
            elif path == "/api/apply":
                result = self.server.bridge.apply(
                    str(body.get("id") or ""), body.get("value")
                )
            elif path == "/api/reset":
                result = self.server.bridge.reset(str(body.get("id") or ""))
            elif path == "/api/reset_group":
                result = self.server.bridge.reset_group(str(body.get("group") or ""))
            elif path == "/api/undo":
                result = self.server.bridge.undo()
            elif path == "/api/action":
                result = self.server.bridge.run_action(
                    str(body.get("id") or ""),
                    body.get("payload") if isinstance(body.get("payload"), dict) else {},
                )
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "unknown endpoint"})
                return
        except (SettingsError, ValueError, OSError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 - page-facing error
            logger.exception("[panel] POST %s failed", path)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": str(exc)},
            )
            return
        self._send_json(HTTPStatus.OK, result)


class PanelServer:
    """Owns the local HTTP server and its token for one panel window."""

    def __init__(
        self,
        root: str | Path,
        bridge: PanelBridge,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str | None = None,
    ) -> None:
        import secrets

        self.root = Path(root)
        self.bridge = bridge
        self.token = token or secrets.token_urlsafe(32)
        self._httpd = _PanelHTTPServer(
            (host, int(port)),
            _PanelHandler,
            root=self.root,
            bridge=bridge,
            token=self.token,
        )
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> "PanelServer":
        if self._thread is not None:
            return self
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="EvelynControlPanel",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        thread = self._thread
        self._thread = None
        try:
            self._httpd.shutdown()
        except Exception:
            pass
        try:
            self._httpd.server_close()
        except Exception:
            pass
        if thread is not None:
            thread.join(timeout=2.0)
