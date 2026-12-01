"""A release host on localhost for the download tests: paths map to responses."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class Route:
    body: bytes = b""
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    # Send this many bytes of the body, then drop the connection.
    cut_after: int | None = None


@dataclass
class FakeHost:
    base: str
    routes: dict[str, Route]
    requests: list[str]

    def add(self, path: str, body: bytes = b"", **kwargs) -> None:
        self.routes[path] = Route(body, **kwargs)


@contextmanager
def fake_host() -> Iterator[FakeHost]:
    routes: dict[str, Route] = {}
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - the http.server API
            requests.append(self.path)
            route = routes.get(self.path)
            if route is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(route.status)
            headers = {"Content-Length": str(len(route.body)), **route.headers}
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            body = route.body if route.cut_after is None else route.body[: route.cut_after]
            self.wfile.write(body)
            if route.cut_after is not None:
                self.wfile.flush()
                self.close_connection = True

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield FakeHost(f"http://127.0.0.1:{server.server_address[1]}", routes, requests)
    finally:
        server.shutdown()
        server.server_close()
