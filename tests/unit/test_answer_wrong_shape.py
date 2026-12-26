"""LO-22: the broker takes an order and answers 2xx with JSON that reads and is no order. Such an answer says as little as
a lost one: the order is looked up by our own id. Before, the send fell over: the outbox had the order, the trade had not."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.night import PatientRig, slow_broker
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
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
        self.kind, self.spoilt = "", 0
        self.shape: str | Callable[[dict[str, Any]], Any] = (
            ""  # one of SHAPES, or what makes the answer of the right one
        )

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
            bad = SHAPES[self.shape] if isinstance(self.shape, str) else self.shape(body)
            merged = isinstance(self.shape, str) and isinstance(bad, dict)
            body, self.kind = body | bad if merged else bad, ""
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


# ---- the answer and the lookup of the same order ---------------------------------------------------------------------
BAD_S = pytest.mark.parametrize("bad_s", [10.0, 3600.0], ids=["10 s", "to the end"])


def _bad_reads(r: Rig, net: Answers, kind: str, bad_s: float) -> None:
    """For `bad_s` seconds the legs of an order read this way are a number: "cid" by our own id, "id" by the broker's."""
    till = r.clock().timestamp() + bad_s

    def change(read: str, _key: str, body: Any) -> Any:
        return {**body, "legs": 7} if read == kind and r.clock().timestamp() < till else body

    net.change = change


@LAX
@LATE
@BAD_S
@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_lo22_a_sell_whose_lookup_is_no_order_either_is_the_only_one(
    tmp_path: Path, kind: str, bad_s: float, late: bool, lax: bool
) -> None:
    r, net = _start(tmp_path, lax=lax)
    t = _enter(r)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    net.kind, net.shape = "sell limit", "legs a number"
    _bad_reads(r, net, "cid", bad_s)
    res = _ask(r, kind)
    assert net.spoilt == 1 and res.status == "accepted" and len(t.exit_cids) == 1
    _fill(r, net, late)
    again = _ask(r, "exit", limit=1.8)
    assert again.status == "accepted" and again.detail["flat"] is True
    polls(r, 40, every=2.0)
    assert _sells(r) == [1] and r.b.held_qty(OCC) == t.held == 0 and t.state == "closed" and r.b.working(OCC) == []


@LAX
@BAD_S
@pytest.mark.parametrize("which", ["entry", "stop"])
def test_lo22_an_entry_or_a_stop_whose_lookup_is_no_order_either_leaves_the_lot_under_its_stop(
    tmp_path: Path, which: str, bad_s: float, lax: bool
) -> None:
    r, net = _start(tmp_path, lax=lax)
    net.kind, net.shape = "buy limit" if which == "entry" else "sell stop", "legs a number"
    _bad_reads(r, net, "cid", bad_s)
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    res = r.submit(doc)
    t = r.trade(doc)
    assert res.status == ("unknown" if which == "entry" else "accepted") and t.state == "entering"
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 40, every=2.0)
    assert net.spoilt == 1 and t.state == "open" and t.held == 1
    (stop,) = r.b.working(OCC)
    assert (stop.type, stop.qty) == ("stop", 1) and t.stop_broker_id == stop.id
    _ask(r, "exit")
    _fill(r, net, late=False)
    polls(r, 10, every=2.0)
    assert t.state == "closed" and _sells(r) == [1] and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []


@BAD_S
def test_lo22_no_poll_dies_of_the_lookup_of_an_order_that_is_not_settled(tmp_path: Path, bad_s: float) -> None:
    """Every poll looks up, by our own id, each order whose outcome it does not know. A settled one it does not."""
    r, net = _start(tmp_path, lax=True)
    r.b.fail_next_place = "lost_response"
    net.dead = lambda kind, _key: kind == "cid"
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    assert r.submit(doc).status == "unknown"
    t = r.trade(doc)
    net.dead = lambda _kind, _key: False
    _bad_reads(r, net, "cid", bad_s)
    r.b.fill(t.entry_cid, "2.00")
    net.calls.clear()
    polls(r, 40, every=2.0)
    assert "cid" in {kind for _, kind, _ in net.calls}
    assert t.state == "open" and t.held == 1 and [x.type for x in r.b.working(OCC)] == ["stop"]


# ---- the read by the broker's id -------------------------------------------------------------------------------------
def _held(tmp: Path, *, lax: bool, end: bool = False, qty: int = 1) -> tuple[Rig, Answers, Trade]:
    """One lot (or `qty`) under its stop; with `end`, some seconds before this service closes everything for the day."""
    r, net = _start(tmp, lax=lax)
    t = _enter(r, qty)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 6, every=2.0)
    if end:
        close = r.gw._close_at()
        assert close is not None
        r.clock.sleep((close - r.gw.lim.flat_before_close - r.clock()).total_seconds() - 8)
        polls(r, 6, every=2.0)
    assert t.state == "open" and [x.type for x in r.b.working(OCC)] == ["stop"]
    r.pages.clear()
    return r, net, t


