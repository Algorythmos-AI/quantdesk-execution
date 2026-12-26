"""LO-22: the broker takes an order and answers 2xx with JSON that reads and is no order. Such an answer says as little as
a lost one: the order is looked up by our own id. Before, the send fell over: the outbox had the order, the trade had not."""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from doubles.night import PatientRig
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_database_lost import Store
from unit.test_t1_t2_exit_and_restart import ENGINE, polls

SHAPES: dict[str, Any] = {
    "null": None,
    "list": [],
    "string": "ok",
    "number": 7,
    "legs a number": {"legs": 7},
    "right": {},
}
SHAPE = pytest.mark.parametrize("shape", list(SHAPES))
LATE = pytest.mark.parametrize("late", [True, False], ids=["late", "true"])
LAX = pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])


class Answers(RealReads):
    """Every order goes through the real adapter. The answer to the next one of `kind` has the wrong shape."""

    def __init__(self, r: Rig) -> None:
        plain, self.rows = r.b.place, r.b.positions  # the double's own: the adapter counts the calls
        super().__init__(r)
        self.kind, self.shape, self.spoilt = "", "", 0

        def place(req: OrderRequest) -> Any:
            self._taken = plain(req)
            return self.real.place(req)

        r.b.place = place  # type: ignore[method-assign]

    def _answer(self, q: httpx.Request) -> httpx.Response:
        if q.method != "POST":
            return super()._answer(q)
        rec = self.r.b.orders[self._taken.id]
        body: Any = self.r.b.wire(rec)
        if f"{rec.side} {rec.type}" == self.kind:
            bad = SHAPES[self.shape]
            body, self.kind = body | bad if isinstance(bad, dict) else bad, ""
            self.spoilt += 1
        return httpx.Response(200, content=json.dumps(body, default=str))


def _start(tmp: Path, *, lax: bool) -> tuple[Rig, Answers]:
    r = PatientRig(tmp)
    r.lease_store = Store(r.clock)
    r.build()
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
    r.b.holds_lots_back = not lax
    r.quotes.set(OCC, "1.95", "2.05")
    net = Answers(r)
    r.gw.on_stream_state(True)
    return r, net


def _enter(r: Rig, qty: int = 1) -> Trade:
    doc = r.intent(engine=ENGINE, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    r.submit(doc)
    return r.trade(doc)


def _ask(r: Rig, kind: str, qty: int = 1, limit: float = 1.9) -> Any:
    opt: dict[str, Any] = {"engine": ENGINE, "option": True, "qty": qty, "stop": None}
    if kind == "flatten":
        return r.submit(r.intent("flatten", limit=None, reason="EOD", otype="market", **opt))
    return r.submit(r.intent("exit", limit=limit, reason="TARGET", **opt))


def _sells(r: Rig) -> list[int]:
    return [x.qty for x in r.b.orders.values() if x.side == "sell" and x.type != "stop"]


def _fill(r: Rig, net: Answers, late: bool) -> None:
    """The sell fills, the stream tells it, and the positions show the lot, free, for 30 s more."""
    (x,) = [o for o in r.b.working(OCC) if o.side == "sell" and o.type != "stop"]
    old, till = [dataclasses.replace(p, qty_available=p.qty) for p in net.rows()], r.clock().timestamp() + 30
    r.b.fill(x.id, "1.90")
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(x), x.avg, x.qty, 0, "x", ""))
    if late:
        every, one = r.b.positions, r.b.position
        r.b.positions = lambda *a, **k: old if r.clock().timestamp() < till else every(*a, **k)  # type: ignore[method-assign]
        r.b.position = lambda symbol: old[0] if r.clock().timestamp() < till else one(symbol)  # type: ignore[method-assign]


