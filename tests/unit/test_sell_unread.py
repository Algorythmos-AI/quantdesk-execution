"""A sell whose lookups get no answer never leaves its lots without a stop and without a page (review of PR 57, V3-6),
and three answered lookups that do not show an order settle it only as far as the lots are free (V3-1)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from unit.test_order_lookups import _watch
from unit.test_t1_t2_exit_and_restart import (
    ProcessDied,
    _never_over,
    die_after_accept,
    exit_intent,
    is_sell,
    next_process,
    opened,
    polls,
    sells_sent,
)


def _taken(tmp_path: Path, kind: str = "exit", qty: int = 1, sell: int = 1) -> tuple[Rig, Trade]:
    """The broker took the sell and lists it; the process died before the answer. The next one looks it up by id."""
    r, t = opened(tmp_path, qty)
    die_after_accept(r, is_sell, "unanswered")
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, kind, qty=sell))
    r.clock.sleep(121)
    next_process(r)
    r.pages.clear()
    return r, r.oms.trades[t.trade_id]


def _covered(r: Rig) -> bool:
    return sum(x.qty - x.filled for x in r.b.resting_stops(OCC)) == r.b.held_qty(OCC)


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_v3_6_a_sell_whose_cancel_no_lookup_confirms_gives_its_lots_their_stop_back(tmp_path: Path, kind: str) -> None:
    r, _ = _taken(tmp_path, kind)
    r.b.fail_gets = 10**6
    assert _never_over(r, 200, until=lambda: _covered(r)) <= 15
    assert len(sells_sent(r)) == 1 and not [x for x in r.pages if x.startswith("NO_STOP")]


@pytest.mark.parametrize("slow", [0.0, 5.0])
def test_v3_6_the_same_through_the_adapter_s_pauses_and_budget(tmp_path: Path, slow: float) -> None:
    r, _ = _taken(tmp_path)
    net = RealReads(r, slow=slow)
    net.dead = lambda kind, key: kind in ("id", "cid")
    assert _watch(r, 200, until=lambda: _covered(r))["after"] <= 15 + 3 * slow
    lists = [at for at, kind, _ in net.calls if kind == "list"]
    assert all(sum(0 <= (b - a).total_seconds() < 60 for b in lists) <= 4 for a in lists)


def test_v3_6_what_the_sell_sold_before_its_end_is_booked_once(tmp_path: Path) -> None:
    r, t = _taken(tmp_path, qty=2, sell=2)
    r.b.fill(sells_sent(r)[0].id, "1.90", 1)
    r.b.fail_gets = 10**6
    assert _never_over(r, 200, until=lambda: t.held == 1 and _covered(r)) <= 15
    r.b.fail_gets = 0
    polls(r, 60)
    assert t.held == 1 and _covered(r)


@pytest.mark.parametrize("fails", [("id",), ("id", "cid")])
def test_v3_6_the_other_lot_s_stop_is_never_cancelled_while_no_lookup_could_confirm_it(
    tmp_path: Path, fails: tuple[str, ...]
) -> None:
    """One of two contracts being sold: the sell's lot gets a second stop, the other lot keeps its own."""
    r, t = _taken(tmp_path, qty=2, sell=1)
    (own,) = r.b.resting_stops(OCC)
    net = RealReads(r)
    net.dead = lambda kind, key: kind in fails
    assert _never_over(r, 200, until=lambda: _covered(r)) <= 15
    _never_over(r, 300)
    assert _covered(r) and own.id in [x.id for x in r.b.resting_stops(OCC)] and t.held == 2
    net.dead = lambda kind, key: False
    r.fill_sells_when_sleeping(OCC)
    r.submit(exit_intent(r, "flatten", qty=2))
    polls(r, 60)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []


@pytest.mark.parametrize("status", ["done_for_day", "calculated", "new"])
def test_v3_6_a_sell_the_list_shows_without_an_end_is_paged_while_its_lots_have_no_stop(
    tmp_path: Path, status: str
) -> None:
    """It has left the open orders, no lookup answers, and the list never says it ended: no stop, so a page."""
    r, _ = _taken(tmp_path)
    (sell,) = sells_sent(r)
    r.b.fail_gets = 10**6
    sell.status = status
    shown = r.b.open_orders
    r.b.open_orders = lambda: [x for x in shown() if x.id != sell.id]  # type: ignore[method-assign]
    assert _never_over(r, 200, until=lambda: "NO_STOP_ORDER_UNKNOWN_T1" in r.pages) <= 40
    assert r.b.resting_stops(OCC) == [] and len(sells_sent(r)) == 1
    sell.status = "canceled"
    assert _never_over(r, 200, until=lambda: _covered(r)) <= 40


