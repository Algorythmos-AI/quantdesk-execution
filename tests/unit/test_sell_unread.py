"""A sell whose lookups get no answer never leaves its lots without a stop and without a page (review of PR 57, V3-6),
and three answered lookups that do not show an order settle it only as far as the lots are free (V3-1)."""

from __future__ import annotations

import datetime as dt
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


def test_v3_6_with_the_list_unread_too_the_lots_are_paged_and_the_stop_is_back_when_it_reads(tmp_path: Path) -> None:
    r, t = _taken(tmp_path)
    real = r.b.orders_since

    def unread(after: dt.datetime, *, priority: bool = False) -> Any:
        raise TransportError("list")

    r.b.fail_gets, r.b.orders_since = 10**6, unread  # type: ignore[method-assign]
    assert polls(r, 120, until=lambda: "NO_STOP_ORDER_UNKNOWN_T1" in r.pages) <= 20
    polls(r, 300)
    assert r.b.working(OCC) == [] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1 and t.held == 1
    r.b.orders_since = real  # type: ignore[method-assign]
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
def test_v3_1_lookups_that_answer_not_there_never_put_a_stop_over_a_sell_that_works(tmp_path: Path, sell: int) -> None:
    """The broker works the sell, answers every lookup of it with a 404, and its history cannot be read."""
    r, t = _taken(tmp_path, qty=2, sell=sell)

    def unread(after: dt.datetime, *, priority: bool = False) -> Any:
        raise TransportError("history")

    def not_there(cid: str, *, priority: bool = False) -> Any:
        return None

    r.b.orders_since, r.b.get_by_client_id = unread, not_there  # type: ignore[method-assign,assignment]
    shown = r.b.open_orders
    r.b.open_orders = lambda: [x for x in shown() if not (x.side == "sell" and x.type == "limit")]  # type: ignore[method-assign]
    _never_over(r, 300)
    leg = r.outbox.legs[t.exit_cids[-1]]
    assert leg.state is S.ABSENT and len(sells_sent(r)) == 1
    assert sum(x.qty - x.filled for x in r.b.resting_stops(OCC)) == 2 - sell  # as far as lots are free, no further