@LAX
@LATE
@SHAPE
@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_lo22_a_sell_whose_answer_is_no_order_is_the_only_one(
    tmp_path: Path, kind: str, shape: str, late: bool, lax: bool
) -> None:
    r, net = _start(tmp_path, lax=lax)
    t = _enter(r)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    net.kind, net.shape = "sell limit", shape
    res = _ask(r, kind)
    assert net.spoilt == 1 and res.status == "accepted" and len(t.exit_cids) == 1
    _fill(r, net, late)
    again = _ask(r, "exit", limit=1.8)
    assert again.status == "accepted" and again.detail["flat"] is True
    polls(r, 40, every=2.0)
    assert _sells(r) == [1] and r.b.held_qty(OCC) == t.held == 0 and t.state == "closed" and r.b.working(OCC) == []


@LAX
@LATE
@SHAPE
def test_lo22_a_sell_whose_answer_is_no_order_and_that_never_fills_is_followed(
    tmp_path: Path, shape: str, late: bool, lax: bool
) -> None:
    """It is cancelled when its time is over, the stop goes back, and the next close sells the lot."""
    r, net = _start(tmp_path, lax=lax)
    t = _enter(r)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    net.kind, net.shape = "sell limit", shape
    _ask(r, "exit")
    polls(r, 40, every=2.0)
    assert t.state == "open" and [(x.type, x.qty) for x in r.b.working(OCC)] == [("stop", 1)]
    _ask(r, "exit", limit=1.8)
    _fill(r, net, late)
    polls(r, 40, every=2.0)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []


@LAX
@SHAPE
@pytest.mark.parametrize("part", [False, True], ids=["whole", "part"])
def test_lo22_a_stop_whose_answer_is_no_order_is_the_trades_stop(
    tmp_path: Path, part: bool, shape: str, lax: bool
) -> None:
    """The stop after the entry, or the one for the rest that goes out before a part is sold."""
    r, net = _start(tmp_path, lax=lax)
    t = _enter(r, 2 if part else 1)
    r.b.fill(t.entry_cid, "2.00")
    if part:
        polls(r, 4, every=2.0)
    net.kind, net.shape = "sell stop", shape
    before = len(r.b.orders)
    if part:
        _ask(r, "exit")
        _fill(r, net, late=False)
    polls(r, 4, every=2.0)
    assert net.spoilt == 1 and len(r.b.orders) == before + (2 if part else 1)
    (stop,) = r.b.working(OCC)
    assert (stop.type, stop.qty) == ("stop", 1) and t.stop_broker_id == stop.id and t.held == 1
    _ask(r, "exit", limit=1.8)
    _fill(r, net, late=True)
    polls(r, 40, every=2.0)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == [] and sum(_sells(r)) == t.qty


@SHAPE
def test_lo22_an_entry_whose_answer_is_no_order_is_worked_like_any_other(tmp_path: Path, shape: str) -> None:
    r, net = _start(tmp_path, lax=True)
    net.kind, net.shape = "buy limit", shape
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    res = r.submit(doc)
    t = r.trade(doc)
    assert net.spoilt == 1 and res.status == "accepted" and t.state == "entering"
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    assert t.held == 1 and t.avg_entry == Decimal("2.00") and [x.type for x in r.b.working(OCC)] == ["stop"]


# ---- the reads -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("read", ["open", "list", "id", "cid"])
def test_lo22_no_poll_dies_of_a_row_whose_legs_are_a_number(tmp_path: Path, read: str) -> None:
    """The open orders, the order list, one order by its id and by ours. A list with such a row is not read at all: the
    view is old and paged, the stop rests, and nothing is sent. Once the row is right the lot can be sold."""
    r, net = _start(tmp_path, lax=False)
    t = _enter(r)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    orders = len(r.b.orders)

    def change(kind: str, _key: str, body: Any) -> Any:
        if kind != read:
            return body
        return [{**x, "legs": 7} for x in body] if isinstance(body, list) else {**body, "legs": 7}

    net.change = change
    polls(r, 60, every=2.0)
    assert ("BROKER_VIEW_STALE" in r.pages) == (read == "open")
    assert len(r.b.orders) == orders and [x.type for x in r.b.working(OCC)] == ["stop"] and t.held == 1
    net.change = lambda _kind, _key, body: body
    polls(r, 20, every=2.0)
    _ask(r, "exit")
    _fill(r, net, late=False)
    polls(r, 10, every=2.0)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == [] and _sells(r) == [1]
