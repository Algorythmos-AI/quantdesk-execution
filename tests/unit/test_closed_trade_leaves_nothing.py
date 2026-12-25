"""A trade that closes leaves no order of its own that could sell (LO-7): a sell settled as lost can still arrive and
fill. It closes the trade beside the stop that rests for it by then, or beside a later sell; left there, that order
would sell lots nobody holds. Through the real adapter's reads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_t1_t2_exit_and_restart import exit_intent, is_sell, next_process, opened, polls

LEFT = "ORDER_LEFT_BY_CLOSED_TRADE"
OTHER = "DEF261204C00020000"


def _lost(tmp_path: Path) -> tuple[Rig, Trade, RealReads, OrderRequest]:
    """The sell's send got no answer and it was settled as never arrived; the stop rests again."""
    r, t = opened(tmp_path)
    plain, lost = r.b.place, list[OrderRequest]()

    def place(req: OrderRequest) -> Any:
        if is_sell(req) and not lost:
            lost.append(req)
            raise TransportError("timeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    net = RealReads(r)
    r.submit(exit_intent(r))
    polls(r, 200, every=2.0, until=lambda: len(r.b.resting_stops(OCC)) == 1)
    assert len(r.b.resting_stops(OCC)) == 1
    r.pages.clear()
    return r, t, net, lost[0]


def _arrives_and_fills(r: Rig, req: OrderRequest) -> None:
    x = Rec(
        r.b._id(),
        req.client_order_id,
        req.symbol,
        req.side,
        req.qty,
        req.type,
        req.tif,
        req.limit_price,
        req.stop_price,
        req.asset_class,
        submitted_at=r.clock(),
    )
    r.b.orders[x.id], r.b.by_cid[x.cid] = x, x.id
    r.b.fill(x.id, "1.90")


def _left(r: Rig) -> list[Rec]:
    return [x for x in r.b.working(OCC) if x.side == "sell"]


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("free", [0, 1])
def test_lo7_a_late_fill_that_closes_the_trade_leaves_no_stop_at_the_broker(
    tmp_path: Path, free: int, restart: bool
) -> None:
    """Also with a lot in the account that no trade owns: the reconcile sees no more on sale than held then."""
    r, t, _, req = _lost(tmp_path)
    r.b.pos[OCC][0] += free
    _arrives_and_fills(r, req)
    if restart:
        r.clock.sleep(121)
        next_process(r)
        t = r.oms.trades[t.trade_id]
    polls(r, 100, every=2.0, until=lambda: t.state == "closed")
    assert t.state == "closed"
    polls(r, 6, every=2.0)
    assert _left(r) == [] and not [p for p in r.pages if p.startswith(LEFT)]


def test_lo7_a_late_fill_that_closes_the_trade_leaves_no_second_sell_at_the_broker(tmp_path: Path) -> None:
    """The second sell's own cancel gets no answer until a while after the first has filled and closed the trade."""
    r, t, _, req = _lost(tmp_path)
    r.b.pos[OCC][0] += 1
    plain, came, bad = r.b.cancel, list[bool](), [True]

    def cancel(oid: str, **kw: Any) -> None:
        if r.b.orders[oid].type == "limit" and bad[0]:
            raise TransportError("timeout")
        plain(oid, **kw)

    def arrives() -> None:
        if not came and [x.type for x in _left(r)] == ["limit"]:
            came.append(True)
            _arrives_and_fills(r, req)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    r.clock.on_sleep.append(arrives)
    r.submit(exit_intent(r))
    assert came and [x.type for x in _left(r)] == ["limit"]
    polls(r, 100, every=2.0, until=lambda: t.state == "closed")
    assert t.state == "closed" and [x.type for x in _left(r)] == ["limit"]
    bad[0] = False
    polls(r, 10, every=2.0)
    assert _left(r) == []


@pytest.mark.parametrize("fault", ["cancel refused", "cancel unanswered", "lookups dead"])
def test_lo7_its_cancel_is_tried_again_until_it_is_confirmed_and_paged_meanwhile(tmp_path: Path, fault: str) -> None:
    r, t, net, req = _lost(tmp_path)
    if fault != "lookups dead":
        r.b.pos[OCC][0] += 1  # a lot no trade owns: the reconcile cancels nothing then
    plain, bad, asked = r.b.cancel, [True], list[float]()

    def cancel(oid: str, **kw: Any) -> None:
        asked.append(r.clock().timestamp())
        if bad[0] and fault != "lookups dead":
            raise BrokerRejected(429, "no") if fault == "cancel refused" else TransportError("timeout")
        if fault == "lookups dead":  # from the cancel of what is left on
            net.dead = lambda kind, key: kind in ("id", "cid")
        plain(oid, **kw)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    _arrives_and_fills(r, req)
    polls(r, 100, every=2.0, until=lambda: t.state == "closed")
    polls(r, 90, every=2.0)
    if fault == "lookups dead":  # the views show it gone after the cancel: that ends it, and nothing pages
        assert r.oms._left_legs(t) == []
        assert _left(r) == [] and not [p for p in r.pages if p.startswith(LEFT)]
        return
    assert len(_left(r)) == 1 and len([p for p in r.pages if p == LEFT]) == 1
    assert 5 <= len(asked) <= 20
    bad[0] = False
    polls(r, 30, every=2.0)
    assert _left(r) == [] and t.held == 0


def test_lo7_an_ordinary_close_asks_nothing_more(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    net = RealReads(r)
    r.fill_sells_when_sleeping(OCC)
    r.submit(exit_intent(r))
    polls(r, 20, every=2.0, until=lambda: t.state == "closed")
    assert t.state == "closed"
    n = len([c for c in net.calls if c[1] in ("id", "cid")])
    polls(r, 60, every=2.0)
    assert len([c for c in net.calls if c[1] in ("id", "cid")]) == n


def test_lo10_a_leftover_whose_cancel_does_not_land_is_looked_up_twice_a_try(tmp_path: Path) -> None:
    """The cancel gets no answer and never lands. Each try looks before it and once after it, not until the poll has no
    time left: the calls and the poll belong to the open trades."""
    r, t, net, req = _lost(tmp_path)
    r.b.pos[OCC][0] += 1  # a lot no trade owns: the reconcile cancels nothing then

    def cancel(oid: str, **kw: Any) -> None:
        raise TransportError("timeout")

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    _arrives_and_fills(r, req)
    polls(r, 100, every=2.0, until=lambda: t.state == "closed")
    net.calls.clear()
    start = r.clock()
    polls(r, 60, every=2.0)
    minutes = (r.clock() - start).total_seconds() / 60
    assert len(_left(r)) == 1
    assert 2 <= len([c for c in net.calls if c[1] == "id"]) <= 12 * minutes


@pytest.mark.parametrize("what", ["stop", "exit"])
def test_lo10_a_leftover_whose_cancel_does_not_land_holds_up_no_other_trade(tmp_path: Path, what: str) -> None:
    """Beside it the broker ends the stop of another trade, or that trade is closed: as quick as with no leftover."""
    r, t, _, req = _lost(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    polls(r, 64, every=4.0)  # the calls of the minute before are free again
    r.quotes.set(OTHER, "1.98", "2.00")
    doc = r.intent(engine="gap_hunter", symbol="DEF", option=True, occ=OTHER, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    polls(r, 4, every=2.0)
    assert len(r.b.resting_stops(OTHER)) == 1
    r.b.pos[OCC][0] += 1  # a lot no trade owns: the reconcile cancels nothing then
    plain = r.b.cancel

    def cancel(oid: str, **kw: Any) -> None:
        if r.b.orders[oid].symbol == OCC:
            raise TransportError("timeout")
        plain(oid, **kw)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    _arrives_and_fills(r, req)
    polls(r, 100, every=2.0, until=lambda: t.state == "closed")
    polls(r, 44, every=2.0)  # long enough for the tries of the leftover to have used up a minute of calls
    assert t.state == "closed" and len(_left(r)) == 1
    start, own = r.clock(), r.b.resting_stops(OTHER)[0]
    if what == "stop":
        r.b._cancel_now(own)
        polls(r, 60, every=2.0, until=lambda: bool(r.b.resting_stops(OTHER)))
        assert len(r.b.resting_stops(OTHER)) == 1
    else:
        out = r.intent("exit", engine="gap_hunter", symbol="DEF", option=True, occ=OTHER, qty=1, limit=1.9, stop=None)

        def sells() -> list[Rec]:
            return [x for x in r.b.orders.values() if x.symbol == OTHER and x.type == "limit" and x.side == "sell"]

        while not sells() and (r.clock() - start).total_seconds() < 60:
            r.quotes.set(OTHER, "1.98", "2.00")
            r.submit(out)
            polls(r, 2, every=2.0)
        assert sells()
    assert (r.clock() - start).total_seconds() <= 8
