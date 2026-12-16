import json
import shutil
import socket
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from owner_server import OwnerHandler, create_server


class OwnerChoiceTests(unittest.TestCase):
    def test_web_send_maps_dashboard_aliases_and_preserves_existing_choices(self):
        from fastapi.testclient import TestClient

        import app

        with TestClient(app.web.local()) as client, patch.object(
            app.process_message, "spawn", Mock(aio=AsyncMock()),
        ) as spawn:
            for user, sent, dispatched in (
                ("owner", "ok:12", "accepted:12"),
                ("owner", "no:12", "rejected:12"),
                ("owner", "accepted:12", "accepted:12"),
                ("owner", "ok:not-an-id", "ok:not-an-id"),
                ("200", "slot:12:11:00", "slot:12:11:00"),
                ("200", "ok:12", "ok:12"),
            ):
                with self.subTest(user=user, sent=sent):
                    before = spawn.aio.await_count
                    response = client.post("/api/send", json={"user": user, "choice": sent})
                    self.assertEqual(response.json(), {"ok": True})
                    self.assertEqual(spawn.aio.await_count, before + 1)
                    message = spawn.aio.await_args.args[0]
                    self.assertEqual(message["from"], "web-" + user)
                    self.assertEqual(message["interactive"]["button_reply"]["id"], dispatched)


class OrderBackend(BaseHTTPRequestHandler):
    def respond(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.path == "/api/orders?status=pending":
            self.respond(200, [{"id": 12, "status": "pending"}])
        else:
            self.respond(404, {"detail": "Missing"})

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/send" and self.headers["Content-Type"] == "application/json":
            self.respond(201, request)
        else:
            self.respond(400, {"detail": "Unexpected request"})


class OwnerServerTests(unittest.TestCase):
    def serve(self, server):
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def setUp(self):
        backend = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), OrderBackend))
        self.base = self.serve(create_server("127.0.0.1", 0, backend))

    def test_serves_dashboard(self):
        for path in ("/", "/owner"):
            with self.subTest(path=path), urlopen(self.base + path, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_type(), "text/html")
                self.assertIn(b"<title>Orders", response.read())

    def test_handler_sets_timeout_on_incoming_socket(self):
        incoming, peer = socket.socketpair()
        with incoming, peer:
            handler = OwnerHandler.__new__(OwnerHandler)
            handler.request = incoming
            handler.setup()
            try:
                self.assertEqual(incoming.gettimeout(), 10)
            finally:
                handler.finish()

    def test_proxies_orders_and_preserves_query(self):
        with urlopen(self.base + "/api/orders?status=pending", timeout=2) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], "application/json")
            self.assertEqual(json.load(response), [{"id": 12, "status": "pending"}])

    def test_proxies_owner_choice(self):
        payload = {"user": "owner", "choice": "ok:12"}
        request = Request(self.base + "/api/send", json.dumps(payload).encode(),
                          {"Content-Type": "application/json", "Origin": self.base})
        with urlopen(request, timeout=2) as response:
            self.assertEqual(response.status, 201)
            self.assertEqual(response.headers["Content-Type"], "application/json")
            self.assertEqual(json.load(response), payload)

    def test_proxies_backend_error_body_and_type(self):
        with self.assertRaises(HTTPError) as result:
            urlopen(self.base + "/api/missing", timeout=2)
        with result.exception as response:
            self.assertEqual(response.code, 404)
            self.assertEqual(response.headers["Content-Type"], "application/json")
            self.assertEqual(json.load(response), {"detail": "Missing"})

    def test_rejects_cross_origin_post(self):
        request = Request(self.base + "/api/send", b"{}", {"Origin": "https://example.org"})
        with self.assertRaises(HTTPError) as result:
            urlopen(request, timeout=2)
        with result.exception as response:
            self.assertEqual(response.code, 403)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the browser-script test")
    def test_dashboard_script(self):
        test = Path(__file__).with_name("test_owner_page.js")
        run = subprocess.run(["node", str(test)], capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
