"""Looking up one order by its broker id while some lookups get no answer (C3-P):
through the real adapter's pauses and call budget where they decide, on the double elsewhere."""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.real_reads import RealReads
from doubles.rig import OCC, Clock, Rig
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import RateBudget
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.oms.turns import LookupTurns
from unit.test_t1_t2_exit_and_restart import _lost_sell, bought, exit_intent, opened, polls, sold

SERVE_S = 2.0  # the wait between two polls of the running service


# ---- C3-P1 to P4: the pause of one order, in the adapter -----------------------------------------------------------
def _adapter(clock: Clock, dead: Callable[[str], bool]) -> tuple[AlpacaBroker, list[tuple[float, str]]]:
    calls: list[tuple[float, str]] = []

    def mono() -> float:
        return clock().timestamp()

    def answer(q: httpx.Request) -> httpx.Response:
        calls.append((mono(), q.url.path))
        if dead(q.url.path):
            return httpx.Response(504)
        return httpx.Response(200, json=[]) if q.url.path == "/v2/orders" else httpx.Response(404)

    b = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.PAPER,
        transport=httpx.MockTransport(answer),
        monotonic=mono,
        sleep=clock.sleep,
        budget=RateBudget(monotonic=mono),
    )
    return b, calls


def _unread(b: AlpacaBroker, order: str, **kw: Any) -> str:
    with pytest.raises(TransportError) as e:
        b.get(order, **kw)
    return str(e.value)


def test_c3p1_an_order_that_cannot_be_read_holds_back_neither_the_lists_nor_another_order() -> None:
    clock = Clock(dt.datetime(2026, 12, 1, 15, 30, tzinfo=dt.UTC))
    b, _ = _adapter(clock, lambda p: p.endswith("/stuck"))
    assert _unread(b, "stuck") == "HTTP 504"
    assert b.orders_since(clock()) == [] and b.open_orders() == [] and b.get("other") is None
    assert _unread(b, "stuck") == "BACKING_OFF"  # it alone waits, and a list that was read does not end that


@pytest.mark.parametrize(("priority", "longest"), [(True, 2), (False, 60)])
def test_c3p2_a_stop_s_lookup_waits_two_seconds_at_most_and_an_entry_s_doubles_to_sixty(
    priority: bool, longest: int
) -> None:
    clock = Clock(dt.datetime(2026, 12, 1, 15, 30, tzinfo=dt.UTC))
    b, calls = _adapter(clock, lambda p: True)
    for _ in range(400):
        _unread(b, "stuck", priority=priority)
        clock.sleep(1)
    gaps = [b - a for (a, _), (b, _) in itertools.pairwise(calls)]
    assert gaps[0] == 2 and max(gaps) == longest


def test_c3p3_only_a_list_or_the_account_unread_is_an_outage() -> None:
    clock = Clock(dt.datetime(2026, 12, 1, 15, 30, tzinfo=dt.UTC))
    down = {"/v2/orders/stuck"}
    b, _ = _adapter(clock, lambda p: p in down)
    for _ in range(90):
        with pytest.raises(TransportError):
            b.get("stuck", priority=True)
        b.open_orders()
        clock.sleep(1)
    assert b.outage_s() == 0
    down.add("/v2/orders")
    for _ in range(70):
        with pytest.raises(TransportError):
            b.open_orders()
        clock.sleep(1)
    assert b.outage_s() == 70


def test_c3p1_an_order_nobody_asks_about_any_more_leaves_nothing_behind() -> None:
    clock = Clock(dt.datetime(2026, 12, 1, 15, 30, tzinfo=dt.UTC))
    b, _ = _adapter(clock, lambda p: "/v2/orders/" in p)
    for n in range(50):
        _unread(b, f"o{n}")
    clock.sleep(601)
    _unread(b, "last")
    assert set(b._next_try) == set(b._backoff) == set(b._order_failed) == {"/v2/orders/last"}


# ---- C3-P5 and P6: whose turn it is --------------------------------------------------------------------------------
def test_c3p6_an_order_kept_waiting_goes_before_one_that_failed_and_a_stop_before_an_entry() -> None:
    t = LookupTurns()
    with t.one("poll"):
        assert t.may("a", True)
        t.had("a", False)
        assert not t.may("entry", False) and not t.may("stop", True)  # one failure ends the round
    with t.one("poll"):
        assert not t.may("a", True) and not t.may("entry", False) and t.may("stop", True)
        t.had("stop", True)
    with t.one("poll"):
        assert not t.may("a", True) and t.may("entry", False)
        t.had("entry", True)
        assert t.may("a", True)  # nobody waits any more
    with t.one("poll"):
        assert t.may("a", True)


def test_c3p6_an_order_that_waited_and_is_not_asked_about_again_holds_nobody_back() -> None:
    t = LookupTurns()
    with t.one("poll"):
        t.had("a", False)
        assert not t.may("gone", True)
    with t.one("poll"):
        assert not t.may("a", True)
    with t.one("poll"):
        assert t.may("a", True)


def test_c3p5_an_intent_has_a_lookup_of_its_own_and_a_job_is_never_held_back() -> None:
    t = LookupTurns()
    with t.one("poll"):
        t.had("a", False)
        assert not t.may("b", True)
    with t.one("intent"):
        assert t.may("a", True)
        t.had("a", False)
        assert not t.may("b", True)
    t.had("a", False)
    assert t.may("b", True)


SYMS = ("ABC", "DEF", "GHI", "JKL")


