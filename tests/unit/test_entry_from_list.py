"""An entry whose lookups get no answer is found in the broker's order list (night B, case 3): through the real adapter's
pauses and call budget, and on the double."""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.budget import BudgetExhausted
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.protect.orders import stop_request
from unit.test_order_lookups import _watch
from unit.test_t1_t2_exit_and_restart import ENGINE, polls


def _entry(r: Rig, qty: int = 2) -> Trade:
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=500, reason="SETUP")
    assert r.submit(doc).status == "accepted"
    return r.trade(doc)


def _covered(r: Rig) -> bool:
    """Every lot the account holds is under a stop, and no stop is for more than that."""
    n = sum(x.qty for x in r.b.resting_stops(OCC))
    assert n <= r.b.held_qty(OCC)
    return n == r.b.held_qty(OCC) > 0


@pytest.mark.parametrize("slow", [0.0, 0.5, 5.0])
@pytest.mark.parametrize("part", [None, 1])
def test_case3_an_entry_no_lookup_answers_for_is_found_in_the_order_list_and_has_its_stop(
    tmp_path: Path, part: int | None, slow: float
) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    net = RealReads(r, slow=slow)
    _watch(r, 4)
    net.dead = lambda kind, key: kind in ("id", "cid")
    r.b.fill(t.entry_cid, "2.00", part)
    seen = _watch(r, 300, until=lambda: _covered(r))
    assert seen["after"] <= 15 + 3 * slow and t.held == (part or 2) and t.avg_entry == 2
    assert "ENTRY_FROM_ORDER_LIST" in [x[1] for x in t.notes]
    assert not r.b.working_buys(OCC)  # what was left of the entry is cancelled, as after any part fill


@pytest.mark.parametrize("part", [None, 1])
def test_case3_the_same_on_the_double(tmp_path: Path, part: int | None) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    r.b.fail_gets = 10**6
    r.b.fill(t.entry_cid, "2.00", part)
    assert polls(r, 300, until=lambda: _covered(r)) <= 15 and t.held == (part or 2)


