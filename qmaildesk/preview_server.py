"""Ephemeral in-memory preview server for "open in browser".

A browser needs a URL, but writing an email to the system temp directory leaves
message content on disk (especially bad on a shared computer).  This module
serves a single sanitized preview document from a random-token loopback URL,
entirely from memory, with cache prevention headers.  The server stops after
the TTL or when the app closes, so nothing is written to disk by QMailDesk.
"""

from __future__ import annotations

import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import urlsplit

_MAX_PREVIEW_BYTES = 64 * 1024 * 1024


class PreviewServer:
    """Serve one HTML document on a random loopback URL until stopped/TTL."""

    def __init__(self, html: str, ttl_seconds: float = 600):
        self._body = (html or "").encode("utf-8")
        if len(self._body) > _MAX_PREVIEW_BYTES:
            raise ValueError("预览内容过大")
        self._token = secrets.token_urlsafe(24)
        self._ttl = max(1.0, float(ttl_seconds))
        self._lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._timer: Optional[threading.Timer] = None
        self._stopped = False
        self.port = 0
        self.url = ""

    def start(self) -> "PreviewServer":
        body = self._body
        token = self._token
        expected = f"/preview/{token}"

        class Handler(BaseHTTPRequestHandler):
            # One request per connection so browser keep-alive sockets do not
            # leave idle threads open after the page is rendered.
            protocol_version = "HTTP/1.0"

            def log_message(self, fmt, *args):  # noqa: N802 - stdlib hook
                return

            def _allowed(self) -> bool:
                path = urlsplit(self.path).path.rstrip("/")
                return path == expected

            def _send(self, include_body: bool) -> None:
                if not self._allowed():
                    payload = b"Not found\n"
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    if include_body:
                        self.wfile.write(payload)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header(
                    "Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"
                )
                self.send_header("Pragma", "no-cache")
                self.send_header("Expires", "0")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; img-src data: http: https:; "
                    "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
                    "frame-ancestors 'none'",
                )
                self.end_headers()
                if include_body:
                    self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                self._send(True)

            def do_HEAD(self):  # noqa: N802
                self._send(False)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        self._server = server
        self.port = int(server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}{expected}/"
        self._thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="qmaildesk-preview-server",
            daemon=True,
        )
        self._thread.start()
        self._timer = threading.Timer(self._ttl, self.stop)
        self._timer.daemon = True
        self._timer.start()
        return self

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            timer, self._timer = self._timer, None
            server, self._server = self._server, None
            thread, self._thread = self._thread, None
        if timer is not None:
            timer.cancel()
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def __enter__(self) -> "PreviewServer":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()
