"""LO-22: a message of the trade stream whose order does not say its status, its lots or what of them it filled. It is
dropped as if it never came, and the next poll reads the truth. Taken as it was, a fill without `filled_qty` ended the
entry as filled with nothing, and its lot had no stop from then on. Every message of a night may be like that while the
stream counts as up: that night is then the night of a stream that says nothing."""

from __future__ import annotations

import dataclasses
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.night import slow_broker
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.stream import TradeUpdate, TradeUpdatesStream, parse_update
from quantdesk_execution.oms.trades import Trade
from unit.test_answer_wrong_shape import _ask, _sells, _start
from unit.test_order_half_told import HALF, LIMIT_BUY, STOP, _without
from unit.test_t1_t2_exit_and_restart import ENGINE, polls

K = SecretStr("k")
AUTH = {"stream": "authorization", "data": {"status": "authorized"}}
LISTEN = {"stream": "listening", "data": {"streams": ["trade_updates"]}}
DROPPED = [h for h in HALF if not h.startswith("id ")]  # an id is not asked for here
NAME = {"status": "status", "filled": "filled_qty", "qty": "qty"}
EVENT = {"partially_filled": "partial_fill", "filled": "fill"}  # the other events are called like the status


class Conn:
    """One connection that gives these messages and then nothing more."""

    def __init__(self, stop: threading.Event, data: list[dict[str, Any]]) -> None:
        self.stop, self.frames = stop, [AUTH, LISTEN, *({"stream": "trade_updates", "data": d} for d in data)]

    def send(self, message: str) -> None: ...

    def close(self) -> None: ...

    def recv(self, timeout: float | None = None) -> str:
        if not self.frames:
            self.stop.set()
            raise TimeoutError
        return json.dumps(self.frames.pop(0))


class Stream:
    """The real client; `tell` gives it messages as the broker sends them."""

    def __init__(self, to: Callable[[TradeUpdate], None]) -> None:
        self.logged: list[tuple[str, dict[str, Any]]] = []
        self.data: list[dict[str, Any]] = []
        self.stop = threading.Event()
        self.client = TradeUpdatesStream(
            K,
            K,
            Environment.PAPER,
            to,
            connect=lambda _url: Conn(self.stop, self.data),
            log=lambda event, **fields: self.logged.append((event, fields)),
        )

    def tell(self, *data: dict[str, Any]) -> None:
        self.data = list(data)
        self.stop.clear()
        self.client.session(self.stop)


class Night:
    """The stream is up. Each change of an order is told at once, and one that comes while the gateway works right after
    that, as `how` makes it: "whole", without a field, or not at all ("silent"). Kept: the longest stretch with neither a
    stop nor a sell on lots held."""

    def __init__(self, r: Rig, how: str) -> None:
        self.r, self.how, self.stream = r, how, Stream(r.gw.on_trade_update)
        self.seen: dict[str, tuple[str, int]] = {}
        self.waiting: list[dict[str, Any]] = []
        self.sent: dict[str, float] = {}
        self.last, self.bare, self.longest, self.n = r.clock(), 0.0, 0.0, 0
        self.busy = False
        slow_broker(r, read=0.1, cancel=3.0)
        r.clock.on_sleep.insert(0, self._step)
        poll = r.gw.poll

        def polled() -> None:
            self.busy = True
            poll()
            self.busy = False
            self._tell()

        r.gw.poll = polled  # type: ignore[method-assign]

    def _step(self) -> None:
        b, now = self.r.b, self.r.clock()
        step, self.last = (now - self.last).total_seconds(), now
        sells = [x for x in b.working(OCC) if x.side == "sell"]
        self.bare = 0.0 if sells or not b.held_qty(OCC) else self.bare + step
        self.longest = max(self.longest, self.bare)
        for x in sells:  # a sell finds its buyer after one second
            if x.type != "stop" and now.timestamp() - self.sent.setdefault(x.id, now.timestamp()) >= 1.0:
                b.fill(x.id, "1.90")
        if self.busy:
            self._changes()
        else:
            self._tell()

    def _changes(self) -> None:
        for x in list(self.r.b.orders.values()):
            if self.seen.get(x.id) != (x.status, x.filled):
                self.seen[x.id], self.n = (x.status, x.filled), self.n + 1
                body = self.r.b.wire(x) | {"legs": None}
                self.waiting.append(
                    {
                        "event": EVENT.get(x.status, x.status),
                        "execution_id": f"x{self.n}",
                        "price": str(x.avg) if x.filled else None,
                        "qty": str(x.filled) if x.filled else None,
                        "order": HALF[self.how](body) if self.how in HALF else body,
                    }
                )

    def _tell(self) -> None:
        self._changes()
        told, self.waiting = self.waiting, []
        if told and self.how != "silent":
            self.stream.tell(*told)


def _entered(r: Rig, qty: int, lots: int) -> Trade:
    """`lots` of `qty` are bought; the rest of the entry is then cancelled by the gateway."""
    doc = r.intent(engine=ENGINE, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=600, ttl=60)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    polls(r, 4, every=2.0)
    r.b.fill(t.entry_cid, "2.00", qty=lots)
    polls(r, 20, every=2.0)
    assert t.state == "open" and t.held == lots == r.b.held_qty(OCC) and r.gw.armed()
    assert sum(x.qty for x in r.b.resting_stops(OCC)) == lots
    return t


