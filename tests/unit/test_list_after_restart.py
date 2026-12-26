"""RL-1: after a restart the order list is read though the poll's own reads take every routine call.

Until it is read, nothing is sold and no stop is rested for a trade the process started with (FF-1), so a list that
waits for a routine call leaves the lots bare. It may take a protective call, four times a minute at most, and never
the last two. Through the real adapter's reads, paging, pauses and call budget."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker import alpaca
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import CLOSE_CALLS, SEND_RESERVE, BudgetExhausted
from quantdesk_execution.oms import manager
from quantdesk_execution.oms.trades import Trade
from unit.test_closes_under_load import _full, _rig
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, option_entry, polls
from unit.test_two_stops import Watched, covered

LEASE_S = 120.0  # what the process before may still have of its lease
POLL_S = 2.0


def _restarted(tmp_path: Path, *, bare: bool = True, full: bool = True) -> tuple[Rig, Trade, RealReads, Watched]:
    """One contract held by a trade the process starts with, every routine call used, and the old lease run out.
    `bare`: its stop is gone. The new process's budget starts empty, as the real one does."""
    r = _rig(tmp_path)
    option_entry(r)
    if bare:
        r.b._cancel_now(r.b.resting_stops(OCC)[0])
    r.holder = "execution.serve.2"
    r.restart()
    (t,) = r.oms.trades.values()
    net, w = RealReads(r), Watched(r, lax=False)
    if full:
        _full(r, net)
    return r, t, net, w


def _lists(net: RealReads) -> list[dt.datetime]:
    return [at for at, kind, _ in net.calls if kind == "list"]


def _most_a_minute(times: list[dt.datetime]) -> int:
    return max((sum(0 <= (x - a).total_seconds() < 60 for x in times) for a in times), default=0)


def test_rl1_a_bare_contract_has_its_stop_as_soon_as_the_old_lease_is_over(tmp_path: Path) -> None:
    r, t, net, w = _restarted(tmp_path)
    took = polls(r, 400, until=lambda: covered(r), every=POLL_S)
    assert LEASE_S - 5 <= took <= LEASE_S + 10
    assert len(_lists(net)) == 1 and w.tries == [] and w.over == 0
    assert t.trade_id not in r.oms.unread
    polls(r, 200, every=POLL_S)
    assert len(_lists(net)) == 1  # read once


@pytest.mark.parametrize("how", ["exit", "kill3"])
def test_rl1_an_exit_and_a_kill_go_out_as_soon_as_the_old_lease_is_over(tmp_path: Path, how: str) -> None:
    r, _, net, w = _restarted(tmp_path, bare=False)
    r.fill_sells_when_sleeping(OCC)
    start, doc = r.clock(), exit_intent(r)
    if how == "kill3":
        r.kill(3, ENGINE)
    while r.b.held_qty(OCC) and (r.clock() - start).total_seconds() < 400:
        if how == "exit":
            r.submit(doc)
        polls(r, POLL_S, every=POLL_S)
    assert r.b.held_qty(OCC) == 0 and (r.clock() - start).total_seconds() <= LEASE_S + 40
    assert w.tries == [] and w.over == 0 and len(_lists(net)) == 1


def _no_answer(net: RealReads, mp: pytest.MonkeyPatch) -> None:
    net.dead = lambda kind, key: kind == "list"


def _too_many(net: RealReads, mp: pytest.MonkeyPatch) -> None:
    _status(net, 429)


def _status(net: RealReads, code: int) -> None:
    plain = net._answer

    def answer(q: httpx.Request) -> httpx.Response:
        res = plain(q)
        return httpx.Response(code) if q.url.params.get("status") == "all" else res

    net.real._c._transport = httpx.MockTransport(answer)


def _a_page_never_comes(net: RealReads, mp: pytest.MonkeyPatch) -> None:
    """Every page is full: each asks for one more, until no call is left for it."""
    mp.setattr(alpaca, "PAGE", 1)
    plain = net._answer

    def answer(q: httpx.Request) -> httpx.Response:
        if q.url.params.get("status") == "open":
            return httpx.Response(200, json=[])
        if q.url.path == "/v2/orders":
            net.calls.append((net.r.clock(), "list", ""))
            return httpx.Response(200, json=[net.r.b.wire(next(iter(net.r.b.orders.values())))])
        return plain(q)

    net.real._c._transport = httpx.MockTransport(answer)


@pytest.mark.parametrize("fails", [_no_answer, _too_many])
def test_rl1_a_list_that_stays_unread_leaves_the_calls_of_a_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: Callable[..., None]
) -> None:
    r, t, net, _ = _restarted(tmp_path, bare=False)
    fails(net, monkeypatch)
    polls(r, LEASE_S, every=POLL_S)
    low, held = [99], [True]

    def look() -> None:
        low[0] = min(low[0], 20 - net.budget.used("protect"))
        held[0] = held[0] and t.trade_id in r.oms.unread

    r.clock.on_sleep.append(look)
    polls(r, 100, every=POLL_S)  # before the evidence of FX-4 ends the hold
    assert held[0] and len(_lists(net)) >= 2 and _most_a_minute(_lists(net)) <= 4
    assert low[0] >= CLOSE_CALLS + SEND_RESERVE
    assert "ORDER_LIST_UNREADABLE" in r.pages
    assert len(r.b.resting_stops(OCC)) == 1 and r.b.held_qty(OCC) == 1  # the guard: nothing sold, its stop left alone


