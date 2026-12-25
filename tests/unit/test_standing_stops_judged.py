"""S-3 and S-4: what the standing stops judge, and when.

S-3  The first-fill closer goes on with a trade whose own sell it could not see cancelled in time. That trade is left
     `exiting` with its stop put back; the closer's next try comes as for any other trade, never beside a sell that
     still works, and after a restart too.
S-4a A position the poll itself closes is not held past the close: `held_past_close` is judged on what is still held
     once the poll's own closes have run.
S-4c `sell_refused` counts what the broker refused. A sell this gateway's own call budget turned away was never asked
     of the broker: it neither counts nor ends the count.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.night import NightRig, disarm_codes, latched, nothing_latched, option_trade, run, sells, working_sells
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected, RateLimited
from quantdesk_execution.oms.manager import GIVE_UP_EVERY, OmsConfig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
KIND = "sell_refused"


# ---- S-3 --------------------------------------------------------------------------------------------------------
def _closers_sell_cancel_unconfirmed(tmp_path: Path) -> tuple[NightRig, Trade]:
    """The manager's own timings. A contract's first stop is late, the closer sells, nobody takes it, and the broker
    takes 75 s to end the sell it was asked to cancel."""
    r = NightRig(tmp_path, cfg=OmsConfig())
    r.arm()
    r.quotes.set(OCC, "0.88", "0.92")
    doc = r.intent(engine=ENGINE, option=True, qty=2, limit=0.9, stop=0.5, max_loss=200)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "0.90")
    run(r, 65, every=65)  # the first poll to see the fill comes 65 s after it: the stop is late
    r.b.slow_cancel = True
    for _ in range(15):
        run(r, 5)
        assert len(sells(r, OCC)) == 1 and not r.b.resting_stops(OCC)  # one sell, working: nothing beside it
    r.b.slow_cancel = False
    r.b.settle()
    assert t.state == "exiting" and t.held == 2 and not working_sells(r, OCC)
    return r, t


@pytest.mark.parametrize("restart", [False, True])
def test_s3_the_closer_goes_on_with_a_late_trade_left_exiting(tmp_path: Path, restart: bool) -> None:
    r, t = _closers_sell_cancel_unconfirmed(tmp_path)
    if restart:
        r.restart()
        t = r.oms.trades[t.trade_id]
    most, noted = [0], len(t.notes)

    def watch() -> None:
        working = working_sells(r, OCC)
        most[0] = max(most[0], len(working))
        assert not (working and r.b.resting_stops(OCC))  # never a sell beside the stop

    r.clock.on_sleep.append(watch)
    back: list[int] = []  # the lots of each stop put back
    r.b.on_place.append(lambda req: back.append(req.qty) if req.type == "stop" else None)
    r.fill_sells_when_sleeping(OCC)
    run(r, 5)  # the poll that sees the sell ended puts the stop back first
    assert any(n[1:2] == ["PROTECTED"] for n in t.notes[noted:])
    assert back[:1] == [2]  # for every lot; the closer, whose minute is over, may cancel it at this same poll
    run(r, GIVE_UP_EVERY.total_seconds() + 15)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0
    assert len(sells(r, OCC)) == 2 and most[0] == 1


def test_guard_s3_while_a_late_trades_sell_works_the_closer_sends_no_other(tmp_path: Path) -> None:
    r = NightRig(tmp_path, cfg=OmsConfig())
    r.arm()
    t = option_trade(r, engine=ENGINE)
    r.gw.oms.note(t, "STOP_NOT_CONFIRMED_IN_TIME")
    r.submit(r.intent("exit", engine=ENGINE, option=True, qty=1, limit=1.9, stop=None, reason="TARGET"))
    assert len(working_sells(r, OCC)) == 1  # the engine's own sell, still working
    r.b.slow_cancel = True  # and its cancel will not be seen to land
    for _ in range(20):
        run(r, 5)
        assert t.state == "exiting" and len(working_sells(r, OCC)) == 1 and len(sells(r, OCC)) == 1
        assert not t.give_up_at and "PROTECT_FAILED_CLOSING" not in r.pages  # the closer did not step in
        assert sum(x.qty - x.filled for x in r.b.working(OCC)) <= r.b.held_qty(OCC)


# ---- S-4a -------------------------------------------------------------------------------------------------------
def _found_shut_at_noon(r: NightRig) -> None:
    """The broker's clock answers `shut` in the middle of the session, twice: the protective close is now."""
    r.clock.t = dt.datetime(2026, 12, 1, 12, 0, tzinfo=ET)
    r.b.clock_reply = (
        False,
        dt.datetime(2026, 12, 2, 9, 30, tzinfo=ET),
        dt.datetime(2026, 12, 2, 16, 0, tzinfo=ET),
    )
    run(r, 1, every=1)
    run(r, 31, every=31)
    run(r, 31, every=31)
    run(r, 15)
    close = r.gw._close_at()
    assert close is not None and r.clock() > close


