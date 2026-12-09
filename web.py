"""Argus on the phone: a read-only web page served by the running board, on one address the config names (owner,
2026-12-10: the Tailscale address, so only the owner's own devices reach it). GET / is the page (web/index.html),
GET /data.json what it shows (app.phone_view); nothing else, no writes, no actions.

Config: "web": {"host": "100.x.y.z", "port": 8765}. No "web" key, no server. A host of 0.0.0.0 or "" (every
interface, the LAN included) is refused: the page names sessions, branches and jobs.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PAGE = Path(__file__).resolve().parent / "web" / "index.html"
EVERYWHERE = {"", "0.0.0.0", "::", "*"}


class Board:
    """The latest view, swapped whole by the app's thread and read by the server's."""
    def __init__(self):
        self._body = b'{"headline": "Argus is starting"}'
        self._lock = threading.Lock()

    def set(self, view: dict) -> None:
        body = json.dumps(view, ensure_ascii=False, default=str).encode()
        with self._lock:
            self._body = body

    def get(self) -> bytes:
        with self._lock:
            return self._body


def handler(board: Board, page: Path = PAGE):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/data.json":
                self.reply(200, "application/json; charset=utf-8", board.get())
            elif path in ("/", "/index.html"):
                try:
                    self.reply(200, "text/html; charset=utf-8", page.read_bytes())
                except OSError:
                    self.reply(500, "text/plain; charset=utf-8", b"page missing")
            else:
                self.reply(404, "text/plain; charset=utf-8", b"not found")

        def reply(self, code, kind, body):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):   # quiet: the board's terminal is not a request log
            pass
    return Handler


def serve(board: Board, host: str, port: int) -> ThreadingHTTPServer:
    """Start serving in a daemon thread and return the server; raises ValueError for an every-interface host."""
    if str(host).strip() in EVERYWHERE:
        raise ValueError("web.host must be one address (the Tailscale one), not every interface")
    server = ThreadingHTTPServer((host, int(port)), handler(board))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="argus-web", daemon=True).start()
    return server