def _list_dark(r: Rig, *, read_at_the_start: bool, sell_in_it: bool = True) -> Callable[[], None]:
    """The broker's order list cannot be read; `read_at_the_start`: but for the first poll of this process, which ends
    the hold on the trades it started with (`OMS.find_lost`). The returned call ends it."""
    real, first = r.b.orders_since, []

    def orders_since(after: dt.datetime, *, priority: bool = False) -> Any:
        first.append(r.clock())
        if not read_at_the_start or first[0] != r.clock():
            raise TransportError("list")
        return [x for x in real(after) if sell_in_it or not (x.side == "sell" and x.type == "limit")]

    def over() -> None:
        r.b.orders_since = real  # type: ignore[method-assign]

    r.b.orders_since = orders_since  # type: ignore[method-assign]
    return over


def test_v3_6_a_sell_of_this_process_the_list_calls_working_is_paged_once_the_open_orders_miss_it(
    tmp_path: Path,
) -> None:
    """No crash, and a status that says it can still fill: no other rule pages for these lots."""
    r, _ = opened(tmp_path)

    def slow(req: Any) -> None:
        if is_sell(req):  # from its sell on: the stop's cancel before it lands at once
            r.b.slow_cancel = True

    r.b.on_place.append(slow)
    r.submit(exit_intent(r))
    (sell,) = sells_sent(r)
    r.pages.clear()
    r.b.fail_gets = 10**6
    shown = r.b.open_orders
    r.b.open_orders = lambda: [x for x in shown() if x.id != sell.id]  # type: ignore[method-assign]
    assert _never_over(r, 200, until=lambda: "NO_STOP_ORDER_UNKNOWN_T1" in r.pages) <= 40
    assert r.b.resting_stops(OCC) == [] and len(sells_sent(r)) == 1


def test_v3_6_with_the_list_unread_too_the_lots_are_paged_and_the_stop_is_back_when_it_reads(tmp_path: Path) -> None:
    r, t = _taken(tmp_path)
    r.b.fail_gets = 10**6
    over = _list_dark(r, read_at_the_start=True)
    assert polls(r, 120, until=lambda: "NO_STOP_ORDER_UNKNOWN_T1" in r.pages) <= 20
    polls(r, 300)
    assert r.b.working(OCC) == [] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1 and t.held == 1
    over()
    assert _never_over(r, 120, until=lambda: _covered(r)) <= 35


def test_v3_6_a_sell_that_timed_out_without_a_crash_is_settled_like_one_lost_in_a_crash(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)

    def lost(req: Any) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            r.b.fail_gets = 10**6
            raise TransportError("timeout")

    r.b.on_place.append(lost)
    r.submit(exit_intent(r))
    r.pages.clear()
    assert 118 <= _never_over(r, 900, until=lambda: _covered(r)) <= 135  # never before its window
    assert sells_sent(r) == []


@pytest.mark.parametrize("sell", [1, 2])
@pytest.mark.parametrize("ids", ["dark", "not_there"])
def test_joined_with_the_list_never_read_since_the_start_a_working_sell_is_left_alone_until_it_is(
    tmp_path: Path, ids: str, sell: int
) -> None:
    """What an earlier process sent may rest unknown to us, so for a trade it left nothing is sent, moved or cancelled
    before the list has been read, a sell we know of included: it goes on working at its limit. A named limit; with
    every lot in that sell no stop rests, and that is paged after the time a lost order is looked for."""
    r, t = _taken(tmp_path, qty=2, sell=sell)
    before = {x.id: x.status for x in r.b.orders.values()}
    over, tried = _list_dark(r, read_at_the_start=False), []
    if ids == "dark":
        r.b.fail_gets = 10**6
    else:
        tried = _ids_not_there(r)
    took = _never_over(r, 300, until=lambda: "NO_STOP_ORDER_UNKNOWN_T1" in r.pages)
    assert took <= 130 if sell == 2 else took >= 300
    _never_over(r, 300)
    assert {x.id: x.status for x in r.b.orders.values()} == before and t.held == 2
    assert "ORDER_LIST_UNREADABLE" in r.pages and tried == []
    r.b.fail_gets = 0
    over()
    assert _never_over(r, 120, until=lambda: _covered(r)) <= 35 and len(sells_sent(r)) == 1


