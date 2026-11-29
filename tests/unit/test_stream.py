"""The trade_updates client: auth, listen, text and binary frames, de-duplication, reconnect (docs/alpaca-facts.md)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from quantdesk_core.config import Environment, Host, base_url_for

from doubles.rig import Rig
from quantdesk_execution.broker.stream import TradeUpdate, TradeUpdatesStream
from quantdesk_execution.outbox.machine import S

K = SecretStr("k")


class Conn:
    def __init__(self, frames: list[Any], stop: threading.Event) -> None:
        self.frames, self.stop = list(frames), stop
        self.sent: list[Any] = []

    def send(self, m: str) -> None:
        self.sent.append(json.loads(m))

    def recv(self, timeout: float | None = None) -> str | bytes:
        if not self.frames:
            self.stop.set()
            raise ConnectionError("closed")
        f = self.frames.pop(0)
        if isinstance(f, Exception):
            raise f
        return f if isinstance(f, (str, bytes)) else json.dumps(f)

    def close(self) -> None:
        pass


AUTH = {"stream": "authorization", "data": {"status": "authorized", "action": "authenticate"}}
LISTEN = {"stream": "listening", "data": {"streams": ["trade_updates"]}}


def upd(event: str, cid: str, status: str, filled: str, exec_id: str) -> dict[str, Any]:
    return {
        "stream": "trade_updates",
        "data": {
            "event": event,
            "execution_id": exec_id,
            "price": "20",
            "qty": "4",
            "position_qty": "4",
            "timestamp": "2026-12-01T15:31:00Z",
            "order": {
                "id": "b-1",
                "client_order_id": cid,
                "symbol": "ABC",
                "side": "buy",
                "qty": "10",
                "filled_qty": filled,
                "type": "limit",
                "limit_price": "20",
                "time_in_force": "day",
                "status": status,
                "filled_avg_price": "20",
            },
        },
    }


def test_the_stream_authenticates_listens_and_delivers_each_update_once() -> None:
    stop = threading.Event()
    got: list[TradeUpdate] = []
    frames = [
        AUTH,
        LISTEN,
        upd("partial_fill", "c1", "partially_filled", "4", "x1"),
        json.dumps(upd("partial_fill", "c1", "partially_filled", "4", "x1")).encode(),  # a binary repeat
        upd("fill", "c1", "filled", "10", "x2"),
    ]
    conns: list[Conn] = []

    def connect(url: str) -> Conn:
        assert url == base_url_for(Environment.LIVE, Host.TRADING_STREAM)
        conns.append(Conn(frames, stop))
        return conns[-1]

    s = TradeUpdatesStream(K, K, Environment.LIVE, got.append, connect=connect, sleep=lambda x: None)
    s.run(stop)
    assert [u.event for u in got] == ["partial_fill", "fill"] and got[1].order.filled_qty == 10
    assert conns[0].sent[0]["action"] == "auth" and conns[0].sent[1]["data"]["streams"] == ["trade_updates"]


def test_an_unauthorized_or_dropped_stream_reconnects_with_backoff_and_reports_down() -> None:
    stop = threading.Event()
    states: list[bool] = []
    sleeps: list[float] = []
    plans: list[list[Any]] = [
        [{"stream": "authorization", "data": {"status": "unauthorized"}}],
        [AUTH, LISTEN, ConnectionError("drop")],
        [AUTH, LISTEN],
    ]

    def connect(url: str) -> Conn:
        return Conn(plans.pop(0), stop)

    s = TradeUpdatesStream(
        K, K, Environment.LIVE, lambda u: None, connect=connect, sleep=sleeps.append, on_state=states.append
    )
    s.run(stop)
    assert sleeps[:2] == [1.0, 2.0] and states == [True, False, True, False] and s.reconnects >= 2


def test_stream_updates_resolve_legs_and_a_reconnect_re_reads_every_unresolved_leg(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 1, True
    doc = r.intent()
    r.submit(doc)
    t = r.trade(doc)
    leg = r.outbox.legs[t.entry_cid]
    assert leg.state is S.PENDING_UNRESOLVED
    r.b.rec(t.entry_cid).hidden = False
    r.gw.on_stream_state(True)  # reconnected: every unresolved leg is looked up again
    assert leg.state is S.WORKING
    r.b.fill(t.entry_cid, "20.00", qty=4)
    view = r.b.view(r.b.rec(t.entry_cid))
    r.gw.on_trade_update(TradeUpdate("partial_fill", view, None, 4, 4, "x9", ""))
    assert leg.filled_qty == 4