def test_rl1_a_list_cut_off_between_two_pages_was_sent_and_waits_like_any_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, net, _ = _restarted(tmp_path, bare=False)
    _a_page_never_comes(net, monkeypatch)
    polls(r, LEASE_S + 100, every=POLL_S)
    starts = [a for i, a in enumerate(_lists(net)) if not i or a != _lists(net)[i - 1]]
    assert starts and _most_a_minute(starts) <= 4 and t.trade_id in r.oms.unread
    assert net.budget.room(SEND_RESERVE)  # the last two are never taken
    with pytest.raises(TransportError, match="PAGES_NOT_READ"):
        monkeypatch.setattr(net.budget, "take", _once_then_none(net))
        net.real.orders_since(r.clock(), priority=True)


def _once_then_none(net: RealReads) -> Callable[..., None]:
    left = [1]

    def take(pool: Any = "routine") -> None:
        if not left[0]:
            raise BudgetExhausted("RATE_BUDGET")
        left[0] -= 1

    return take


def test_rl1_a_list_of_two_pages_is_read_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, _, net, w = _restarted(tmp_path)
    plain, rows = net._answer, [r.b.wire(x) for x in r.b.orders.values()]
    monkeypatch.setattr(alpaca, "PAGE", 1)

    def answer(q: httpx.Request) -> httpx.Response:
        if q.url.params.get("status") == "open":
            net.calls.append((r.clock(), "open", ""))
            return httpx.Response(200, json=[])
        if q.url.path != "/v2/orders":
            return plain(q)
        net.calls.append((r.clock(), "list", ""))
        seen = q.url.params.get("after_order_id")
        at = next((i + 1 for i, x in enumerate(rows) if x["id"] == seen), 0)
        return httpx.Response(200, json=rows[at : at + 1])

    net.real._c._transport = httpx.MockTransport(answer)
    took = polls(r, 400, until=lambda: covered(r), every=POLL_S)
    assert took <= LEASE_S + 10 and len(_lists(net)) == len(rows) + 1 and w.tries == []


def test_rl1_a_cool_down_of_the_broker_does_not_hold_the_list_back(tmp_path: Path) -> None:
    """A 429 stops the routine reads for as long as the broker says; this one goes out in it, as every priority read."""
    r, _, net, _ = _restarted(tmp_path, full=False)
    polls(r, LEASE_S - 10, every=POLL_S)
    net.budget.cool_down(120)
    took = polls(r, 100, until=lambda: covered(r), every=POLL_S)
    assert took <= 20 and len(_lists(net)) == 1


def test_rl1_with_routine_calls_left_no_protective_one_is_used(tmp_path: Path) -> None:
    r, _, net, _ = _restarted(tmp_path, bare=False, full=False)
    polls(r, LEASE_S + 10, every=POLL_S)
    assert len(_lists(net)) == 1 and net.budget.used("protect") == 0


def test_rl1_with_the_protective_calls_down_to_the_last_two_the_list_waits_and_is_asked_at_the_next_poll(
    tmp_path: Path,
) -> None:
    """A read refused before it was sent is no try: it uses up none of the four."""
    r, _, net, _ = _restarted(tmp_path, bare=False)
    full = [True]
    free: list[dt.datetime]

    def fill() -> None:
        while full[0] and net.budget.used("protect") < 20 - SEND_RESERVE:
            net.budget.take("protect")

    # no routine call is left, so each `take` is a protective one
    r.clock.on_sleep.append(fill)
    polls(r, LEASE_S + 60, every=POLL_S)
    assert _lists(net) == [] and net.budget.room(SEND_RESERVE)
    full[0], free = False, []
    r.clock.on_sleep.append(lambda: free.append(r.clock()) if net.budget.room(SEND_RESERVE + 1) else None)
    polls(r, 90, until=lambda: bool(_lists(net)), every=POLL_S)
    assert _lists(net)[0] == free[0]  # in the very poll that has a call for it


def test_rl1_a_list_that_is_answered_but_not_understood_is_a_try_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, net, _ = _restarted(tmp_path, bare=False)

    def not_understood(*_a: object) -> Any:
        raise ValueError("a row nobody can read")

    monkeypatch.setattr(manager, "lost_orders", not_understood)
    polls(r, LEASE_S + 100, every=POLL_S)
    assert t.trade_id in r.oms.unread and len(_lists(net)) >= 2 and _most_a_minute(_lists(net)) <= 4
