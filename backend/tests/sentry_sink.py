"""A local stand-in for Sentry's server: a real process sends its events here (ticket 08-01).

The events are the real SDK's own output from a real worker child process, read from the other end
of the wire, so a setting that never reached the SDK shows (lessons/tools-and-editing.md, 04-10).
"""

import gzip
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from sentry_sdk.envelope import Envelope

# A made-up DSN: the key is a readable word, so no secret scanner takes it for a key.
DSN_KEY = "sinkkey"


class Sink:
    def __init__(self, server: ThreadingHTTPServer) -> None:
        self._server = server
        self._lock = threading.Lock()
        self._events: list[Any] = []

    @property
    def dsn(self) -> str:
        return f"http://{DSN_KEY}@127.0.0.1:{self._server.server_address[1]}/1"

    def add(self, envelope: Envelope) -> None:
        event = envelope.get_event()
        if event is not None:
            with self._lock:
                self._events.append(event)

    def events(self) -> list[Any]:
        with self._lock:
            return list(self._events)


@contextmanager
def sentry_sink() -> Iterator[Sink]:
    sink: Sink

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            sink.add(Envelope.deserialize(body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format: str, *args: Any) -> None:
            """No line per request on the test's output."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    sink = Sink(server)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield sink
    finally:
        server.shutdown()
        server.server_close()