def _ended(r: Rig, t: Trade, what: str, qty: int) -> None:
    if what == "exit":
        _ask(r, "exit", qty=qty)
    elif what == "kill":
        r.kill(3)
    elif what == "stop":
        for x in list(r.b.resting_stops(OCC)):
            r.b.fill(x.id, "1.45")
    else:
        close = r.gw._close_at()
        assert close is not None
        r.clock.on_sleep, steps = [], r.clock.on_sleep  # nothing happens until then
        r.clock.sleep((close - r.gw.lim.flat_before_close - r.clock()).total_seconds() - 8)
        r.clock.on_sleep = steps
    polls(r, 60, every=2.0)
    assert t.state == "closed" and t.held == r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []


@dataclasses.dataclass
class Result:
    longest: float
    sells: list[int]
    pages: set[str]
    armed: bool
    dropped: int


def _night(tmp: Path, how: str, last: str, qty: int, lots: int) -> Result:
    """An entry whose exit is asked, one whose stop fills, and one that this service closes itself (`last`)."""
    r, _net = _start(tmp / how.replace(" ", "-"), lax=False)
    night = Night(r, how)
    r.pages.clear()
    for what in ("exit", "stop"):
        _ended(r, _entered(r, qty, lots), what, lots)
        assert r.gw.armed()
    t = _entered(r, qty, lots)
    before = r.gw.armed()
    _ended(r, t, last, lots)
    assert r.gw.stream_healthy
    return Result(night.longest, _sells(r), set(r.pages), before, night.stream.client.dropped)


@pytest.mark.parametrize("qty, lots", [(1, 1), (2, 2), (3, 1)], ids=["1 lot", "2 lots", "1 of 3 lots"])
@pytest.mark.parametrize("last", ["kill", "end"])
@pytest.mark.parametrize("how", ["status null", "filled missing", "qty missing"])
def test_lo22_a_night_in_which_no_message_is_whole_is_the_night_of_a_silent_stream(
    tmp_path: Path, how: str, last: str, qty: int, lots: int
) -> None:
    half, silent = _night(tmp_path, how, last, qty, lots), _night(tmp_path, "silent", last, qty, lots)
    assert half.dropped > 10 and silent.dropped == 0
    assert half.longest <= silent.longest and half.sells == silent.sells and half.pages == silent.pages
    assert half.armed and sum(half.sells) == 2 * lots  # the exit's lots and this service's own, each once


# ---- one message -----------------------------------------------------------------------------------------------------
def _told(event: str = "fill", execution_id: str = "x1", **order: Any) -> dict[str, Any]:
    body = LIMIT_BUY | {"status": "filled", "filled_qty": "1", "filled_avg_price": "2"} | order
    return {"event": event, "execution_id": execution_id, "price": "2", "qty": "1", "order": body}


@pytest.mark.parametrize("half", DROPPED)
def test_lo22_a_message_that_does_not_say_how_its_order_stands_is_dropped_and_leaves_the_names_of_the_fields(
    half: str,
) -> None:
    got: list[TradeUpdate] = []
    s = Stream(got.append)
    bad = _told()
    bad["order"] = HALF[half](bad["order"])
    s.tell(bad)
    assert parse_update(bad) is None and got == [] and s.client.dropped == 1 and s.client.reconnects == 0
    assert s.logged == [("stream_update_dropped", {"unsaid": [NAME[half.partition(" ")[0]]]})]


def test_lo22_a_whole_message_with_the_execution_id_of_a_dropped_one_is_taken_once() -> None:
    got: list[TradeUpdate] = []
    s = Stream(got.append)
    bad = _told()
    bad["order"] = _without("filled_qty")(bad["order"])
    s.tell(bad, _told(), _told())
    assert [(u.execution_id, u.order.filled_qty) for u in got] == [("x1", 1)] and s.client.dropped == 1


@pytest.mark.parametrize(
    "event, order",
    [
        ("new", {"status": "new", "filled_qty": "0", "filled_avg_price": None}),
        ("partial_fill", {"status": "partially_filled", "qty": "3"}),
        ("fill", {}),
        ("fill", {"filled_avg_price": None}),
        ("canceled", {"status": "canceled", "filled_qty": "0", "filled_avg_price": None}),
        ("canceled", {"status": "canceled", "qty": "3"}),
        ("expired", {"status": "expired", "filled_qty": "0", "filled_avg_price": None}),
        ("replaced", STOP | {"status": "replaced", "filled_qty": "0", "replaced_by": "y"}),
        ("rejected", {"status": "rejected", "filled_qty": "0", "filled_avg_price": None}),
        ("fill", {"qty": 1, "filled_qty": 1}),
        ("new", {"status": "new", "qty": 1, "filled_qty": 0}),
        ("a_new_word", {"status": "a_new_word"}),
    ],
)
def test_lo22_a_whole_message_of_every_event_is_taken(event: str, order: dict[str, Any]) -> None:
    got: list[TradeUpdate] = []
    s = Stream(got.append)
    s.tell(_told(event, **order))
    (u,) = got
    body = LIMIT_BUY | {"status": "filled", "filled_qty": "1"} | order
    assert (u.event, u.order.id, u.order.status) == (event, "x", body["status"])
    assert (u.order.qty, u.order.filled_qty) == (int(body["qty"]), int(body["filled_qty"]))
    assert s.client.dropped == 0 and s.logged == []


@pytest.mark.parametrize("lost", ["symbol", "side", "client_order_id", "id"])
def test_lo22_a_message_without_another_field_is_taken_as_it_was(lost: str) -> None:
    got: list[TradeUpdate] = []
    s = Stream(got.append)
    odd = _told()
    odd["order"] = _without(lost)(odd["order"])
    s.tell(odd)
    assert len(got) == 1 and s.client.dropped == 0