class Gap:
    """The seconds of the clock with neither a stop nor a sell at the broker while the lot is held: in all, and the
    longest stretch. The sell fills one second after it was sent (`buyer`), and the positions show it `late` seconds
    longer. From the ask of the stop's cancel, which lands `lands` seconds later, the read by the broker's id is no order
    for `bad_s` seconds."""

    def __init__(self, r: Rig, net: Answers, *, lands: float, bad_s: float, late: float = 0.0, buyer: bool) -> None:
        self.r, self.buyer, self.last = r, buyer, r.clock()
        self.total = self.longest = self._now = 0.0
        self.over = 0
        self._sent: dict[str, float] = {}
        self._sold_at = 0.0
        old = [dataclasses.replace(p, qty_available=p.qty) for p in net.rows()]
        r.clock.on_sleep.insert(0, self._step)  # first of the clock's calls: it sees what stood there during the step
        self.asked = slow_broker(r, read=0.1, cancel=lands)
        every, one = r.b.positions, r.b.position

        def stale() -> bool:
            return bool(self._sold_at) and r.clock().timestamp() < self._sold_at + late

        r.b.positions = lambda *a, **k: old if stale() else every(*a, **k)  # type: ignore[method-assign]
        r.b.position = lambda symbol: old[0] if stale() else one(symbol)  # type: ignore[method-assign]

        def change(read: str, _key: str, body: Any) -> Any:
            wrong = read == "id" and self.asked and (r.clock() - self.asked[0][0]).total_seconds() < bad_s
            return {**body, "legs": 7} if wrong and isinstance(body, dict) else body

        net.change = change

    def _step(self) -> None:
        now = self.r.clock()
        step, self.last = (now - self.last).total_seconds(), now
        resting = [x for x in self.r.b.working(OCC) if x.side == "sell"]
        self.over = max(self.over, sum(x.qty - x.filled for x in resting) - self.r.b.held_qty(OCC))
        self._now = 0.0 if resting or not self.r.b.held_qty(OCC) else self._now + step
        self.total += step if self._now else 0.0
        self.longest = max(self.longest, self._now)
        for x in [x for x in resting if x.type != "stop" and self.buyer]:
            if now.timestamp() - self._sent.setdefault(x.id, now.timestamp()) >= 1.0:
                self.r.b.fill(x.id, "1.90")
                self._sold_at = now.timestamp()


def _close(r: Rig, t: Trade, who: str, seconds: float) -> float:
    """Closed by `who` (an engine posts its exit again while the trade is open): the seconds it took, at most these."""
    began = r.clock()
    if who == "kill":
        r.kill(3)
    while t.state != "closed" and (r.clock() - began).total_seconds() < seconds:
        if who == "exit" and t.state == "open":
            _ask(r, "exit")
        polls(r, 10, every=2.0, until=lambda: t.state == "closed")
    return (r.clock() - began).total_seconds()


WHO = pytest.mark.parametrize("who", ["exit", "kill", "end"])
LANDS = pytest.mark.parametrize("lands", [3.0, 8.0])


@LANDS
@pytest.mark.parametrize("bad_s", [60.0, 3600.0], ids=["60 s", "to the end"])
@pytest.mark.parametrize("lax, late", [(True, 3.0), (False, 0.0)], ids=["lax late", "strict true"])
@WHO
def test_lo22_a_close_goes_on_when_the_read_of_its_stop_turns_into_no_order_after_the_cancel(
    tmp_path: Path, who: str, lax: bool, late: float, bad_s: float, lands: float
) -> None:
    """The stop's cancel is on its way when the read goes wrong. Measured: at most 7.9 s with neither stop nor sell."""
    r, net, t = _held(tmp_path, lax=lax, end=who == "end")
    gap = Gap(r, net, lands=lands, bad_s=bad_s, late=late, buyer=True)
    took = _close(r, t, who, 200)
    polls(r, 20, every=2.0)
    assert gap.asked and t.state == "closed" and r.b.held_qty(OCC) == t.held == 0 and _sells(r) == [1]
    assert gap.longest <= 10.0 and took <= 40 and r.b.working(OCC) == []


