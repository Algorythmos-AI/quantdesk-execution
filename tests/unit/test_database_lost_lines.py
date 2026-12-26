"""DB-3, DB-5: single conditions of the rule that no other test sees missing, one short scene each."""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from pathlib import Path

import pytest

from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.risk.database_lost import ASK_AGAIN_S
from unit.test_database_lost import WINDOW_S, Sim
from unit.test_database_lost_age import _lock_held
from unit.test_database_lost_calls import Many, _no_store, _old_renewal, _renew, _sell_out
from unit.test_database_lost_unread_stop import Unread, _back_unseen
from unit.test_read_backoff import LIST, Wire


def test_db3_a_followed_stop_that_the_broker_does_not_find_gets_no_second_one_beside_it(tmp_path: Path) -> None:
    """One whole view without it and then none, its id answers "not found", the order history has no row of it (LO-1
    would read it there), and it can still sell (`beside`).
    For as long as an exit keeps its stop away (`exit_hold_s`): what the ordinary poll does after that is not looked at."""
    s = _back_unseen(tmp_path, "account", land_s=10_000.0)
    held = s.r.b.positions  # they call the lot free: else no room (`_protect`) would keep a second stop away as well
    s.r.b.positions = lambda: [replace(p, qty_available=p.qty) for p in held()]  # type: ignore[method-assign]
    s.fail = (("account",), s.age + 2, 60.0)
    stop, get, listed = s.trades[0].stop_broker_id, s.r.b.get, s.r.b.open_orders
    s.r.b.get = lambda oid, **k: None if oid == stop else get(oid, **k)  # type: ignore[method-assign]
    s.r.b.open_orders = lambda: [o for o in listed() if o.id != stop]  # type: ignore[method-assign]
    past = s.r.b.orders_since
    s.r.b.orders_since = lambda *a, **k: [o for o in past(*a, **k) if o.id != stop]  # type: ignore[method-assign]
    s.log.clear()
    s.run_for(10)
    assert s.r.sender.known(stop) is None and s.sent("place") == [] and s.stop_of(0) == 1


def test_db3_an_order_list_that_answers_again_ends_the_outage_and_the_next_failure_waits_2_s() -> None:
    w = Wire()
    w.down = {LIST}
    w.went_out(w.b.open_orders)
    w.now, w.down = 2.0, set()
    assert w.went_out(w.b.open_orders) and w.b.outage_s() == 0.0
    w.down = {LIST}
    assert w.went_out(w.b.open_orders)
    w.now = 4.0
    assert w.went_out(w.b.open_orders)


def test_db3_with_the_polls_time_over_and_no_free_call_the_held_read_is_still_made(tmp_path: Path) -> None:
    s = Many(tmp_path, (1, 1, 1))
    _sell_out(s, 0, 1, 2)
    _no_store(s)
    s.r.gw.database_lost.renewed()  # each holds the calls of its way back
    s.r.clock.t += dt.timedelta(seconds=11)
    s.use_up()
    s.r.gw.oms.deadline = s.r.clock()
    assert s.r.sender.past_deadline()
    for t in s.trades:
        s.r.oms.sync(t, s.r.gw.positions, s.r.gw.open_orders)
    assert s.under_stops()


def test_db3_a_sells_cancel_that_lands_after_12_s_is_seen_with_the_trades_own_calls(tmp_path: Path) -> None:
    """Asked a second time by then: that asking has no call to spare for."""
    s = Unread(tmp_path, call_s=0.05)
    s.lose()
    s.poll_until(lambda: bool(s.sells(0)))
    s.full_from, s.land_s = 0.0, 12.0
    s.run(WINDOW_S - 5)
    assert s.under_stops() and s.longest() <= 10


