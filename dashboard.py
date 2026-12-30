"""The page of the dashboard. Only this PC reaches it, only with the random word in the address, and no other web page can use it."""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hub import Hub, Refused

HERE = Path(__file__).resolve().parent
PAGE = HERE / "dashboard.html"
RULES = "default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{}'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class Dashboard:
    def __init__(self, hub: Hub):
        self.hub, self.word, self.app = hub, secrets.token_urlsafe(24), None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, code: int, body: bytes, kind: str = "application/json", **more) -> None:
                self.send_response(code)
                for k, v in {"Content-Type": kind + "; charset=utf-8", "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", **more}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def allowed(self, rest: str) -> bool:
                here = f"127.0.0.1:{outer.server.server_port}"
                good = self.headers.get("Host") == here and secrets.compare_digest(self.path.encode(), f"/{outer.word}/{rest}".encode())
                if self.command == "POST":
                    good = good and self.headers.get("Origin") == f"http://{here}" and self.headers.get("Content-Type", "").startswith("application/json")
                return good

            timeout = 10  # for a sender that announces more than it sends

            def do_GET(self) -> None:
                if self.allowed(""):
                    n = secrets.token_urlsafe(12)
                    return self.answer(200, PAGE.read_text("utf8").replace("__NONCE__", n).encode(), "text/html", **{"Content-Security-Policy": RULES.format(n)})
                if self.allowed("state"):
                    return self.answer(200, json.dumps(outer.hub.state()).encode())
                self.answer(404, b"{}")

            def do_POST(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size) if 0 < size <= 10_000 else b""  # read before a refusal too, else Windows cuts the connection
                if not self.allowed("do") or not body:
                    return self.answer(404, b"{}")
                try:
                    d = json.loads(body)
                    outer.hub.do(str(d.pop("do", "")), d)
                    self.answer(200, b"{}")
                except Refused as e:
                    self.answer(400, json.dumps({"error": str(e)}).encode())
                except Exception as e:  # never the text of the error: it could hold a key
                    self.answer(500, json.dumps({"error": f"That did not work ({type(e).__name__})."}).encode())

            def log_message(self, *_) -> None:
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *_: None  # a window that closes in the middle of an answer is no error
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/{self.word}/"

    def open(self) -> None:
        """The app window runs as its own program, so that a problem there never stops Jarvis. A second click brings it to the front."""
        if self.app and self.app.poll() is None:
            self.app.stdin.write(b"front\n")
            self.app.stdin.flush()
            return
        self.app = subprocess.Popen([sys.executable, str(HERE / "app.py")], stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        self.app.stdin.write(self.url.encode() + b"\n")  # not on the command line, where other programs could read it
        self.app.stdin.flush()

    def close(self) -> None:
        if self.app and self.app.poll() is None:
            self.app.terminate()
        self.server.shutdown()