@pytest.mark.parametrize("ids", ["dark", "not_there"])
def test_joined_with_the_list_never_read_a_lot_in_a_sell_long_past_its_time_rings(tmp_path: Path, ids: str) -> None:
    """The same limit with one of two lots in the sell: the other lot has its stop, so no page for a trade without any stop
    comes. The sell should have been taken back after its time limit and may not be: from a minute after that limit it
    covers its lot no more, and a lot with nothing for a minute rings."""
    r, t = _taken(tmp_path, qty=2, sell=1)
    _list_dark(r, read_at_the_start=False)
    if ids == "dark":
        r.b.fail_gets = 10**6
    else:
        _ids_not_there(r)
    (sell,) = sells_sent(r)
    since = (r.clock() - r.oms.s.ob.legs[sell.cid].sent_at).total_seconds()
    due = max(r.oms.cfg.sell_timeout_s + 60 - since, 0) + 60
    took = polls(r, 300, until=lambda: any(p.startswith("NO_KNOWN_STOP") for p in r.pages))
    if t.held != 2 or [x.qty for x in r.b.resting_stops(OCC)] != [1] or [x.qty for x in r.b.working(OCC)] != [1, 1]:
        pytest.fail("the scene has to keep two lots, a stop for one and the sell of the other")
    assert took <= due + 5


def _nobody_knows_it(r: Rig) -> list[tuple[int, int]]:
    """Every lookup by our own order id answers 404, and the order list was read once, by the first poll, and did not
    show the sell yet."""
    _list_dark(r, read_at_the_start=True, sell_in_it=False)
    return _ids_not_there(r)


def _ids_not_there(r: Rig) -> list[tuple[int, int]]:
    """Returns the stops tried from here on, as (lots, lots free at the broker at that moment)."""
    tried: list[tuple[int, int]] = []

    def not_there(cid: str, *, priority: bool = False) -> Any:
        return None

    def note(req: Any) -> None:
        p = r.b.position(OCC)
        tried.append((req.qty, 0 if p is None else p.qty_available))

    r.b.get_by_client_id = not_there  # type: ignore[method-assign,assignment]
    r.b.on_place.append(note)
    return tried


@pytest.mark.parametrize("sell", [1, 2])
def test_v3_1_a_working_sell_every_lookup_answers_not_there_for_is_known_by_the_open_orders(
    tmp_path: Path, sell: int
) -> None:
    r, _ = _taken(tmp_path, qty=2, sell=sell)
    tried = _nobody_knows_it(r)
    _never_over(r, 300)
    assert len(sells_sent(r)) == 1 and all(qty <= free for qty, free in tried) and _covered(r)


@pytest.mark.parametrize("sell", [1, 2])
def test_v3_1_a_working_sell_no_read_shows_at_all_is_never_joined_by_a_second_one(tmp_path: Path, sell: int) -> None:
    """The open orders do not show it either: only the lots that are not free tell. A named limit: with every lot in
    that sell its stop is tried, refused by the broker each time, and given up with the page for it."""
    r, t = _taken(tmp_path, qty=2, sell=sell)
    tried = _nobody_knows_it(r)
    shown = r.b.open_orders
    r.b.open_orders = lambda: [x for x in shown() if not (x.side == "sell" and x.type == "limit")]  # type: ignore[method-assign]
    _never_over(r, 300)
    assert r.outbox.legs[t.exit_cids[-1]].state is S.ABSENT and len(sells_sent(r)) == 1
    assert sum(x.qty - x.filled for x in r.b.resting_stops(OCC)) == 2 - sell
    if sell == 1:
        assert tried == [] and "NO_STOP_ORDER_UNKNOWN_T1" in r.pages
    else:
        assert "PROTECT_FAILED_CLOSING_T1" in r.pages
