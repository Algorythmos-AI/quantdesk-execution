"""The interfaces other repos rely on: api arming and disarm reports, market-data arrival marks and quotes, the
per-engine intent sockets, and the calendar and clock relay."""

from __future__ import annotations

import contextlib
import http.client
import json
import socket
import socketserver
import threading
import time
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr
from quantdesk_core import contracts
from quantdesk_core.publish import sign
from quantdesk_core.safety import DisarmReason

from doubles.rig import Rig
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.http_api import EngineKeys, handler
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
    r.gw.disarm(DisarmReason.LATCH)
    r.gw.poll()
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
    assert c.report_disarm({"type": "disarm"}) == (200, ())
    p = seen[1]
    assert p.url.path == "/ingest/disarm" and p.headers["x-qd-signature"] == sign(
        p.content, key, int(p.headers["x-qd-timestamp"])
    )
    assert int(p.headers["x-qd-timestamp"]) > 1764421800  # every send has its own second (the api's replay rule)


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


class _UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """The API's handler on a Unix socket: the tests block every TCP connect, and the handler is transport-blind."""

    daemon_threads = True

    def get_request(self) -> tuple[socket.socket, Any]:
        req, _ = super().get_request()
        return req, ("test", 0)


KEYS = EngineKeys({"gh-1": ("gap_hunter", SecretStr("k-gh")), "oc-1": ("options_clone", SecretStr("k-oc"))})


