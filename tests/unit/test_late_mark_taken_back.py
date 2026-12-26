"""F7 with LO-16: a trade marked for want of a first stop is kept once the broker shows that stop, by its own times.

The broker took the first stop, its answer was lost and nothing shows the order for a minute: the gateway has disarmed
by the polls that saw no stop, and the trade is marked at 60 s, as ever. The mark is taken back only on the broker's proof, and on nothing less.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.night import NightRig, latched, option_trade, run, sells
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.protect.first_stop import found_in_time
from quantdesk_execution.risk.standing import FOUND, LATE
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
LIMIT_S = 60.0


def _codes(t: Trade) -> list[str]:
    return [n[1] for n in t.notes]


def _marked(tmp_path: Path) -> tuple[NightRig, Trade]:
    """The first stop rests from the fill on, unseen; the trade has just been marked late."""
    r = NightRig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.b.fail_next_place = "lost_response"
    r.b.hide_new, r.b.lookup_lag = True, 10**6
    r.gw.poll()
    r.b.hide_new, r.b.lookup_lag = False, 0
    run(r, 58, every=2)
    assert LATE not in _codes(t)
    run(r, 4, every=2)
    assert _codes(t).count(LATE) == 1 and latched(r, "unprotected") and not r.gw.armed()
    return r, t


def _show(r: NightRig, t: Trade) -> str:
    first = r.b.rec(t.protect_cids[0])
    first.hidden, first.lag = False, 0
    return first.id


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("shown_at", [62, 110])
def test_f7_a_first_stop_found_after_the_mark_and_in_time_by_the_brokers_times_keeps_its_trade(
    tmp_path: Path, shown_at: int, restart: bool
) -> None:
    r, t = _marked(tmp_path)
    run(r, shown_at - 62, every=2)
    if restart:
        r.restart()
    first = _show(r, t)
    run(r, 20, every=2)
    if restart:
        r.restart()  # what was taken back stays so
    run(r, 180, every=2)
    t = r.oms.trades[t.trade_id]
    assert (t.state, t.held, t.stop_broker_id) == ("open", 1, first) and not sells(r, OCC)
    assert [x.id for x in r.b.resting_stops(OCC)] == [first]
    assert _codes(t).count(FOUND) == 1
    assert latched(r, "unprotected") and not r.gw.armed()  # that it was not seen for a minute stays told


def _buy_time(value: str | None) -> Callable[[NightRig, Trade], None]:
    def change(r: NightRig, t: Trade) -> None:
        done, entry = r.oms.s._done, r.b.rec(t.entry_cid).id
        done[entry] = dataclasses.replace(done[entry], raw={**done[entry].raw, "filled_at": value})

    return change


def _stop_time(after_s: float | None) -> Callable[[NightRig, Trade], None]:
    def change(r: NightRig, t: Trade) -> None:
        filled = r.b.rec(t.entry_cid).filled_at
        assert filled is not None
        at = None if after_s is None else filled + dt.timedelta(seconds=after_s)
        r.b.rec(t.protect_cids[0]).submitted_at = at

    return change


@pytest.mark.parametrize(
    "doubt",
    [
        pytest.param(_buy_time(None), id="the buy's time is missing"),
        pytest.param(_buy_time("soon"), id="the buy's time cannot be read"),
        pytest.param(_stop_time(None), id="the stop's time is missing"),
        pytest.param(_stop_time(-1), id="the stop is dated before the buy"),
        pytest.param(_stop_time(61), id="the stop came too late"),
    ],
)
def test_f7_the_mark_stays_when_the_brokers_times_do_not_prove_the_stop(
    tmp_path: Path, doubt: Callable[[NightRig, Trade], None]
) -> None:
    r, t = _marked(tmp_path)
    doubt(r, t)
    _show(r, t)
    r.fill_sells_when_sleeping(OCC)
    run(r, 80, every=2)
    assert "STOP_FOUND_LATE" in _codes(t) and FOUND not in _codes(t)
    assert t.state == "closed" and len(sells(r, OCC)) == 1 and r.b.held_qty(OCC) == 0


def test_f7_a_stop_for_only_part_of_the_lots_takes_no_mark_back(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=2, limit=2.0, stop=1.5, max_loss=450)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    run(r, 4, every=2)
    assert t.held == 2 and found_in_time(r.oms, t, LIMIT_S)
    shown = r.oms.s._open
    shown[t.stop_broker_id] = dataclasses.replace(shown[t.stop_broker_id], qty=1)
    assert not found_in_time(r.oms, t, LIMIT_S)


def _exit(r: NightRig) -> None:
    r.submit(r.intent("exit", engine=ENGINE, option=True, qty=1, limit=1.9, stop=None, reason="TARGET"))


def test_f7_a_stop_whose_cancel_is_asked_for_a_sell_takes_no_mark_back(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    run(r, 2, every=2)
    assert found_in_time(r.oms, t, LIMIT_S)
    r.b.slow_cancel = True
    _exit(r)
    run(r, 2, every=2)
    assert r.b.resting_stops(OCC) and not sells(r, OCC)  # it still reads as resting: the sell comes next
    assert not found_in_time(r.oms, t, LIMIT_S)


def test_f7_a_sell_that_was_lost_and_can_still_turn_up_takes_no_mark_back(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    run(r, 2, every=2)
    r.b.fail_next_place = "never_arrived"  # the exit's sell
    _exit(r)
    run(r, 160, every=2)
    leg = r.oms.s.ob.legs[t.exit_cids[-1]]
    assert leg.state is S.ABSENT and r.oms.s._open[t.stop_broker_id].remaining == t.held == 1
    assert not found_in_time(r.oms, t, 600.0)  # the stop put back after it, judged on a limit it would meet
    leg.state = S.CANCELED  # proven ended, the same stop does
    assert found_in_time(r.oms, t, 600.0)


def test_f7_a_found_stop_that_ends_right_after_leaves_no_minute_without_a_close(tmp_path: Path) -> None:
    """The closer's try at 60 s sold nothing. Its minute is not the kept trade's: with no stop taken it is closed."""
    r, t = _marked(tmp_path)
    first = _show(r, t)
    run(r, 4, every=2)
    assert _codes(t).count(FOUND) == 1 and t.stop_broker_id == first

    def refuse(req: OrderRequest) -> Any:
        if req.type == "stop":
            raise BrokerRejected(422, "no")
        return plain(req)

    plain = r.b.place
    r.b.place = refuse  # type: ignore[method-assign]
    r.b._cancel_now(r.b.orders[first])
    r.fill_sells_when_sleeping(OCC)
    run(r, 12, every=2)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


def test_f7_the_mark_stays_while_the_order_list_is_unread_after_a_restart(tmp_path: Path) -> None:
    """The stop was found before the restart, the buy's own times came only after it. A sell may be out unrecorded."""
    r, t = _marked(tmp_path)
    r.oms.s._done.pop(r.b.rec(t.entry_cid).id)
    read, listed, out = r.b.get, r.b.orders_since, [True]

    def get(oid: str, **kw: Any) -> Any:
        if out and oid == r.b.rec(t.entry_cid).id:
            raise TransportError("http 503")
        return read(oid, **kw)

    def rows(*a: Any, **kw: Any) -> Any:
        raise TransportError("http 503")

    r.b.get = get  # type: ignore[method-assign,assignment]
    _show(r, t)
    run(r, 4, every=2)
    assert "STOP_FOUND_LATE" in _codes(t) and FOUND not in _codes(t)
    out.clear()
    r.b.orders_since = rows  # type: ignore[method-assign]
    r.restart()
    t = r.oms.trades[t.trade_id]
    run(r, 8, every=2)
    assert t.trade_id in r.oms.unread and FOUND not in _codes(t)
    r.b.orders_since = listed  # type: ignore[method-assign]
    run(r, 20, every=2)
    assert t.trade_id not in r.oms.unread and _codes(t).count(FOUND) == 1 and t.state == "open"