def test_s4_a_trade_the_poll_itself_closes_at_an_early_close_is_not_held_past_it(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before = disarm_codes(r)
    r.fill_sells_when_sleeping(OCC)
    _found_shut_at_noon(r)
    assert t.state == "closed" and t.exit_reason == "SESSION_END" and r.b.held_qty(OCC) == 0
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()


def test_guard_s4_a_trade_the_poll_could_not_close_at_an_early_close_is_held_past_it(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    _found_shut_at_noon(r)  # nobody takes the flatten's sells
    assert t.held == 1 and latched(r, "held_past_close") and not r.gw.armed()


# ---- S-4c -------------------------------------------------------------------------------------------------------
LOCAL, BROKER = RateLimited("local budget"), BrokerRejected(403, "no")


def _refusals(tmp_path: Path) -> tuple[NightRig, Trade, list[Exception | None]]:
    """One contract under its stop. Every limit or market sell is refused with the last error of the returned list,
    or taken when that is None (and nobody fills it)."""
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    real, errors = r.b.place, list[Exception | None]()

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in ("limit", "market") and errors[-1] is not None:
            raise errors[-1]
        return real(req)

    r.b.place = place  # type: ignore[method-assign]
    return r, t, errors


def _ask(r: NightRig, n: int) -> None:
    r.submit(r.intent("exit", engine=ENGINE, option=True, qty=1, limit=1.9 - n / 100, stop=None, reason=f"X{n}"))
    run(r, 5)


def test_s4_sells_the_gateways_own_budget_turned_away_do_not_trip_sell_refused(tmp_path: Path) -> None:
    r, t, errors = _refusals(tmp_path)
    before = disarm_codes(r)
    errors.append(LOCAL)
    for n in range(3):
        _ask(r, n)
    assert t.sell_refusals == 3 and t.sell_blocked  # the block, and its page, are as before
    assert r.pages.count("SELL_REFUSED_REPEATEDLY") == 1
    run(r, 60)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()


@pytest.mark.parametrize("restart", [False, True])
def test_s4_a_sell_the_budget_turned_away_between_the_brokers_refusals_neither_counts_nor_ends_the_count(
    tmp_path: Path, restart: bool
) -> None:
    r, t, errors = _refusals(tmp_path)
    for n, e in enumerate((BROKER, LOCAL, BROKER)):
        errors.append(e)
        _ask(r, n)
    assert t.sell_blocked and not latched(r, KIND)  # two of the three were the broker's
    if restart:
        r.restart()
        run(r, 5)
        assert not latched(r, KIND)
    r.kill(3)  # a blocked trade's flatten still tries, one collared sell each 30 s
    before = r.oms.trades[t.trade_id].sell_refusals
    run(r, 40)
    assert r.oms.trades[t.trade_id].sell_refusals == before + 1  # one more try: the broker's third refusal
    assert latched(r, KIND) and r.pages.count("LATCH_SELL_REFUSED") == 1


def test_guard_s4_a_sell_the_broker_takes_ends_the_count(tmp_path: Path) -> None:
    r, t, errors = _refusals(tmp_path)
    for n, e in enumerate((BROKER, BROKER, None, BROKER, BROKER)):
        errors.append(e)
        _ask(r, n)
    assert t.held == 1 and len(sells(r, OCC)) == 1 and nothing_latched(r) and r.gw.armed()