@contextlib.contextmanager
def served(r: Rig) -> Iterator[str]:
    path = f"/tmp/qd-api-{uuid.uuid4().hex[:12]}.sock"  # unique per use: no stale socket from another run (E28)
    Path(path).unlink(missing_ok=True)
    srv = _UnixHTTPServer(path, handler(r.gw, KEYS, "0.1.0"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield path
    finally:
        srv.shutdown()
        srv.server_close()
        Path(path).unlink(missing_ok=True)


def signed(path: str, method: str, url: str, kid: str | None, body: Any = None) -> tuple[int, Any]:
    raw = b"" if body is None else json.dumps(body).encode()
    ts = int(time.time())
    headers = {"Content-Type": "application/json"}
    if kid is not None:
        key = KEYS.by_id[kid][1]
        what = raw if method == "POST" else f"GET {url}".encode()
        headers |= {"x-qd-timestamp": str(ts), "x-qd-key-id": kid, "x-qd-signature": sign(what, key, ts)}
    c = UnixConn(path)
    c.request(method, url, body=raw if method == "POST" else None, headers=headers)
    resp = c.getresponse()
    return resp.status, json.loads(resp.read())


def test_the_engine_api_authenticates_by_key_and_maps_answers_to_status_codes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    with served(r) as p:
        doc = r.intent()
        assert signed(p, "POST", "/v1/intents", None, doc)[0] == 401
        assert signed(p, "POST", "/v1/intents", "oc-1", doc)[1]["codes"] == ["ENGINE_NOT_AUTHENTICATED"]
        code, ans = signed(p, "POST", "/v1/intents", "gh-1", doc)
        assert code == 202 and ans["status"] == "accepted"
        again = {**doc, "created_at": "2026-12-01T10:30:05-05:00"}
        assert signed(p, "POST", "/v1/intents", "gh-1", again)[0] == 200
        bad = {**doc, "qty": 3}
        assert signed(p, "POST", "/v1/intents", "gh-1", bad)[0] == 409
        refused = r.intent(symbol="XYZ", limit=10.0, stop=9.5)  # no quote for XYZ
        code, ans = signed(p, "POST", "/v1/intents", "gh-1", refused)
        assert code == 422 and "QUOTE_MISSING" in ans["codes"]
        assert signed(p, "POST", "/v1/heartbeat", "gh-1", {})[0] == 200
        code, view = signed(p, "GET", f"/v1/intents/{doc['intent_id']}", "gh-1")
        assert code == 200 and view["state"] == "entering" and view["legs"][0]["client_order_id"].endswith("-e0")
        assert signed(p, "GET", f"/v1/intents/{doc['intent_id']}", "oc-1")[0] == 404
        assert signed(p, "GET", "/v1/state/options_clone", "gh-1")[0] == 403


def test_a_replayed_post_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    with served(r) as p:
        ts = int(time.time())
        raw = b"{}"
        h = {
            "x-qd-timestamp": str(ts),
            "x-qd-key-id": "gh-1",
            "x-qd-signature": sign(raw, KEYS.by_id["gh-1"][1], ts),
            "Content-Type": "application/json",
        }
        out = []
        for _ in range(2):
            c = UnixConn(p)
            c.request("POST", "/v1/heartbeat", body=raw, headers=h)
            out.append(c.getresponse().status)
        assert out == [200, 401]


def test_the_engine_state_holds_everything_an_engine_needs_to_trade(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    with served(r) as p:
        code, st = signed(p, "GET", "/v1/state/gap_hunter", "gh-1")
    assert code == 200 and st["armed"] and st["kill_state"] == 0 and st["ledger_ok"]
    (pos,) = st["positions"]
    assert pos["qty"] == 10 and pos["protected_at_broker"] and pos["stop_order_ids"] == [t.stop_broker_id]
    assert st["budget_usd"] == 5000 and st["left_usd"] == 4800 and st["reconcile"]["clean"]
    assert any(w["broker_order_id"] == t.stop_broker_id for w in st["working_orders"])


def test_the_relays_serve_the_broker_bodies_cached_and_within_a_budget(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    with served(r) as p:
        code, rows = signed(p, "GET", "/calendar?start=2026-12-21&end=2026-12-26", None)
        assert code == 200 and [x["date"] for x in rows] == ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
        assert signed(p, "GET", "/calendar?start=2026-12-21&end=2026-12-26", None)[0] == 200
        assert len([x for x in r.b.relayed if x[0] == "/v2/calendar"]) == 1  # cached
        assert set(signed(p, "GET", "/clock", None)[1]) == {"timestamp", "is_open", "next_open", "next_close"}
        code, body = signed(p, "GET", "/option/contracts/ABC?expiration_date=2026-12-04&evil=1", None)
        assert code == 200 and body["option_contracts"]
        assert r.b.relayed[-1] == (
            "/v2/options/contracts",
            {"underlying_symbols": "ABC", "expiration_date": "2026-12-04"},
        )
        assert signed(p, "GET", "/assets?status=active&asset_class=us_equity", None)[0] == 200
        assert signed(p, "GET", "/calendar?start=bad", None)[0] == 400
        assert signed(p, "POST", "/calendar", None, {})[0] == 405
        r.gw.RELAY_PER_MIN = len(r.gw._relay_calls)
        assert signed(p, "GET", "/assets?status=inactive", None)[1]["codes"] == ["RELAY_BUDGET"]
        r.gw.RELAY_PER_MIN = 40
        r.b.fail_reads = 99
        assert signed(p, "GET", "/assets?status=x", None)[0] == 503


def test_the_scheduled_jobs_are_read_only_they_send_and_cancel_nothing(tmp_path: Path) -> None:
    from quantdesk_execution import jobs

    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)  # a missing stop the serving gateway would re-rest
    lines = len(r.journal.records())
    placed, statuses_before = list(r.b.placed), {o.id: o.status for o in r.b.orders.values()}
    serve = r.gw
    jobs.write_health(serve, r.data / "health.json", "1.0.0")  # what serve's loop writes after every poll
    r.build(job=True)  # a second process on the same disk: `docker compose run --rm job ...`
    assert jobs.arm_window_check(r.gw) == jobs.OK  # serve holds the lease and every check passes
    assert jobs.readiness_codes(r.gw) == []
    assert jobs.eod_reconcile(r.gw, r.b, r.data) in (jobs.OK, jobs.REFUSED)
    jobs.expiry_sweep(r.gw)
    r.gw.poll()  # even a poll from a job process cannot write
    assert r.b.placed == placed and {o.id: o.status for o in r.b.orders.values()} == statuses_before
    assert len(r.journal.records()) == lines
    assert serve.lease.ok()
    r.clock.sleep(600)  # serve has stopped renewing: the lease runs out
    assert "GATEWAY_NOT_RUNNING" in jobs.readiness_codes(r.gw)