def _stuck(tmp_path: Path, stuck: int, slow: float) -> tuple[Rig, RealReads, list[Trade]]:
    """`stuck` + 1 trades whose stops the broker ended, the stream down. The stops of all but the last trade cannot be
    looked up; the last one's can, and it is asked about after them."""
    r = Rig(tmp_path)
    r.arm()
    trades = [r.entered(symbol=s)[1] for s in SYMS[: stuck + 1]]
    net = RealReads(r, slow=slow)
    bad = {t.stop_broker_id for t in trades[:-1]}
    net.dead = lambda kind, key: kind == "id" and key in bad
    for t in trades:
        r.b.orders[t.stop_broker_id].status = "canceled"  # the broker's doing
    return r, net, trades


def _watch(r: Rig, seconds: float, until: Callable[[], bool] = lambda: False) -> dict[str, float]:
    """The running service: a poll, then two seconds. Counted: polls, those without a fresh view, the longest one."""
    start, n, blind, longest = r.clock(), 0, 0, 0.0
    while (r.clock() - start).total_seconds() < seconds and not until():
        r.clock.sleep(SERVE_S)
        for q in r.quotes.q.values():
            q["ts"] = None
        r.beat()
        before, seen = r.clock(), r.gw._view_at
        r.gw.poll()
        n, blind = n + 1, blind + (r.gw._view_at == seen)
        longest = max(longest, (r.clock() - before).total_seconds())
        assert sold(r) <= bought(r)
    return {"after": (r.clock() - start).total_seconds(), "polls": n, "blind": blind, "longest": longest}


@pytest.mark.parametrize("slow", [0.0, 5.0])
@pytest.mark.parametrize("stuck", [1, 2, 3])
def test_c3p6_a_stop_that_can_be_read_is_not_kept_waiting_by_those_that_cannot(
    tmp_path: Path, stuck: int, slow: float
) -> None:
    r, _, trades = _stuck(tmp_path, stuck, slow)
    last = trades[-1]
    seen = _watch(r, 120, until=lambda: len(r.b.resting_stops(last.symbol)) == 1)
    # one lookup without an answer a poll, and nobody can know which will get none: its turn comes after theirs
    assert seen["after"] <= (stuck + 1) * SERVE_S + stuck * slow
    rest = _watch(r, 120)
    assert rest["longest"] <= slow + 1 and rest["blind"] <= 0.2 * rest["polls"]


@pytest.mark.parametrize("lasted", [40, 200])
def test_c3p2_a_landed_cancel_is_read_back_in_the_first_poll_after_the_lookups_return(
    tmp_path: Path, lasted: int
) -> None:
    r, t = opened(tmp_path)
    net = RealReads(r)
    cancel = r.b.cancel

    def lands_and_the_lookups_go(order: str, **kw: Any) -> None:
        cancel(order, **kw)
        net.dead = lambda kind, key: kind in ("id", "list")  # its row in the order list would tell too (LO-1)
        r.oms._lots_free = lambda leg: False  # type: ignore[method-assign]  # and so would two fresh views

    r.b.cancel = lands_and_the_lookups_go  # type: ignore[method-assign,assignment]
    r.submit(exit_intent(r))
    r.b.cancel = cancel  # type: ignore[method-assign]
    _watch(r, lasted)
    assert r.b.working(OCC) == [] and t.held == 1  # cancelled, and nothing can tell
    net.dead = lambda kind, key: False
    seen = _watch(r, 60, until=lambda: bool(r.b.working(OCC)) or t.held == 0)
    assert seen["polls"] == 1


def _and_another_fails(r: Rig) -> None:
    """In every poll a lookup by id of some other order gets no answer before the lost orders are looked at."""
    sweep = r.oms.s.resolver.sweep

    def after_one(*a: Any, **kw: Any) -> Any:
        with pytest.raises(TransportError):
            r.oms.s.read_id("another", priority=True)
        return sweep(*a, **kw)

    r.oms.s.resolver.sweep = after_one  # type: ignore[method-assign]


def test_c3p5_a_cancel_whose_lookup_has_to_wait_its_turn_does_not_hold_up_the_poll(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    s = r.oms.s
    with s.turns.one("poll"):
        s.turns.had(t.stop_broker_id, False)
        assert not s.turns.may("waiting", True)
    before = r.clock()
    with s.turns.one("poll"):
        assert s.confirm_terminal(t.stop_broker_id, priority=True) == (False, None)
    assert r.clock() == before


# ---- the falls back to the order list, with a lookup by id failing in the same poll --------------------------------
def test_c3p_r57_17_a_lost_sell_is_settled_while_a_lookup_by_id_fails_in_every_poll(tmp_path: Path) -> None:
    r, _ = _lost_sell(tmp_path)
    net = RealReads(r)
    net.dead = lambda kind, key: kind in ("id", "cid")
    _and_another_fails(r)
    assert polls(r, 200, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 60
    assert sum(kind == "id" for _, kind, _ in net.calls) > 1


def test_c3p_v3_1_a_history_unread_while_lookups_by_id_fail_is_asked_again(tmp_path: Path) -> None:
    r, t = _lost_sell(tmp_path)
    net = RealReads(r)
    _and_another_fails(r)
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    polls(r, 120)
    assert r.outbox.legs[t.exit_cids[-1]].unresolved and r.b.working(OCC) == []
    net.dead = lambda kind, key: kind in ("id", "cid")
    assert polls(r, 120, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 70
