"""The edges of the rule that settles a lost order, each pinned by a test that fails when the line is changed (review of
PR 57, V3-7)."""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import PROTECT_WINDOW, WINDOW
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.protect.orders import stop_request
from quantdesk_execution.types import BrokerOrder
from unit.test_t1_t2_exit_and_restart import ProcessDied, _lost_order, exit_intent, is_sell, opened, polls


def _overdue(tmp_path: Path, what: str = "sell") -> tuple[Rig, Trade, Leg]:
    """A lost order past its window, its lookups failing, and no view of it judged yet."""
    r, t = _lost_order(tmp_path, what)
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == ("exit" if what == "sell" else "protect")]
    judged = r.oms._lots_free
    r.oms._lots_free = lambda leg: False  # type: ignore[method-assign]
    polls(r, 60, until=lambda: r.oms.s.resolver.overdue(leg))
    r.oms._lots_free = judged  # type: ignore[method-assign]
    assert leg.unresolved
    r.oms._views_agree.clear()
    return r, t, leg


def _views(r: Rig, t: Trade, qty: int, free: int, shown: list[BrokerOrder] | None = None, n: int = 2) -> None:
    row = dataclasses.replace(r.gw.positions[OCC], qty=qty, qty_available=free)
    for _ in range(n):
        r.oms.settle_lost(t, True, {OCC: row}, shown or [])


def test_guard_v3_7_lots_held_by_an_order_nobody_shows_keep_a_lost_sell_unsettled(tmp_path: Path) -> None:
    """Two held and one free: something holds the other."""
    r, t, leg = _overdue(tmp_path)
    t.qty, t.filled_qty = 2, 2
    assert t.held == 2
    _views(r, t, 2, 1, n=4)
    assert leg.unresolved
    _views(r, t, 2, 2)
    assert leg.state is S.ABSENT


def test_guard_v3_7_more_lots_at_the_broker_than_the_trades_hold_do_not_keep_it_unsettled(tmp_path: Path) -> None:
    r, t, leg = _overdue(tmp_path)
    _views(r, t, 3, 3)
    assert leg.state is S.ABSENT


def test_guard_v3_7_another_trade_s_stop_is_no_sell_that_may_be_the_lost_one(tmp_path: Path) -> None:
    r, t, leg = _overdue(tmp_path)
    r.b.pos[OCC][0] += 1
    req = stop_request("other-stop", OCC, 1, t.asset_class, t.stop_price, t.stop_limit)
    stop = r.b.place(req)
    other = dataclasses.replace(
        t, trade_id=t.trade_id[:-1] + "x", stop_broker_id=stop.id, relinked=[], exit_cids=[], protect_cids=[]
    )
    r.oms.trades[other.trade_id] = other
    shown = r.b.open_orders()
    assert [x.id for x in shown] == [stop.id]
    _views(r, t, 2, 1, shown)
    assert leg.state is S.ABSENT


def test_guard_v3_7_every_lost_order_of_the_trade_is_settled_by_the_same_views(tmp_path: Path) -> None:
    r, t, leg = _overdue(tmp_path)
    cid = leg.cid[:-1] + "9"
    second = copy.copy(leg)
    second.cid, second.request = cid, dataclasses.replace(leg.request, client_order_id=cid)
    r.outbox.legs[cid] = second
    t.exit_cids.append(cid)
    t.relinked.append(cid)
    for _ in range(3):
        r.oms.s.resolver.resolve(second)
    assert r.oms.s.resolver.overdue(second)
    _views(r, t, 1, 1)
    assert leg.state is S.ABSENT and second.state is S.ABSENT


def _sent(tmp_path: Path, kind: str, ago: dt.timedelta) -> tuple[Rig, Leg]:
    r, _, leg = _overdue(tmp_path, "stop" if kind == "protect" else "sell")
    res = r.oms.s.resolver
    for kept in (res._failed, res._asked, res._pended):
        kept.clear()  # nothing looked up yet
    leg.lookups, leg.sent_at = 0, r.clock() - ago
    return r, leg


def _look(r: Rig, leg: Leg, *answers: bool) -> None:
    for answered in answers:
        r.b.fail_gets = 0 if answered else 1
        r.oms.s.resolver.resolve(leg)


def test_guard_v3_7_an_order_is_overdue_after_three_tries_and_not_after_two(tmp_path: Path) -> None:
    r, leg = _sent(tmp_path, "exit", 2 * WINDOW)
    _look(r, leg, False, False)
    assert not r.oms.s.resolver.overdue(leg)
    _look(r, leg, False)
    assert r.oms.s.resolver.overdue(leg)


def test_guard_v3_7_a_lookup_that_was_answered_counts_as_a_try_beside_one_that_was_not(tmp_path: Path) -> None:
    r, leg = _sent(tmp_path, "exit", 2 * WINDOW)
    _look(r, leg, True, True, False)
    assert leg.unresolved and r.oms.s.resolver.overdue(leg)


@pytest.mark.parametrize(("kind", "window"), [("exit", WINDOW), ("protect", PROTECT_WINDOW)])
def test_guard_v3_7_the_window_ends_at_its_last_second_and_a_stop_s_is_the_short_one(
    tmp_path: Path, kind: str, window: dt.timedelta
) -> None:
    r, leg = _sent(tmp_path, kind, window - dt.timedelta(seconds=1))
    _look(r, leg, False, False, False)
    assert not r.oms.s.resolver.overdue(leg)
    r.clock.t += dt.timedelta(seconds=1)
    assert r.oms.s.resolver.overdue(leg)


def test_guard_v3_7_a_flatten_lost_in_a_crash_is_settled_as_an_exit_is(tmp_path: Path) -> None:
    r, t = opened(tmp_path)

    def dies(req: Any) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, "flatten"))
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "flatten"]
    r.clock.sleep(121)
    r.holder = "execution.serve.2"
    r.restart()
    assert r.oms.trades[t.trade_id].relinked == [leg.cid]  # given back at the start, before any lookup
    r.b.fail_gets = 10**6
    assert polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC))) <= 30