def test_case3_lots_that_fill_before_the_rest_is_cancelled_are_under_the_stop_too(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    r.b.fail_gets, r.b.slow_cancel = 10**6, True
    r.b.fill(t.entry_cid, "2.00", 1)
    polls(r, 60, until=lambda: t.held == 1)
    assert t.held == 1 and not _covered(r)  # the broker takes no stop while the rest of the entry works
    r.b.fill(t.entry_cid, "2.00")
    assert polls(r, 120, until=lambda: _covered(r)) <= 35 and t.held == 2


def test_case3_a_fill_the_list_told_is_not_booked_again_by_the_lookup_or_the_stream(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    r.b.fail_gets = 10**6
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 60, until=lambda: _covered(r))
    assert "ENTRY_FROM_ORDER_LIST" in [x[1] for x in t.notes]
    r.b.fail_gets = 0
    r.oms.s.read_id(r.outbox.legs[t.entry_cid].broker_id or "")
    polls(r, 10)
    r.oms.s.stream(r.b.view(r.b.rec(t.entry_cid)))
    polls(r, 10)
    assert t.held == t.filled_qty == 2 and _covered(r) and len(r.b.resting_stops(OCC)) == 1


def _reads(r: Rig, error: Exception | None = None) -> tuple[list[dt.datetime], Callable[[], None]]:
    """The times of the order-list reads; with `error` each of them fails until the second value is called."""
    real, at, bad = r.b.orders_since, [], [error]

    def read(after: dt.datetime, **kw: Any) -> Any:
        at.append(r.clock())
        if bad[0] is not None:
            raise bad[0]
        return real(after, **kw)

    r.b.orders_since = read  # type: ignore[method-assign]
    return at, lambda: bad.__setitem__(0, None)


@pytest.mark.parametrize("error", [TransportError("list"), BrokerRejected(403, "read refused"), ValueError("list")])
def test_case3_a_list_that_cannot_be_read_says_nothing_and_pages_and_is_asked_again(
    tmp_path: Path, error: Exception
) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    r.b.fail_gets = 10**6
    r.b.fill(t.entry_cid, "2.00")
    _, back = _reads(r, error)
    paged = polls(r, 120, until=lambda: "NO_STOP_ORDER_UNKNOWN" in r.pages)
    assert paged <= 20
    polls(r, 600 - paged)
    assert t.state == "entering" and t.held == 0 and r.b.working(OCC) == []
    assert r.pages.count("NO_STOP_ORDER_UNKNOWN") == 1
    back()
    assert polls(r, 120, until=lambda: _covered(r)) <= 35 and t.held == 2


def test_case3_the_list_is_read_four_times_in_any_minute_at_most(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    _entry(r)
    r.b.hide_new = True
    r.b.fail_gets = 10**6
    r.b.open_orders = list  # type: ignore[method-assign]  # the entry has left the open orders
    at, _ = _reads(r, TransportError("list"))
    _watch(r, 600)
    s = [(x - at[0]).total_seconds() for x in at]
    assert [round(b - a) for a, b in itertools.pairwise(s)][:3] == [6, 10, 20]
    assert max(sum(1 for y in s if x <= y < x + 60) for x in s) == 4


def test_case3_one_read_of_the_list_answers_for_every_entry_in_the_poll(tmp_path: Path) -> None:
    other = OCC.replace("ABC", "DEF")
    r = Rig(tmp_path)
    a = _entry(r)
    r.quotes.set(other, "1.98", "2.00")
    doc = r.intent(engine="gap_hunter", symbol="DEF", option=True, occ=other, qty=2, limit=2.0, stop=1.5, max_loss=500)
    assert r.submit(doc).codes == []
    b = r.trade(doc)
    r.b.fail_gets = 10**6
    at, _ = _reads(r)
    r.b.fill(a.entry_cid, "2.00")
    r.b.fill(b.entry_cid, "2.00")
    polls(r, 60, until=lambda: a.held == b.held == 2)
    assert a.held == b.held == 2 and len(at) == 1


def test_case3_one_lookup_without_an_answer_reads_no_list(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    at, _ = _reads(r)
    r.b.fill(t.entry_cid, "2.00")
    r.b.fail_gets = 1
    polls(r, 60, until=lambda: _covered(r))
    assert at == [] and t.held == 2


@pytest.mark.parametrize("other", ["terms", "id"])
def test_case3_an_order_that_is_not_ours_and_a_position_are_never_taken_for_the_entry(
    tmp_path: Path, other: str
) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    r.b.fail_gets = 10**6
    r.b.fill(t.entry_cid, "2.00")
    real = r.b.orders_since

    def changed(after: dt.datetime, **kw: Any) -> Any:
        rows = real(after, **kw)
        return [
            replace(o, qty=o.qty + 1) if other == "terms" else replace(o, client_order_id="someone-else") for o in rows
        ]

    r.b.orders_since = changed  # type: ignore[method-assign]
    polls(r, 300)
    assert r.b.held_qty(OCC) == 2 and t.held == 0 and t.state == "entering" and r.b.working(OCC) == []


def test_case3_an_entry_whose_send_was_never_answered_is_found_in_the_list_too(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    r.b.fail_next_place = "lost_response"
    r.b.fail_gets = 10**6
    doc = r.intent(engine=ENGINE, option=True, qty=2, limit=2.0, stop=1.5, max_loss=500, reason="SETUP")
    r.submit(doc)
    t = r.trade(doc)
    assert r.outbox.legs[t.entry_cid].unresolved
    r.b.fill(t.entry_cid, "2.00")
    assert polls(r, 300, until=lambda: _covered(r)) <= 30 and t.held == 2


def test_case3_the_list_is_read_though_the_polls_leave_no_routine_call(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    net = RealReads(r)
    _watch(r, 4)
    net.dead = lambda kind, key: kind in ("id", "cid")
    r.b.fill(t.entry_cid, "2.00")

    def the_rest_of_the_service() -> None:  # it leaves the poll its three reads and one lookup
        while net.budget.used() < 96:
            net.budget.take()

    r.clock.on_sleep.append(the_rest_of_the_service)
    seen = _watch(r, 120, until=lambda: _covered(r))
    assert seen["after"] <= 15 and t.held == 2


def test_case3_a_list_read_that_was_never_sent_is_tried_again_at_the_next_poll(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    r.b.fail_gets = 10**6
    r.b.fill(t.entry_cid, "2.00")
    at, back = _reads(r, TransportError("RATE_BUDGET"))
    _watch(r, 60, until=lambda: len(at) == 5)
    assert [round((b - a).total_seconds()) for a, b in itertools.pairwise(at)] == [2, 2, 2, 2]
    back()
    assert _watch(r, 60, until=lambda: _covered(r))["after"] <= 4


def test_case3_a_stop_goes_out_in_the_same_minute_as_four_reads_of_the_list(tmp_path: Path) -> None:
    """With no routine call left, all four come out of the protective window, and more of them never take its last two."""
    r = Rig(tmp_path)
    t = _entry(r, 1)
    net = RealReads(r)
    r.b.fill(t.entry_cid, "2.00")
    with pytest.raises(BudgetExhausted):
        while True:
            net.budget.take("routine")
    for _ in range(4):
        r.b.orders_since(r.clock() - dt.timedelta(hours=1), priority=True)
    with pytest.raises(BudgetExhausted):
        while True:
            net.budget.take("priority")
    leg = r.sender.send(
        "protect",
        t.trade_id,
        t.engine,
        stop_request(r.oms._cid(t, "protect"), OCC, 1, t.asset_class, t.stop_price, None),
        entry=False,
    )
    assert leg.broker_id and [x.id for x in r.b.resting_stops(OCC)] == [leg.broker_id]
