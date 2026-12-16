"""Serve the owner page and relay its API calls to the order backend."""

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


DEFAULT_BACKEND_URL = "https://aida-daniyarova5--shopagent-web.us-east.modal.run"
OWNER_PAGE = Path(__file__).with_name("owner.html")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OwnerHandler(BaseHTTPRequestHandler):
    timeout = 10

    def _send(self, status, content_type, body):
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _proxy(self, body=None):
        headers = {}
        if content_type := self.headers.get("Content-Type"):
            headers["Content-Type"] = content_type
        request = Request(self.server.backend_url + self.path, data=body, headers=headers, method=self.command)
        try:
            response = build_opener(NoRedirect).open(request, timeout=15)
        except HTTPError as error:
            response = error
        except (URLError, TimeoutError):
            self.send_error(502, "Order backend unavailable")
            return
        try:
            with response:
                status = response.status
                content_type = response.headers.get("Content-Type")
                payload = response.read()
        except (TimeoutError, OSError):
            self.send_error(502, "Order backend response could not be read")
            return
        self._send(status, content_type, payload)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/owner"):
            self._send(200, "text/html; charset=utf-8", OWNER_PAGE.read_bytes())
        elif path.startswith("/api/"):
            self._proxy()
        else:
            self.send_error(404)

    def do_POST(self):
        if not urlsplit(self.path).path.startswith("/api/"):
            self.send_error(404)
            return
        if origin := self.headers.get("Origin"):
            if urlsplit(origin).netloc != self.headers.get("Host"):
                self.send_error(403, "Cross-origin request blocked")
                return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_error(411)
            return
        if not 0 <= length <= 1_048_576:
            self.send_error(413)
            return
        self._proxy(self.rfile.read(length))


def create_server(host, port, backend_url=None):
    server = ThreadingHTTPServer((host, port), OwnerHandler)
    server.backend_url = (backend_url or os.environ.get("BACKEND_URL") or DEFAULT_BACKEND_URL).rstrip("/")
    return server


if __name__ == "__main__":
    with create_server("0.0.0.0", int(os.environ.get("PORT", "8080"))) as server:
        server.serve_forever()
