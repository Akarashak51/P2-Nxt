"""Local web interface on the standard library's threaded HTTP server.

A localhost server is still reachable from web pages open in your browser, so it
checks the Host header (DNS rebinding), requires JSON from its own origin (CSRF),
limits body size, serves a fixed set of files and sends a strict CSP.
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
from collections import OrderedDict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hwqa.assistant import Assistant, Session

WEB_ROOT = Path(__file__).parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
SNAPSHOT_TOOLS = ["get_system_info", "get_cpu_info", "get_memory_usage", "get_memory_slots",
                  "get_storage_devices", "get_disk_usage", "get_gpu_info", "get_battery_info"]
MAX_BODY = 4096
MAX_SESSIONS = 100
CSP = "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class SessionStore:
    """LRU map of session id to conversation: O(1) lookup, bounded memory."""

    def __init__(self, capacity: int = MAX_SESSIONS):
        self.capacity = capacity
        self._items: OrderedDict[str, tuple[Session, threading.Lock]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, session_id: str) -> tuple[str, Session, threading.Lock]:
        with self._lock:
            if session_id in self._items:
                self._items.move_to_end(session_id)
            else:
                session_id = secrets.token_urlsafe(16)  # never trust a client-chosen id
                self._items[session_id] = (Session(), threading.Lock())
                if len(self._items) > self.capacity:
                    self._items.popitem(last=False)
            return (session_id, *self._items[session_id])

    def __len__(self) -> int:
        return len(self._items)


def make_server(assistant: Assistant, status: str, port: int) -> ThreadingHTTPServer:
    sessions = SessionStore()

    class Handler(BaseHTTPRequestHandler):
        server_version = "hwqa"
        sys_version = ""
        timeout = 15

        def log_message(self, *args):
            pass  # questions are private; don't log them

        def _send(self, status_code: int, body: bytes, content_type: str):
            self.send_response(status_code)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, payload: dict, status_code: int = HTTPStatus.OK):
            self._send(status_code, json.dumps(payload).encode(), "application/json")

        def _local_host(self) -> bool:
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            return self.headers.get("Host") in allowed

        def do_GET(self):
            if not self._local_host():
                return self._json({"error": "forbidden host"}, HTTPStatus.FORBIDDEN)
            if self.path in STATIC_FILES:
                name, content_type = STATIC_FILES[self.path]
                return self._send(HTTPStatus.OK, (WEB_ROOT / name).read_bytes(), content_type)
            if self.path == "/api/snapshot":
                results = assistant.toolbox.call_many(SNAPSHOT_TOOLS)
                return self._json({
                    "engine": status,
                    "demo": assistant.toolbox.host.is_demo,
                    "tools": {name: r.to_dict() for name, r in results.items()},
                })
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self._local_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
                return self._json({"error": "forbidden origin"}, HTTPStatus.FORBIDDEN)
            if self.path != "/api/chat":
                return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                return self._json({"error": "send application/json"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            try:
                length = int(self.headers.get("Content-Length", ""))
                if not 0 < length <= MAX_BODY:
                    raise ValueError
                payload = json.loads(self.rfile.read(length))
                message, session_id = payload["message"], payload.get("session_id") or ""
                if not isinstance(message, str) or not isinstance(session_id, str):
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._json({"error": "bad request"}, HTTPStatus.BAD_REQUEST)

            session_id, session, lock = sessions.get(session_id)
            try:
                with lock:  # one question at a time per conversation
                    answer = assistant.ask(message, session)
            except Exception as error:
                print(f"hwqa: {type(error).__name__}: {error}", file=sys.stderr)
                return self._json({"error": "something went wrong"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            self._json({"session_id": session_id, **answer.to_dict()})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(assistant: Assistant, status: str, port: int) -> int:
    try:
        server = make_server(assistant, status, port)
    except OSError as error:
        print(f"Could not use port {port}: {error}. Try --port {port + 1}.", file=sys.stderr)
        return 1
    print(f"hwqa is running at http://127.0.0.1:{server.server_port}  ({status}). Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0
