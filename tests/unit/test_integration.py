"""The interfaces other repos rely on: api arming and disarm reports, market-data arrival marks and quotes, the
per-engine intent sockets, and the calendar and clock relay."""

from __future__ import annotations

import http.client
import json
import socket
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr
from quantdesk_core import contracts
from quantdesk_core.publish import sign

from doubles.rig import Rig
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.intent_server import IntentServer, _handler, _UnixHTTPServer
from quantdesk_execution.quotes import MarketData


class UnixConn(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("localhost")
        self.path_ = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.path_)
        self.sock = s


def _call(path: str, method: str, url: str, body: Any = None) -> tuple[int, Any]:
    c = UnixConn(path)
    c.request(
        method, url, body=None if body is None else json.dumps(body), headers={"Content-Type": "application/json"}
    )
    r = c.getresponse()
    return r.status, json.loads(r.read())


def test_the_arming_comes_from_the_api_and_an_owner_disarm_there_ends_it(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed() and (r.data / "armed").exists()
    r.arm_record = None  # the owner disarmed in the console; the api's newest row is a disarm
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_an_unreachable_arming_source_turns_entries_off(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.arm_down = True
    r.gw.poll()
    r.quotes.set("ABC", "19.99", "20.01")
    assert "DISARMED_ARM_SOURCE_UNREACHABLE" in r.submit(r.intent()).codes


def test_a_gateway_disarm_is_reported_to_the_api_as_a_control_record(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.disarm("LATCH")
    (rec,) = r.disarm_reports
    assert contracts.errors("control", rec) == [] and rec["type"] == "disarm" and rec["reason_code"] == "LATCH"


def test_an_accepted_intent_posts_an_arrival_mark(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, _ = r.entered(fill=False)
    assert r.arrivals == [(doc["intent_id"], "ABC", None)]


def test_the_api_client_signs_the_get_request_line_and_reads_the_arm(tmp_path: Path) -> None:
    key = SecretStr("s3cret")
    seen: list[httpx.Request] = []
    rec = {"schema": "quantdesk/control@1", "type": "arm"}

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.method == "GET":
            return httpx.Response(200, json={"arms": [{"account_ref": "live-main", "armed": True, "record": rec}]})
        return httpx.Response(200, json={"status": "stored"})

    c = ApiClient("http://api:8000", "gateway-1", key, transport=httpx.MockTransport(h), clock=lambda: 1764421800)
    assert c.arm_record("live-main") == rec
    g = seen[0]
    assert g.headers["x-qd-signature"] == sign(b"GET /control/state", key, 1764421800)
    assert c.report_disarm({"type": "disarm"}) is True
    p = seen[1]
    assert p.url.path == "/ingest/disarm" and p.headers["x-qd-signature"] == sign(p.content, key, 1764421800)


def test_market_data_quotes_fail_closed_on_unknown_halts_and_unusable_quotes() -> None:
    doc = {
        "symbol": "ABC",
        "feed": "sip",
        "bid": 10.0,
        "ask": 10.02,
        "ts": "2026-12-01T15:00:00+00:00",
        "halt": {"state": "unknown"},
        "usable": False,
    }

    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/quote/ABC":
            return httpx.Response(200, json=doc)
        if req.url.path.startswith("/halt/"):
            return httpx.Response(503, json={"error": {"codes": ["ENTITLEMENT_NOT_VERIFIED"]}})
        return httpx.Response(200, json={"intent_id": "x"})

    md = MarketData("http://market-data:8081", transport=httpx.MockTransport(h))
    q = md.quote("ABC", option=False)
    assert q is not None and q.halted and not q.usable and q.bid == Decimal("10.0")
    assert md.market_halt() is True  # unreadable is a halt
    assert md.quote("ZZZ", option=False) is None
    assert md.arrival("qd-x", "ABC", None) is True


def test_each_engine_has_its_own_socket_and_cannot_post_as_another(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    sock_dir = Path("/tmp") / f"qd-{abs(hash(tmp_path)) % 10**8}"  # AF_UNIX paths are short
    srv = IntentServer(r.gw, sock_dir, r.engines, "0.1.0", None)
    srv.start()
    try:
        gh, oc = str(sock_dir / "gap_hunter" / "intents.sock"), str(sock_dir / "options_clone" / "intents.sock")
        assert _call(gh, "POST", "/v1/heartbeat", {})[0] == 200
        code, ans = _call(oc, "POST", "/v1/intents", r.intent())  # a gap_hunter intent on the clone's socket
        assert code == 200 and ans["codes"] == ["ENGINE_NOT_AUTHENTICATED"]
        code, ans = _call(gh, "POST", "/v1/intents", r.intent())
        assert ans["status"] == "accepted"
        assert _call(gh, "GET", "/health")[1]["schema"] == "quantdesk/health@1"
    finally:
        srv.stop()
        for p in sorted(sock_dir.rglob("*"), reverse=True):
            p.unlink() if p.is_file() or p.is_socket() else p.rmdir()
        sock_dir.rmdir()


def test_the_internal_listener_relays_calendar_and_clock_and_takes_no_post(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    path = f"/tmp/qd-int-{abs(hash(tmp_path)) % 10**8}.sock"
    srv = _UnixHTTPServer(path, _handler(r.gw, None, "0.1.0"))
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        code, rows = _call(path, "GET", "/calendar?start=2026-12-21&end=2026-12-26")
        assert code == 200 and [x["date"] for x in rows] == ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
        assert rows[-1]["close"] == "13:00"
        code, clock = _call(path, "GET", "/clock")
        assert code == 200 and set(clock) == {"timestamp", "is_open", "next_open", "next_close"}
        assert _call(path, "GET", "/calendar?start=bad")[0] == 400
        assert _call(path, "POST", "/v1/intents", r.intent())[0] == 405
        r.b.fail_reads = 99
        r.gw._relay.clear()
        assert _call(path, "GET", "/calendar?start=2026-12-01&end=2026-12-02")[0] == 503
    finally:
        srv.shutdown()
        srv.server_close()
        Path(path).unlink(missing_ok=True)
