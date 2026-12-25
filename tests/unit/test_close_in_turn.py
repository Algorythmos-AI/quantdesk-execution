"""TURN: when several trades must be closed and nobody buys, each gets its sells in turn.

One close is about eight broker calls and the gateway may make about 120 a minute, its own reads included: with no buyer
two or three closes a minute. The loops that close many trades (the expiry flatten at 14:45, the session's end, kill 3,
a silent engine, a lost database) took the trades in one fixed order, so the first ones used every call that came free
and the last were never asked. The trade tried longest ago goes first now. The call budget here is the real one, in
front of the broker double.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from quantdesk_core.clock import ET

from doubles.night import ENGINES, Lots, PatientRig, run_until, sells, slow_broker
from doubles.real_reads import RealReads
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
MORNING = dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET)
CLOSERS = ("expiry", "session_end", "kill_3", "silent")
AT = {"expiry": (14, 45), "session_end": (15, 50), "kill_3": (12, 0), "silent": (12, 0), "lost": (12, 0)}
REASON = {"expiry": "EXPIRY_FLAT", "session_end": "SESSION_END", "kill_3": "KILL_3", "silent": "ENGINE_SILENT"}


def _held(tmp_path: Path, n: int, how: str) -> tuple[PatientRig, list[Trade]]:
    """`n` contracts bought in the morning, each under its stop; the clock a minute and a half before `how` is due."""
    r = PatientRig(tmp_path, now=MORNING)
    r.arm()
    trades = []
    for i in range(n):
        r.clock.sleep(1)
        occ = f"ABC{'261222' if how == 'expiry' else '261231'}C000{20 + i}000"
        r.quotes.set(occ, "1.95", "2.05")
        doc = r.intent(engine=ENGINE, option=True, occ=occ, qty=1, limit=2.0, stop=1.5, max_loss=300)
        res = r.submit(doc)
        assert res.status == "accepted", res.codes
        trades.append(r.trade(doc))
        r.b.fill(trades[-1].entry_cid, "2.00")
        r.gw.poll()
    hour, minute = AT[how]
    r.clock.t = MORNING.replace(hour=hour, minute=minute) - dt.timedelta(seconds=90)
    for t in trades:
        r.quotes.set(t.symbol, "1.95", "2.05")
    for e in ENGINES:
        r.gw.heartbeat(e)
    return r, trades


def _on_the_budget(r: PatientRig) -> RealReads:
    net = RealReads(r)
    net.budget.set_floor(protective_floor(4))
    return net


def _due(r: PatientRig, how: str) -> tuple[str, ...]:
    """A minute and a half of ordinary polls, then what closes the trades begins. The engines that still beat."""
    hour, minute = AT[how]
    run_until(r, MORNING.replace(hour=hour, minute=minute) - dt.timedelta(seconds=3), every=2)
    if how == "kill_3":
        r.kill(3)
    if how == "lost":
        r.lease_store.down = True
    if how != "silent":
        return ENGINES
    run_until(r, r.clock() + dt.timedelta(seconds=595), every=2, beat=("gap_hunter",))
    return ("gap_hunter",)


def _minutes(r: PatientRig, n: float, beat: tuple[str, ...] = ENGINES) -> None:
    run_until(r, r.clock() + dt.timedelta(minutes=n), every=2, beat=beat)


def _sent(r: PatientRig, trades: list[Trade]) -> list[int]:
    return [len(sells(r, t.symbol)) for t in trades]


def _order(r: PatientRig, trades: list[Trade]) -> list[int]:
    """The numbers of the trades whose sells went out, in the order they did."""
    number = {t.symbol: i for i, t in enumerate(trades, 1)}
    return [number[x.symbol] for x in r.b.orders.values() if x.side == "sell" and x.type == "limit"]


@pytest.mark.parametrize("n", [3, 4])
@pytest.mark.parametrize("how", CLOSERS)
def test_turn_with_no_buyer_every_trade_gets_its_sells(tmp_path: Path, how: str, n: int) -> None:
    r, trades = _held(tmp_path, n, how)
    _on_the_budget(r)
    beat = _due(r, how)
    lots = Lots(r)
    _minutes(r, 7, beat)
    sent = _sent(r, trades)
    assert min(sent) >= 3 and max(sent) - min(sent) <= 1, sent
    assert all(t.exit_reason == REASON[how] for t in trades)
    # a stop is cancelled only for a sell whose calls are held: each ended stop is followed by its sell, but for one
    # whose end no read could show in time (it goes back, `EXIT_DEFERRED_STOP_UNCONFIRMED`), and no sell is refused
    for t, sold in zip(trades, sent, strict=True):
        notes = [x[1] for x in t.notes]
        ended = [x for x in r.b.orders.values() if x.symbol == t.symbol and (x.type, x.status) == ("stop", "canceled")]
        assert 0 <= len(ended) - sold <= notes.count("EXIT_DEFERRED_STOP_UNCONFIRMED")
        assert "EXIT_REFUSED_BY_BROKER" not in notes
    # the wait is for a read that shows the end of a sell taken back
    assert not lots.oversold and max(lots.bare.values(), default=0.0) <= 10.0


def test_turn_in_a_second_outage_of_the_database_the_trade_not_tried_in_the_first_goes_first(tmp_path: Path) -> None:
    """The minute in which a lost database lets anything be sold has calls for two or three closes, whatever the order."""
    r, trades = _held(tmp_path, 4, "lost")
    _on_the_budget(r)
    _due(r, "lost")
    _minutes(r, 1.6)
    first = _sent(r, trades)
    assert first == [1, 1, 0, 0]
    r.lease_store.down = False
    _minutes(r, 2)
    r.lease_store.down = True
    _minutes(r, 1.6)
    assert _order(r, trades)[2] == 4  # the first two were sold for, the third's stop was cancelled and put back


def test_turn_a_try_held_back_for_want_of_calls_is_no_try(tmp_path: Path) -> None:
    r, trades = _held(tmp_path, 3, "kill_3")
    net = _on_the_budget(r)
    first, second, third = trades
    positions, open_orders = {p.symbol: p for p in r.b.positions()}, r.b.open_orders()
    r.oms.deadline = r.clock()  # no wait for a fill

    def close(t: Trade) -> None:
        r.oms.flatten_isolated(t, "KILL_3", positions, open_orders)

    close(first)
    assert len(sells(r, first.symbol)) == 1 and r.oms.in_turn(trades) == [second, third, first]
    while net.budget.room(1):  # no call left
        net.budget.take("protect")
    for t in (second, third):
        close(t)
        assert t.notes[-1][1] == "EXIT_DEFERRED_BUDGET" and len(r.b.resting_stops(t.symbol)) == 1
    assert r.oms.in_turn(trades) == [second, third, first]  # neither was tried: the second is still the next


def test_turn_a_trade_whose_stop_s_cancel_is_out_keeps_its_turn_until_that_is_paged(tmp_path: Path) -> None:
    """Its cancel lands later than one poll waits. The next poll goes on with it first: its lots would wait without a
    stop. One whose cancel is paged as too long out has had its turn, or it would stand before the others for good."""
    r, trades = _held(tmp_path, 3, "kill_3")
    asked = slow_broker(r, read=0.0, cancel=600.0)  # and no call budget: every try gets as far as the cancel
    _due(r, "kill_3")
    while not asked:
        _minutes(r, 0.01)
    first = trades[0]
    assert first.stop_broker_id == asked[0][1] and not sells(r, first.symbol)

    def tried() -> list[Trade]:
        """The turns after one more try of the first trade alone."""
        r.oms.flatten_isolated(first, "KILL_3", {p.symbol: p for p in r.b.positions()}, r.b.open_orders())
        assert first.notes[-1][1] == "EXIT_DEFERRED_STOP_UNCONFIRMED"
        return r.oms.in_turn(trades)

    assert not first.exit_wait_paged and tried() == trades
    while not first.exit_wait_paged:
        _minutes(r, 0.05)
    assert tried()[-1] is first


@pytest.mark.parametrize("how", CLOSERS)
def test_guard_turn_trades_whose_sells_fill_are_closed_in_their_order_with_one_sell_each(
    tmp_path: Path, how: str
) -> None:
    r, trades = _held(tmp_path, 4, how)
    _on_the_budget(r)
    for t in trades:
        r.fill_sells_when_sleeping(t.symbol)
    beat = _due(r, how)
    _minutes(r, 3, beat)
    assert _order(r, trades) == [1, 2, 3, 4] and all(t.state == "closed" for t in trades)


def test_turn_a_restart_begins_the_turns_again_and_no_trade_is_left_out(tmp_path: Path) -> None:
    """The turn is in memory only. A new process begins with the first trade once more; from there on it is as before."""
    r, trades = _held(tmp_path, 4, "expiry")
    _on_the_budget(r)
    _due(r, "expiry")
    _minutes(r, 1.5)
    before = _sent(r, trades)
    assert min(before) >= 1
    r.restart()
    trades = [r.oms.trades[t.trade_id] for t in trades]
    assert r.oms.in_turn(trades) == trades
    _minutes(r, 5)
    after = [b - a for a, b in zip(before, _sent(r, trades), strict=True)]
    assert min(after) >= 2 and max(after) - min(after) <= 1, (before, after)
