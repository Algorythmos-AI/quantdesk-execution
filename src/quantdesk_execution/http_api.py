"""Execution's HTTP API (docs/engine-api.md has every shape). One listener, port 8000 (`QD_PORT`), reachable on
`qd-engines` (the engines) and `qd-internal` (api, market-data).

Engine routes, authenticated with the engine's machine key (core's HMAC headers `x-qd-timestamp`, `x-qd-key-id`,
`x-qd-signature`; a POST signs `<ts>.<body>`, a GET signs `<ts>.GET <path>[?<query>]`; ±300 s; a POST signature is
accepted once). The key decides the engine: an intent, a heartbeat or a read for any other engine is refused.

    POST /v1/intents               202 accepted | 200 duplicate or already_protected | 409 duplicate, different terms
                                   | 422 refused (reason codes; a re-post of a refused intent gets them again)
                                   | 503 OUTCOME_UNKNOWN | 400 NOT_JSON, NOT_AN_OBJECT, INTENT_INVALID
                                   | 401 UNAUTHENTICATED, REPLAYED | 413 BODY_TOO_LARGE | 405 outside /v1/
    POST /v1/heartbeat             200
    GET  /v1/intents/{intent_id}   200 lifecycle and fills | 404
    GET  /v1/state/{engine}        200 the engine's state (engine_state@1) | 403 another engine's
    GET  /v1/reconcile/{engine}    200 the reconcile part of the state

Read-only relays for quantdesk-market-data, which may not reach the trading host (no caller credential; bodies as
the broker gives them; cached; a relay budget of their own, 40 a minute):

    GET /calendar?start=&end=      /v2/calendar          GET /clock               /v2/clock
    GET /option/contracts/{root}   /v2/options/contracts GET /assets?status=&asset_class=   /v2/assets

    GET /health                    health@1 (503 when down); also the image's HEALTHCHECK reads /data/health.json
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import SecretStr
from quantdesk_core.publish import verify

from quantdesk_execution.gateway import Gateway, RelayBudgetError

MAX_BODY: Final = 65536
ENGINE_RE: Final = re.compile(r"[a-z][a-z0-9_]{1,23}")
CONFLICT: Final = frozenset({"DUPLICATE_TERMS_DIFFER", "ID_TERMS_MISMATCH"})
CONTRACT_PARAMS: Final = (
    "expiration_date",
    "expiration_date_gte",
    "expiration_date_lte",
    "type",
    "strike_price_gte",
    "strike_price_lte",
    "status",
    "limit",
    "page_token",
    "root_symbol",
    "style",
)
ASSET_PARAMS: Final = ("status", "asset_class", "exchange", "attributes")


class EngineKeys:
    """`qd_engine_keys`: `{"<key id>": {"engine": "<engine>", "key": "<secret>"}, ...}` (a secret file)."""

    def __init__(self, keys: Mapping[str, tuple[str, SecretStr]]) -> None:
        self.by_id = dict(keys)

    @classmethod
    def parse(cls, raw: SecretStr) -> EngineKeys:
        doc = json.loads(raw.get_secret_value())
        out = {}
        for kid, v in doc.items():
            if not isinstance(v, dict) or not ENGINE_RE.fullmatch(str(v.get("engine", ""))) or not v.get("key"):
                raise ValueError("ENGINE_KEYS_INVALID")
            out[str(kid)] = (str(v["engine"]), SecretStr(str(v["key"])))
        return cls(out)

    def secrets(self) -> dict[str, SecretStr]:
        return {k: v[1] for k, v in self.by_id.items()}


class Replay:
    """POST signatures seen in the last window: an identical POST is a replay."""

    def __init__(self, window_s: float = 600.0, clock: Callable[[], float] = time.time) -> None:
        self.window_s, self.clock = window_s, clock
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def first(self, sig: str) -> bool:
        now = self.clock()
        with self._lock:
            self._seen = {k: t for k, t in self._seen.items() if now - t < self.window_s}
            if sig in self._seen:
                return False
            self._seen[sig] = now
            return True


def handler(
    gw: Gateway, keys: EngineKeys, version: str, clock: Callable[[], float] = time.time
) -> type[BaseHTTPRequestHandler]:
    replay = Replay(clock=clock)

    class H(BaseHTTPRequestHandler):
        server_version = "qd-execution"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:
            return  # structured logs come from the gateway

        def _send(self, code: int, doc: Any) -> None:
            body = json.dumps(doc, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _err(self, code: int, *codes: str) -> None:
            self._send(code, {"status": "refused", "codes": list(codes)})

        def _engine(self, signed: bytes) -> str | None:
            kid = verify(signed, dict(self.headers.items()), keys.secrets(), clock())
            return keys.by_id[kid][0] if kid else None

        # ---- GET -------------------------------------------------------------------------------------------------
        def do_GET(self) -> None:
            u = urlsplit(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path
            if path == "/health":
                doc = gw.health_doc(version)
                self._send(503 if doc["status"] == "down" else 200, doc)
                return
            if path.startswith("/v1/"):
                self._engine_get(path, u.query)
                return
            relay = self._relay_target(path, qs)
            if relay is None:
                self._err(404, "NOT_FOUND")
                return
            try:
                self._send(200, gw.relay(*relay))
            except ValueError:
                self._err(400, "BAD_REQUEST")
            except RelayBudgetError:
                self._err(503, "RELAY_BUDGET")
            except Exception:  # noqa: BLE001 — a broker that cannot be read is a 503, never a guess
                self._err(503, "UPSTREAM_UNAVAILABLE")

        def _relay_target(self, path: str, qs: dict[str, str]) -> tuple[str, dict[str, str]] | None:
            if path == "/calendar":
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", qs.get("start", "")) or not re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}", qs.get("end", "")
                ):
                    return ("", {})  # ValueError below: 400
                return "/v2/calendar", {"start": qs["start"], "end": qs["end"]}
            if path == "/clock":
                return "/v2/clock", {}
            if path.startswith("/option/contracts/"):
                root = unquote(path.removeprefix("/option/contracts/"))
                if not re.fullmatch(r"[A-Z]{1,6}", root):
                    return ("", {})
                return "/v2/options/contracts", {
                    "underlying_symbols": root,
                    **{k: qs[k] for k in CONTRACT_PARAMS if k in qs},
                }
            if path == "/assets":
                return "/v2/assets", {k: qs[k] for k in ASSET_PARAMS if k in qs}
            return None

        def _engine_get(self, path: str, query: str) -> None:
            engine = self._engine(f"GET {path}{'?' + query if query else ''}".encode())
            if engine is None:
                self._err(401, "UNAUTHENTICATED")
                return
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[1] == "intents":
                view = gw.intent_view(parts[2], engine)
                if view is None:
                    self._err(404, "NOT_FOUND")
                else:
                    self._send(200, view)
            elif len(parts) == 3 and parts[1] in ("state", "reconcile"):
                if parts[2] != engine:
                    self._err(403, "ENGINE_NOT_AUTHENTICATED")
                elif parts[1] == "state":
                    self._send(200, gw.engine_state(engine))
                else:
                    self._send(200, gw.reconcile_state())
            else:
                self._err(404, "NOT_FOUND")

        # ---- POST ------------------------------------------------------------------------------------------------
        def do_POST(self) -> None:
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_BODY:
                self.close_connection = True
                self._err(413, "BODY_TOO_LARGE")
                return
            body = self.rfile.read(n)  # read before any answer: a refusal never resets the caller mid-send (E28)
            if self.path not in ("/v1/intents", "/v1/heartbeat"):
                self._err(404 if self.path.startswith("/v1/") else 405, "NOT_FOUND")
                return
            engine = self._engine(body)
            if engine is None:
                self._err(401, "UNAUTHENTICATED")
                return
            if not replay.first(str(self.headers.get("x-qd-signature", ""))):
                self._err(401, "REPLAYED")
                return
            try:
                doc = json.loads(body or b"{}")
            except ValueError:
                self._err(400, "NOT_JSON")
                return
            if not isinstance(doc, dict):
                self._err(400, "NOT_AN_OBJECT")
                return
            if self.path == "/v1/heartbeat":
                gw.heartbeat(engine)
                self._send(200, {"status": "ok", "codes": []})
                return
            res = gw.submit(doc, engine)
            if res.status == "accepted":
                code = 202
            elif res.status in ("duplicate", "already_protected"):
                code = 200
            elif res.status == "unknown":
                code = 503  # OUTCOME_UNKNOWN: re-post the same intent later to learn the outcome
            elif CONFLICT & set(res.codes):
                code = 409
            elif "INTENT_INVALID" in res.codes:
                code = 400
            else:
                code = 422
            self._send(code, res.doc())

    return H


class Server:
    def __init__(self, gw: Gateway, keys: EngineKeys, version: str, port: int, host: str = "0.0.0.0") -> None:  # noqa: S104
        self.httpd = ThreadingHTTPServer((host, port), handler(gw, keys, version))
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="http-api", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
