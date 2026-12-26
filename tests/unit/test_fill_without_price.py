"""A fill the broker tells without its price (LO-19): the stop does not wait for it, for its level comes from the intent.
The price is asked for until it is known, also when the trade has closed meanwhile, and only then does the trade's
loss count in the loss limits. Through the real adapter's reads."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from unit.test_gone_by_the_views import _bought
from unit.test_t1_t2_exit_and_restart import ENGINE, opened, polls
from unit.test_two_stops import resting


def _told(r: Rig, ref: str) -> None:
    """The stream tells the order's fill without a price."""
    told = replace(r.b.view(r.b.rec(ref)), filled_avg_price=None)
    r.gw.on_trade_update(TradeUpdate("fill", told, None, 1, 1, "x", ""))


def _bought_blind(tmp_path: Path) -> tuple[Rig, Trade, Callable[[], None]]:
    """The buy filled at 2.00, told without its price, and no lookup and no order list answers until the end of that."""
    r, t = _bought(tmp_path)
    r.gw.on_stream_state(True)
    net, on = RealReads(r), [True]
    net.dead = lambda kind, key: on[0] and kind in ("id", "cid", "list")
    r.b.fill(t.entry_cid, "2.00")
    _told(r, t.entry_cid)
    return r, t, lambda: on.__setitem__(0, False)


def _counted(r: Rig) -> list[Decimal]:
    """What the loss limits are given as realised for the engine, poll by poll."""
    plain, seen = r.gw.latches.check, list[Decimal]()

    def check(*a: Any, **kw: Any) -> Any:
        seen.append(kw["engine_realised"].get(ENGINE, Decimal(0)))
        return plain(*a, **kw)

    r.gw.latches.check = check  # type: ignore[method-assign]
    return seen


@pytest.mark.parametrize("after", ["the same process", "a restart, the list read once", "a restart, no list"])
def test_lo19_the_stop_does_not_wait_for_the_price_of_the_fill(tmp_path: Path, after: str) -> None:
    """The process ends right after the stream told it, so the next one has the fill on record without its price.
    When that one cannot read the order list either, an order of the trade may be out unknown to it, and for the 120 s of
    a lost order's window nothing is sent for the trade (FF-1, FX-4). A named limit, docs/state-machine.md."""
    r, t, _ = _bought_blind(tmp_path)
    if after != "the same process":
        r.restart()
        net, lists = RealReads(r), 1 if after == "a restart, the list read once" else 0
        net.dead = lambda kind, key: (
            kind in ("id", "cid") or (kind == "list" and [c[1] for c in net.calls].count("list") > lists)
        )
        net.change = lambda kind, key, body: [x | {"filled_avg_price": None} for x in body] if kind == "list" else body
    most = 124 if after == "a restart, no list" else 4
    assert polls(r, 180, every=2.0, until=lambda: bool(resting(r))) <= most
    t = r.oms.trades[t.trade_id]
    assert resting(r) == [1] and t.held == 1 and r.outbox.legs[t.entry_cid].avg_price is None
    assert ("NO_KNOWN_STOP" in r.pages) == (most == 124)  # told after 62 s


