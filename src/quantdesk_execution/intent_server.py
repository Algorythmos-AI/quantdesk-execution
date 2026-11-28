"""The intent server: where the engines post intents, plus a read-only internal listener.

Transport and authentication: one Unix-domain socket PER ENGINE, `/data/intents/<engine>/intents.sock`. The socket a
request arrives on IS the engine's identity, and an intent whose `engine` is not that socket's engine is refused
(ENGINE_NOT_AUTHENTICATED). Engines hold no credential: quantdesk-infra mounts each engine's socket folder into that
engine's containers only (its service and its job container), so no other container can reach it. There is no TCP
listener for intents at all.

    POST /v1/intents     body: one intent@1 document  -> 200 {"status": accepted|duplicate|refused, "codes": [...], ...}
    POST /v1/heartbeat   body: {} (the socket names the engine) -> 200 {"status": "ok"}
    GET  /health         -> 200 health@1 (503 when down)

A refusal is a 200 with codes (the engine asked; the gateway answered). A 4xx means the request itself was malformed.
Bodies are capped at 64 KiB.

The internal listener (`QD_INTERNAL_PORT`, default 8000, `http://execution:8000` on qd-internal) serves reads only and
accepts no POST:

    GET /health                   health@1, for the api's aggregation
    GET /calendar?start=&end=     the broker's session rows `[{date, open, close}]` (HH:MM, New York), relayed
                                  read-only for quantdesk-market-data, which may not reach the trading host
    GET /clock                    the broker's clock `{timestamp, is_open, next_open, next_close}`, relayed
"""

from __future__ import annotations

import datetime as dt
import json
import socket
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

from quantdesk_execution.gateway import Gateway

MAX_BODY: Final = 65536


class _UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self) -> tuple[socket.socket, Any]:
        req, _ = super().get_request()
        return req, ("unix", 0)


def _handler(gw: Gateway, engine: str | None, version: str) -> type[BaseHTTPRequestHandler]:
    class H(BaseHTTPRequestHandler):
        server_version = "qd-execution"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            return  # structured logs come from the gateway; request lines would carry nothing useful

        def _send(self, code: int, doc: Any) -> None:
            body = json.dumps(doc, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            u = urlsplit(self.path)
            if u.path == "/health":
                doc = gw.health_doc(version)
                self._send(503 if doc["status"] == "down" else 200, doc)
            elif u.path == "/calendar" and engine is None:
                qs = parse_qs(u.query)
                try:
                    start = dt.date.fromisoformat(qs["start"][0])
                    end = dt.date.fromisoformat(qs["end"][0])
                except (KeyError, IndexError, ValueError):
                    self._send(400, {"error": {"codes": ["BAD_REQUEST"]}})
                    return
                try:
                    self._send(200, gw.relay_calendar(start, end))
                except ValueError:
                    self._send(400, {"error": {"codes": ["CALENDAR_RANGE"]}})
                except Exception:  # noqa: BLE001 — a broker that cannot be read is a 503, never a guess
                    self._send(503, {"error": {"codes": ["CALENDAR_UNAVAILABLE"]}})
            elif u.path == "/clock" and engine is None:
                try:
                    self._send(200, gw.relay_clock())
                except Exception:  # noqa: BLE001
                    self._send(503, {"error": {"codes": ["CLOCK_UNAVAILABLE"]}})
            else:
                self._send(404, {"status": "refused", "codes": ["NOT_FOUND"]})

        def do_POST(self) -> None:
            if engine is None:
                self._send(405, {"status": "refused", "codes": ["METHOD_NOT_ALLOWED"]})
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_BODY:
                self._send(413, {"status": "refused", "codes": ["BODY_TOO_LARGE"]})
                return
            try:
                doc = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                self._send(400, {"status": "refused", "codes": ["NOT_JSON"]})
                return
            if not isinstance(doc, dict):
                self._send(400, {"status": "refused", "codes": ["NOT_AN_OBJECT"]})
                return
            if self.path == "/v1/heartbeat":
                gw.heartbeat(engine)
                self._send(200, {"status": "ok", "codes": []})
            elif self.path == "/v1/intents":
                self._send(200, gw.submit(doc, engine).doc())
            else:
                self._send(404, {"status": "refused", "codes": ["NOT_FOUND"]})

    return H


class IntentServer:
    def __init__(
        self, gw: Gateway, socket_dir: Path, engines: tuple[str, ...], version: str, internal_port: int | None
    ) -> None:
        self.servers: list[socketserver.BaseServer] = []
        socket_dir.mkdir(parents=True, exist_ok=True)
        for e in engines:
            d = socket_dir / e
            d.mkdir(parents=True, exist_ok=True)
            path = d / "intents.sock"
            path.unlink(missing_ok=True)
            srv = _UnixHTTPServer(str(path), _handler(gw, e, version))
            path.chmod(0o660)
            self.servers.append(srv)
        if internal_port is not None:  # reads only: health, calendar, clock
            srv2 = ThreadingHTTPServer(("0.0.0.0", internal_port), _handler(gw, None, version))  # noqa: S104
            self.servers.append(srv2)
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        for s in self.servers:
            t = threading.Thread(target=s.serve_forever, name="intent-server", daemon=True)
            t.start()
            self.threads.append(t)

    def stop(self) -> None:
        for s in self.servers:
            s.shutdown()
            s.server_close()
