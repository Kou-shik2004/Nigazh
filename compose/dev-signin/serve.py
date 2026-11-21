"""Development only: Clerk sign-in, then the API's Swagger with a fresh token on every call.

Until the frontend exists (F1) this is how a signed-in route is tried by hand: Clerk's tokens last
60 seconds, so pasting one into Swagger's Authorize would need renewing every minute. `/api/*` is passed
on to the app, so the browser sees one origin and needs no CORS. The publishable key is public.
"""

import os
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
API = os.environ["API_URL"]
PUBLISHABLE_KEY = os.environ.get("CLERK_PUBLISHABLE_KEY", "")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(HERE), **kwargs)

    def _send(self, status: int, data: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _proxy(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        request = urllib.request.Request(API + self.path, data=body, method=self.command)
        # The app answers only the Host names it is set to (CONCERT_CORE_ALLOWED_HOSTS).
        request.add_header("Host", "localhost")
        for name in ("Authorization", "Content-Type", "If-Match", "Idempotency-Key"):
            if value := self.headers.get(name):
                request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310
                status, data, kind = answer.status, answer.read(), answer.headers["Content-Type"]
        except urllib.error.HTTPError as error:
            status, data, kind = error.code, error.read(), error.headers["Content-Type"]
        self._send(status, data, kind or "application/json")

    def do_GET(self) -> None:
        if self.path.startswith("/api/"):
            self._proxy()
        elif self.path == "/pk":
            self._send(200, PUBLISHABLE_KEY.encode(), "text/plain")
        else:
            self.path = "/index.html"
            super().do_GET()

    do_POST = do_PUT = do_PATCH = do_DELETE = _proxy

    def log_message(self, format: str, *args: object) -> None:
        # The request line only; never a header (the token).
        print(self.address_string(), format % args, flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 5173), Handler).serve_forever()  # noqa: S104
