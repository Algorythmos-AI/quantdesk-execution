"""One pause per order for the lookups by our own order id too (LO-3): an order that cannot be read never holds back
another trade's stop, a stop's own lookup waits two seconds at most, and what is kept of it goes."""

from __future__ import annotations

import datetime as dt
import itertools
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
from quantdesk_execution.types import OrderRequest
from unit.test_t1_t2_exit_and_restart import is_stop, next_process, opened, option_entry, polls


def _adapter(clock: Clock, dead: set[str]) -> tuple[AlpacaBroker, list[tuple[float, str]]]:
    calls: list[tuple[float, str]] = []

    def answer(q: httpx.Request) -> httpx.Response:
        cid = q.url.params.get("client_order_id", "")
        calls.append((clock().timestamp(), cid))
        if cid in dead or "*" in dead:
            return httpx.Response(504)
        return httpx.Response(200, json=[]) if q.url.path == "/v2/orders" else httpx.Response(404)

    def mono() -> float:
        return clock().timestamp()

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


def _clock() -> Clock:
    return Clock(dt.datetime(2026, 12, 1, 15, 30, tzinfo=dt.UTC))


def _unread(b: AlpacaBroker, cid: str, **kw: Any) -> str:
    with pytest.raises(TransportError) as e:
        b.get_by_client_id(cid, **kw)
    return str(e.value)


def test_lo3_an_order_unread_by_our_id_holds_back_no_other_and_is_no_outage() -> None:
    clock = _clock()
    b, _ = _adapter(clock, {"stuck"})
    for _ in range(45):
        assert _unread(b, "stuck") in ("HTTP 504", "BACKING_OFF")
        assert b.get_by_client_id("other") is None and b.open_orders() == []
        clock.sleep(2)
    assert b.outage_s() == 0


@pytest.mark.parametrize(("priority", "longest"), [(True, 2), (False, 60)])
def test_lo3_a_stop_s_lookup_by_our_id_waits_two_seconds_at_most(priority: bool, longest: int) -> None:
    clock = _clock()
    b, calls = _adapter(clock, {"stuck"})
    for _ in range(400):
        _unread(b, "stuck", priority=priority)
        clock.sleep(1)
    gaps = [b - a for (a, _), (b, _) in itertools.pairwise(calls)]
    assert gaps[0] == 2 and max(gaps) == longest


def test_lo3_an_own_id_nobody_asks_about_any_more_leaves_nothing_behind() -> None:
    clock = _clock()
    b, _ = _adapter(clock, {"*"})
    for n in range(50):
        _unread(b, f"o{n}")
    clock.sleep(601)
    _unread(b, "last")
    assert len(b._next_try) == len(b._backoff) == len(b._order_failed) == 1


def _lost(r: Rig, wanted: Any) -> None:
    """The next such send never arrives, and gets no answer."""

    def lose(req: OrderRequest) -> None:
        if wanted(req):
            r.b.on_place.remove(lose)
            r.b.fail_next_place = "never_arrived"

    r.b.on_place.append(lose)


@pytest.mark.parametrize("crash", [False, True])
def test_lo3_a_stop_that_never_arrived_rests_again_though_no_lookup_by_our_id_answers(
    tmp_path: Path, crash: bool
) -> None:
    r, t = opened(tmp_path)
    net = RealReads(r)
    net.dead = lambda kind, key: kind == "cid"
    _lost(r, is_stop)
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    polls(r, 6, every=2.0)
    assert r.b.resting_stops(OCC) == []
    if crash:
        r.clock.sleep(121)  # the old process's lease runs out
        next_process(r)
        net.dead = lambda kind, key: kind == "cid"
    polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC)), every=2.0)
    assert [x.qty for x in r.b.resting_stops(OCC)] == [1] and r.oms.trades[t.trade_id].held == 1


def test_lo3_in_one_sweep_the_orders_that_failed_before_wait_after_the_first_that_gets_no_answer(
    tmp_path: Path,
) -> None:
    """Each can take its whole timeout, inside the poll that reads the account and rests the stops."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    option_entry(r, 1)
    first = next(iter(r.outbox.legs.values()))
    for n in range(4):
        r.b.fail_next_place, r.b.fail_gets = "never_arrived", 1
        req = OrderRequest(**{**first.request.__dict__, "client_order_id": f"{first.intent_id[:-1]}{n}-x0"})
        r.oms.s.send("exit", f"{first.intent_id[:-1]}{n}", "options_clone", req, entry=False)
    asked: list[str] = []

    def dead(cid: str, **kw: Any) -> Any:
        asked.append(cid)
        raise TransportError("timeout")

    r.b.get_by_client_id = dead  # type: ignore[method-assign,assignment]
    r.clock.sleep(90)
    seen = set()
    for _ in range(60):
        asked.clear()
        r.oms.s.resolver.sweep()
        assert len(asked) <= 1
        seen |= set(asked)
        r.clock.sleep(2)
    assert len(seen) == 4  # they take turns
