"""Joined: the first stop of a bought lot rests at the broker, and no read shows it: not the open orders, not the order
history, not the lookup by our id (no answer, or "not found"). One lot is held and nothing foreign. A second stop is right
only when the position says that the lot is free; at a broker that takes it all the same, both fill and the lot is sold
twice. `qty_available` is what the broker holds back for the hidden stop, or (`wrong`) it says the lot is free."""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import BrokerOrder, OrderRequest
from unit.test_two_stops import Watched

NOT_FOUND_ONLY = "named limit (LO-21 is out): a stop judged absent by 404s is replaced without asking the position"
THREE_POLLS = "named limit: a stop settled as never arrived is not the trade's stop, and polls without one disarm"
ANSWERS = ("no answer", "not found")


class Hidden:
    def __init__(self, tmp: Path, *, lookup: str, free: str, lax: bool) -> None:
        self.r = r = Rig(tmp)
        r.arm()
        self.w = Watched(r, lax)
        self.first: list[str] = []
        self.refused: list[OrderRequest] = []
        plain, listed, past, by_cid = r.b.place, r.b.open_orders, r.b.orders_since, r.b.get_by_client_id

        def place(req: OrderRequest) -> BrokerOrder:
            try:
                o: BrokerOrder = plain(req)
            except BrokerRejected:
                self.refused.append(req)
                raise
            if req.side == "sell" and not self.first:
                self.first.append(req.client_order_id)
                raise TransportError("ReadTimeout")  # it is there, and its answer never came
            return o

        def get_by_client_id(cid: str, **kw: Any) -> BrokerOrder | None:
            if cid not in self.first:
                return by_cid(cid, **kw)
            if lookup == "no answer":
                raise TransportError("ReadTimeout")
            return None

        def shown(rows: list[BrokerOrder]) -> list[BrokerOrder]:
            return [o for o in rows if o.client_order_id not in self.first]

        r.b.place = place  # type: ignore[method-assign]
        r.b.get_by_client_id = get_by_client_id  # type: ignore[method-assign, assignment]
        r.b.open_orders = lambda: shown(listed())  # type: ignore[method-assign]
        r.b.orders_since = lambda *a, **kw: shown(past(*a, **kw))  # type: ignore[method-assign]
        if free == "wrong":
            held = r.b.positions
            r.b.positions = lambda: [dataclasses.replace(p, qty_available=p.qty) for p in held()]  # type: ignore[method-assign]
        r.quotes.set(OCC, "1.95", "2.05")
        doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
        assert r.submit(doc).status == "accepted"
        self.t: Trade = r.trade(doc)
        r.b.fill(self.t.entry_cid, "2.00")

    def run(self, seconds: float) -> None:
        until = self.r.clock() + dt.timedelta(seconds=seconds)
        while self.r.clock() < until:
            self.r.beat()
            self.r.quotes.set(OCC, "1.95", "2.05")
            self.r.gw.poll()
            self.r.clock.sleep(2)

    def price_trades_through(self) -> None:
        for x in list(self.r.b.resting_stops(OCC)):
            self.r.b.fill(x.cid, "1.40")
        self.run(20)

    @property
    def stops(self) -> int:
        return len(self.r.b.resting_stops(OCC))


@pytest.mark.parametrize("lax", [False, True], ids=["strict", "lax"])
@pytest.mark.parametrize(
    "lookup",
    ["no answer", pytest.param("not found", marks=pytest.mark.xfail(strict=True, reason=NOT_FOUND_ONLY))],
)
def test_joined_a_live_stop_that_no_read_shows_gets_no_second_one_while_the_position_says_its_lot_is_held_back(
    tmp_path: Path, lookup: str, lax: bool
) -> None:
    s = Hidden(tmp_path, lookup=lookup, free="right", lax=lax)
    s.run(150)
    assert s.stops == 1 and s.w.tries == [] and s.refused == []  # neither a stop nor a sell was even tried
    s.price_trades_through()
    assert s.r.b.held_qty(OCC) == 0 and s.w.over == 0


@pytest.mark.parametrize("lookup", ANSWERS)
@pytest.mark.parametrize("free", ["right", "wrong"])
def test_joined_a_strict_broker_never_sells_the_lot_of_a_hidden_stop_twice(
    tmp_path: Path, free: str, lookup: str
) -> None:
    s = Hidden(tmp_path, lookup=lookup, free=free, lax=False)
    s.run(150)
    assert s.stops == 1 and s.t.held == 1 and s.t.state == "open"
    s.price_trades_through()
    assert s.r.b.held_qty(OCC) == 0 and s.w.over == 0


def _refused(tmp_path: Path, lookup: str) -> Hidden:
    s = Hidden(tmp_path, lookup=lookup, free="wrong", lax=False)
    s.run(50)  # before the 60 s after which a trade with no known stop disarms by itself
    assert s.refused and all(x.type == "stop" for x in s.refused)
    return s


@pytest.mark.parametrize("lookup", ANSWERS)
def test_joined_a_second_stop_refused_for_lots_held_back_does_not_close(tmp_path: Path, lookup: str) -> None:
    s = _refused(tmp_path, lookup)
    assert not [p for p in s.r.pages if p.startswith("PROTECT_FAILED_CLOSING")]
    assert s.t.rerests == 0 and not s.t.protect_given_up and s.t.exit_cids == [] and s.stops == 1


@pytest.mark.xfail(strict=True, reason=THREE_POLLS)
@pytest.mark.parametrize("lookup", ANSWERS)
def test_joined_a_second_stop_refused_for_lots_held_back_does_not_disarm(tmp_path: Path, lookup: str) -> None:
    assert _refused(tmp_path, lookup).r.gw.armed()


@pytest.mark.xfail(
    strict=True,
    reason="named limit: a broker that hides a live stop and says its lot is free cannot be told from one without it",
)
def test_joined_limit_a_lax_broker_that_hides_a_stop_and_calls_its_lot_free_sells_it_twice(tmp_path: Path) -> None:
    s = Hidden(tmp_path, lookup="no answer", free="wrong", lax=True)
    s.run(150)
    s.price_trades_through()
    assert s.r.b.held_qty(OCC) == 0 and s.w.over == 0