def test_db3_the_reads_of_a_parts_sell_leave_the_calls_that_make_its_stop_whole(tmp_path: Path) -> None:
    """The rest of the trade is under a stop: that one's cancel and its read, and the new one."""
    s = Unread(tmp_path, (2,), call_s=0.05, land_s=0.0)
    s.lose()
    s.run(30)
    s.ask("exit", 0, 1)
    s.poll_until(lambda: bool(s.sells(0)))
    s.full_from, s.land_s = 0.0, 10_000.0
    s.run(65)
    assert s.sells(0) and s.stop_of(0) == 1 and s.r.sender.holding(s.trades[0].trade_id) == 3


def test_db3_the_held_reads_of_one_order_come_after_2_4_8_and_16_s(tmp_path: Path) -> None:
    s = Many(tmp_path, (1,), call_s=0.0)
    stop, trade, rule = s.trades[0].stop_broker_id, s.trades[0].trade_id, s.r.gw.database_lost
    assert s.r.sender.reserve(trade, 7)
    at = []
    for second in range(60):
        s.use_up()
        had = s.r.sender.holding(trade)
        try:
            with rule.asking(trade, stop, 1):
                s.r.sender.read_id(stop, priority=True)
        except TransportError:
            pass
        if s.r.sender.holding(trade) < had:
            at.append(second)
        s.r.clock.t += dt.timedelta(seconds=1)
    assert at == [0, 2, 6, 14, 30, 46] and ASK_AGAIN_S[-1] == 16.0  # and one is kept for the new stop


def test_db3_a_store_that_refuses_inside_a_slow_poll_ends_the_rule_without_an_order_or_a_page(tmp_path: Path) -> None:
    s = Many(tmp_path, (1,))
    _sell_out(s, 0)
    s.poll()
    s.r.clock.t += dt.timedelta(seconds=46 - s.age)
    s.store.rows["live-main"] = ["execution.other", 9, s.r.clock() + dt.timedelta(hours=1)]
    s.log.clear()
    s.r.gw.database_lost.put_back()  # a slow read of this poll has just ended
    assert s.r.gw.lease.token is None
    s.run_for(10)
    assert s.log == [] and s.paged("DATABASE_LOST_NO_STOP_T1") == 0


@pytest.mark.parametrize("ours", [True, False], ids=["its own stop", "a stop the broker made"])
def test_db3_a_trade_given_up_whose_stop_rests_after_all_is_not_sold(tmp_path: Path, ours: bool) -> None:
    """Only the stop that a given-up trade got while no sell could go is taken away again."""
    s = Sim(tmp_path)
    s.t.protect_given_up = True  # its stop was not seen in time (`H1_PROTECTION_TIMEOUT`)
    s.t.stop_cid = s.t.stop_cid if ours else ""
    s.log.clear()
    s.run_for(90)
    assert s.stop_rests() and s.log == []


def test_db3_an_outage_between_two_polls_leaves_a_sell_its_way_back(tmp_path: Path) -> None:
    """Only the exit met it: the renewal of every poll was good."""
    s = Many(tmp_path, (1,))
    _old_renewal(s, 46)
    s.ask("flatten", 0, 1)
    assert s.sells(0) and s.r.gw.lease.outage_s() is not None
    s.store.down = False
    _lock_held(s, False)
    _renew(s)
    assert s.r.gw.lease.outage_s() is None and s.r.oms.s.outage.way_back() == 3


def test_db3_a_refused_lease_ends_the_follow_up(tmp_path: Path) -> None:
    s = _back_unseen(tmp_path, "account", land_s=10_000.0)
    s.poll()
    rule, row = s.r.gw.database_lost, s.store.rows["live-main"]
    assert rule._followed()
    s.store.rows["live-main"] = ["execution.other", 9, s.r.clock() + dt.timedelta(hours=1)]
    s.poll()
    assert s.r.gw.lease.token is None
    s.store.rows["live-main"] = row
    s.poll()
    assert s.r.gw.lease.token is not None and not rule._followed()


def test_db3_the_follow_up_ends_after_one_window(tmp_path: Path) -> None:
    s = _back_unseen(tmp_path, "account", land_s=10_000.0)
    s.run_for(WINDOW_S - 8)
    assert s.r.gw.database_lost._followed()
    s.run_for(12)
    assert not s.r.gw.database_lost._followed()