@pytest.mark.parametrize("lands", [1.0, 3.0, 8.0])
@pytest.mark.parametrize("bad_s", [5.0, 10.0, 60.0, 3600.0], ids=["5 s", "10 s", "60 s", "to the end"])
@WHO
def test_lo22_a_sell_that_finds_no_buyer_meanwhile_never_leaves_the_lot_bare_for_long(
    tmp_path: Path, who: str, bad_s: float, lands: float
) -> None:
    """The limit of it. With no buyer every round of cancel, sell and stop has its short gap, and an engine's exit can go
    round more often under a short fault than without one: at most 26.8 s more in 200 s, and one gap is up to 16 s, as with
    a lookup that gets no answer (docs/state-machine.md). Only an exit whose cancel lands after 1 s, with a fault of 10 s or
    less, needs the bound of 17 s (measured 15.8 s); every other cell holds 15 s. Under a fault that stays, the stop is left
    resting. Never more is on offer than is held. The cells with a fault of 10 s or less guard the bound only: they hold
    without the cure too."""
    r, net, t = _held(tmp_path, lax=True, end=who == "end")
    gap = Gap(r, net, lands=lands, bad_s=bad_s, buyer=False)
    _close(r, t, who, 200)
    assert gap.asked and t.held == r.b.held_qty(OCC) == 1 and gap.over == 0 and _sells(r)
    bound = 17.0 if (who, lands) == ("exit", 1.0) and bad_s <= 10 else 15.0
    assert gap.longest <= bound and gap.total <= 50.0


CLOSERS = ["exit", "flatten", "exit again and again", "kill", "end"]


@pytest.mark.parametrize("bad_s", [60.0, 300.0])
@pytest.mark.parametrize("who", CLOSERS)
def test_lo22_while_the_read_of_the_resting_stop_is_no_order_the_stop_rests_and_the_lot_is_sold_once_after(
    tmp_path: Path, who: str, bad_s: float
) -> None:
    """The read is wrong before the close is asked, so no cancel goes out. This service's own closes go on by themselves
    once it is right. An engine's exit or flatten is `accepted` with `flat: false`, and it is NOT kept: it sells only when
    the engine posts one again. It is paged once a second one met the same."""
    r, net, t = _held(tmp_path, lax=False, end=who == "end")
    _bad_reads(r, net, "id", bad_s)
    r.fill_sells_when_sleeping(OCC)
    began = r.clock()

    def age() -> float:
        return (r.clock() - began).total_seconds()

    if who == "kill":
        r.kill(3)
    engine = who not in ("kill", "end")
    kind = "flatten" if who == "flatten" else "exit"
    posts = 0
    while age() < bad_s - 4:
        if engine and (posts == 0 or (who == "exit again and again" and age() >= 20 * posts)):
            res = _ask(r, kind)
            posts += 1
            assert (res.status, res.codes, res.detail["flat"], res.detail["state"]) == ("accepted", [], False, "open")
        polls(r, 2, every=2.0)
        assert t.state == "open" and t.held == 1 and [x.type for x in r.b.working(OCC)] == ["stop"]
    assert ("EXIT_STOP_UNCONFIRMED" in r.pages) == (posts != 1) and _sells(r) == []
    polls(r, bad_s - age(), every=2.0)
    if engine:
        polls(r, 100, every=2.0)
        assert t.state == "open" and _sells(r) == [] and [x.type for x in r.b.working(OCC)] == ["stop"]
        right = r.clock()
        _ask(r, kind)
    else:
        right = began + dt.timedelta(seconds=bad_s)
    polls(r, 60, every=2.0, until=lambda: t.state == "closed")
    took = (r.clock() - right).total_seconds()
    polls(r, 40, every=2.0)
    assert took <= (5 if engine else 25) and _sells(r) == [1]
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []


ANSWERS: dict[str, tuple[httpx.Response, Any]] = {
    "no order": (httpx.Response(200, json={"id": "x", "client_order_id": "x", "legs": 7}), "BAD_ORDER"),
    "another order": (httpx.Response(200, json={"id": "y", "client_order_id": "y"}), "ANOTHER_ORDER"),
    "not JSON": (httpx.Response(200, text="<html>"), "BAD_JSON"),
    "no answer": (httpx.Response(504), "HTTP 504"),
    "refused": (httpx.Response(403, text="no"), BrokerRejected),
    "not found": (httpx.Response(404), None),
}


@pytest.mark.parametrize("answer", list(ANSWERS))
@pytest.mark.parametrize("read", ["get", "get_by_client_id"])
def test_lo22_each_answer_to_a_lookup_keeps_its_own_meaning(read: str, answer: str) -> None:
    body, means = ANSWERS[answer]
    real = verified_adapter(
        SecretStr("k"), SecretStr("s"), Environment.PAPER, transport=httpx.MockTransport(lambda _q: body)
    )
    if means is None:
        assert getattr(real, read)("x") is None
        return
    with pytest.raises(TransportError if isinstance(means, str) else means) as e:
        getattr(real, read)("x")
    assert not isinstance(means, str) or str(e.value) == means