@pytest.mark.parametrize("how", ["kill3", "session end"])
def test_lo19_a_close_asked_while_the_order_list_is_unread_after_a_restart_sends_nothing(
    tmp_path: Path, how: str
) -> None:
    """The limit above, its other half: a stop or a sell of the process before may be out, so nothing is sold either."""
    r, t, _ = _bought_blind(tmp_path)
    r.restart()
    net = RealReads(r)
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    if how == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    else:
        close = r.clock() + r.gw.lim.flat_before_close
        r.gw._close_at = lambda: close  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(OCC)
    polls(r, 100, every=2.0)
    t = r.oms.trades[t.trade_id]
    assert t.held == 1 and t.exit_cids == [] and t.protect_cids == []
    assert {"ORDER_LIST_UNREADABLE", "LATCH_UNPROTECTED", "NO_KNOWN_STOP"} <= set(r.pages)
    net.dead = lambda kind, key: False
    assert polls(r, 60, every=2.0, until=lambda: not t.active) <= 10  # the list is read: closed at once
    assert r.b.held_qty(OCC) == 0


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed meanwhile"])
def test_lo19_the_price_comes_later_and_the_loss_counts(tmp_path: Path, closed: bool) -> None:
    """The positions show no price either, so only the order's own counts: told by the stream, or read once all is sold."""
    r, t, back = _bought_blind(tmp_path)
    rows = r.b.positions
    r.b.positions = lambda *a, **kw: [replace(p, avg_entry_price=Decimal(0)) for p in rows(*a, **kw)]  # type: ignore[method-assign]
    counted = _counted(r)
    polls(r, 10, every=2.0)
    if closed:
        r.b.fill(t.stop_broker_id, "1.40")
        r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.stop_broker_id)), Decimal("1.40"), 1, 1, "y", ""))
        polls(r, 10, every=2.0)
        assert t.state == "closed" and t.realised() == 0
    back()
    if not closed:
        r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.entry_cid)), Decimal("2.00"), 1, 1, "z", ""))
    polls(r, 40, every=2.0)
    assert t.avg_entry == Decimal("2.00")
    if not closed:
        r.b.fill(t.stop_broker_id, "1.40")
        polls(r, 10, every=2.0)
    assert t.state == "closed" and t.realised() == Decimal("-60") and counted[-1] == Decimal("-60")


def _sold(r: Rig, t: Trade) -> None:
    """The stop sells the lot at 1.40: with nothing held a price is asked for (FP-2)."""
    r.b.fill(t.stop_broker_id, "1.40")
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.stop_broker_id)), Decimal("1.40"), 1, 1, "y", ""))


def test_lo19_the_order_list_tells_the_price_when_no_lookup_answers(tmp_path: Path) -> None:
    r, t, _ = _bought_blind(tmp_path)
    net = RealReads(r)
    net.dead = lambda kind, key: kind in ("id", "cid")
    polls(r, 4, every=2.0)
    _sold(r, t)
    polls(r, 20, every=2.0)
    assert r.outbox.legs[t.entry_cid].avg_price == Decimal("2.00") and [c[1] for c in net.calls].count("list") == 1


def test_lo19_the_fill_has_its_row_in_the_journal_once_its_price_is_known(tmp_path: Path) -> None:
    r, t, back = _bought_blind(tmp_path)
    polls(r, 10, every=2.0)
    leg = r.outbox.legs[t.entry_cid]
    assert "fill" not in leg.history
    back()
    _sold(r, t)
    polls(r, 40, every=2.0)
    assert leg.history.count("fill") == 1 and leg.avg_price == Decimal("2.00")
    r.restart()
    assert r.outbox.legs[t.entry_cid].avg_price == Decimal("2.00")


def test_lo19_a_sale_told_without_its_price_is_booked_once_it_is_known(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.gw.on_stream_state(True)
    polls(r, 4, every=2.0)
    RealReads(r)
    r.b.fill(t.stop_broker_id, "1.40")
    _told(r, t.stop_broker_id)
    polls(r, 20, every=2.0)
    assert t.state == "closed" and t.realised() == Decimal("-60")


def test_lo19_a_price_that_never_comes_costs_two_lookups_a_minute(tmp_path: Path) -> None:
    r, t = _bought(tmp_path)
    r.gw.on_stream_state(True)
    net = RealReads(r)
    net.change = lambda kind, key, body: (
        [x | {"filled_avg_price": None} for x in body] if isinstance(body, list) else body | {"filled_avg_price": None}
    )
    r.b.fill(t.entry_cid, "2.00")
    _told(r, t.entry_cid)
    polls(r, 4, every=2.0)
    n, entry = len(net.calls), r.b.rec(t.entry_cid).id
    polls(r, 120, every=2.0)
    assert [c for c in net.calls[n:] if c[2] == entry] == [] and resting(r) == [1]  # none while it is held (FP-2)
    _sold(r, t)
    polls(r, 4, every=2.0)
    n = len(net.calls)
    polls(r, 120, every=2.0)
    assert 3 <= len([c for c in net.calls[n:] if c[2] == entry]) <= 6 and t.state == "closed"
