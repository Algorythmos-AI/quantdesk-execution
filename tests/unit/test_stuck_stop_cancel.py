"""STUCKSTOP: a stop whose cancel the broker never carries out takes neither the time nor the calls of the other trades.

Nothing is sold before the trade's own stop is confirmed ended, so a close waits for the end of its stop: twenty reads,
at every poll, after two reads of the position. With one such stop kill 3 left the other trades open. Now the wait is
made in full once. While another trade is open and the broker's list still shows the stop working after it, a poll looks
at the stop once and leaves its cancel alone until that is overdue. What was true stays true: no sell before the end, a
trade that is alone waits as it did, and a stop that rests after all is the trade's stop again.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from quantdesk_core.kill import KillFiles

from doubles.night import ENGINES, PatientRig, sells
from doubles.real_reads import RealReads
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.oms.manager import CANCEL_OVERDUE_S
from quantdesk_execution.oms.trades import Trade
from unit.test_close_in_turn import _due, _held, _minutes, _on_the_budget

NEVER = 1e9
POLL = 2 / 60  # the gateway polls every two seconds


class StuckStop:
    """The broker takes the cancel of the stop of each of `trades` and carries it out `lag` seconds later. `again`: it
    refuses each further cancel with a 422. `shown`: the status it shows meanwhile. `asks`: when each was asked."""

    def __init__(
        self, r: PatientRig, trades: list[Trade], lag: float = NEVER, *, again: bool = False, shown: str = "new"
    ) -> None:
        self.asks: list[dt.datetime] = []
        self.ids = {t.stop_broker_id for t in trades}
        took: dict[str, dt.datetime] = {}
        inner = r.b.cancel

        def cancel(broker_order_id: str, *, protective: bool = True) -> None:
            i = broker_order_id
            if i not in self.ids:
                return inner(i, protective=protective)
            self.asks.append(r.clock())
            if again and i in took:
                raise BrokerRejected(422, "order is already being cancelled")
            took.setdefault(i, r.clock())
            r.b.orders[i].status = shown
            return None

        def lands() -> None:
            for i, at in took.items():
                if (r.clock() - at).total_seconds() >= lag:
                    r.b._cancel_now(r.b.orders[i])

        r.b.cancel = cancel  # type: ignore[method-assign]
        r.clock.on_sleep.append(lands)


def _night(
    tmp_path: Path,
    n: int,
    which: tuple[int, ...],
    how: str = "kill_3",
    lag: float = NEVER,
    *,
    buyer: bool = True,
    again: bool = False,
    shown: str = "new",
) -> tuple[PatientRig, list[Trade], RealReads, StuckStop]:
    """`n` trades, the stops of `which` stuck, and the close of them all has just begun. The others find a buyer."""
    r, trades = _held(tmp_path, n, how)
    net = _on_the_budget(r)
    stuck = StuckStop(r, [trades[i] for i in which], lag, again=again, shown=shown)
    for i, t in enumerate(trades):
        if buyer and i not in which:
            r.fill_sells_when_sleeping(t.symbol)
    _due(r, how)
    while not stuck.asks:
        _minutes(r, POLL)
    return r, trades, net, stuck


@pytest.mark.parametrize("how", ["kill_3", "expiry"])
def test_stuckstop_the_other_trade_is_closed_beside_a_stop_that_never_ends(tmp_path: Path, how: str) -> None:
    r, trades, _, _ = _night(tmp_path, 2, (0,), how)
    _minutes(r, 50 / 60)  # the one wait took most of the calls of its minute; with a wait at every poll about 70 s
    assert trades[1].state == "closed"
    assert trades[0].held == 1 and not sells(r, trades[0].symbol)


@pytest.mark.parametrize("how", ["kill_3", "expiry"])
def test_guard_stuckstop_the_trade_before_it_in_the_order_is_closed_at_once(tmp_path: Path, how: str) -> None:
    r, trades, _, _ = _night(tmp_path, 2, (1,), how)
    _minutes(r, 0.25)
    assert trades[0].state == "closed"
    assert trades[1].held == 1 and not sells(r, trades[1].symbol)


@pytest.mark.parametrize("how", ["kill_3", "expiry"])
def test_stuckstop_the_third_trade_is_closed_beside_two_stops_that_never_end(tmp_path: Path, how: str) -> None:
    r, trades, _, _ = _night(tmp_path, 3, (0, 1), how)
    _minutes(r, 66 / 60)
    assert trades[2].state == "closed"
    assert not sells(r, trades[0].symbol) and not sells(r, trades[1].symbol)


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("how", ["kill_3", "expiry"])
def test_stuckstop_the_cancel_is_not_asked_again_before_it_is_overdue_nor_the_position_read(
    tmp_path: Path, how: str, again: bool
) -> None:
    """Also when the broker refuses a second cancel because the first is on its way."""
    r, trades, _, stuck = _night(tmp_path, 2, (0,), how, buyer=False, again=again)
    _minutes(r, 0.2)  # the rest of the one wait
    first, looked, inner = len(stuck.asks), list[str](), r.b.position

    def position(symbol: str) -> object:
        looked.append(symbol)
        return inner(symbol)

    r.b.position = position  # type: ignore[method-assign,assignment]
    _minutes(r, 2)
    assert first <= 2 and len(stuck.asks) == first and trades[0].symbol not in looked
    assert len(sells(r, trades[1].symbol)) >= 2  # the other trade has its sells
    _minutes(r, CANCEL_OVERDUE_S / 60)
    assert len(stuck.asks) > first and not sells(r, trades[0].symbol)


def test_stuckstop_after_a_restart_a_cancel_that_is_on_its_way_is_not_asked_at_every_poll(tmp_path: Path) -> None:
    """The new process never asked it; the broker shows it on its way and refuses another one."""
    r, trades, _, stuck = _night(tmp_path, 2, (0,), buyer=False, again=True, shown="pending_cancel")
    _minutes(r, 0.5)
    r.restart()
    trades = [r.oms.trades[t.trade_id] for t in trades]
    _minutes(r, 0.5)
    asked, before = len(stuck.asks), len(sells(r, trades[1].symbol))
    _minutes(r, 2)
    assert len(stuck.asks) == asked and not sells(r, trades[0].symbol)
    assert len(sells(r, trades[1].symbol)) - before >= 2
    for i in stuck.ids:
        r.b.orders[i].status = "new"  # the broker took that cancel back: the next one is asked
    _minutes(r, 1.5)
    assert len(stuck.asks) > asked


def test_guard_stuckstop_after_a_restart_the_wait_is_made_again_and_the_other_trade_is_closed(tmp_path: Path) -> None:
    r, trades, _, stuck = _night(tmp_path, 2, (0,), buyer=False)
    _minutes(r, 0.5)
    asked = len(stuck.asks)
    r.restart()
    trades = [r.oms.trades[t.trade_id] for t in trades]
    r.fill_sells_when_sleeping(trades[1].symbol)
    _minutes(r, 2)
    assert len(stuck.asks) > asked and trades[1].state == "closed" and not sells(r, trades[0].symbol)


@pytest.mark.parametrize("n", [1, 2])
def test_guard_stuckstop_a_stop_that_fills_during_the_wait_closes_its_trade_and_nothing_is_sold(
    tmp_path: Path, n: int
) -> None:
    r, trades, _, _ = _night(tmp_path, n, (0,), buyer=False)
    _minutes(r, 0.4)
    r.b.fill(r.b.orders[trades[0].stop_broker_id].cid, "1.45")
    _minutes(r, 0.6)
    assert trades[0].state == "closed" and trades[0].held == 0 and not sells(r, trades[0].symbol)


@pytest.mark.parametrize("n", [1, 2, 3])
@pytest.mark.parametrize("lag", [3.0, 40.0])
def test_guard_stuckstop_a_cancel_that_lands_late_is_followed_by_one_sell_and_none_before_it(
    tmp_path: Path, n: int, lag: float
) -> None:
    r, trades, _, stuck = _night(tmp_path, n, (0,), lag=lag)
    first, (stop_id,) = trades[0], stuck.ids
    stop = r.b.orders[stop_id]
    r.fill_sells_when_sleeping(first.symbol)
    while not sells(r, first.symbol):
        assert (r.clock() - stuck.asks[0]).total_seconds() < lag + 62
        before = stop.status
        _minutes(r, POLL)
        assert not sells(r, first.symbol) or before == "canceled" or stop.status == "canceled"
    _minutes(r, 0.5)
    assert first.state == "closed" and len(sells(r, first.symbol)) == 1


@pytest.mark.parametrize("n", [1, 2])
def test_guard_stuckstop_a_stop_that_rests_after_all_is_the_trade_s_stop_again(tmp_path: Path, n: int) -> None:
    """Its close is called off while the cancel is out, and that never lands: overdue, it counts as lost."""
    r, trades, _, _ = _night(tmp_path, n, (0,), buyer=False)
    first, stop = trades[0], trades[0].stop_broker_id
    _minutes(r, 0.5)
    KillFiles(r.control, r.engines[0], engines=r.engines).clear("root", "owner", "TEST", r.clock())
    _minutes(r, CANCEL_OVERDUE_S / 60 + 0.5, ENGINES)
    assert "STOP_CANCEL_NOT_LANDED" in [x[1] for x in first.notes]
    assert first.stop_broker_id == stop and not r.oms._cancel_asked(stop)
    assert stop not in r.oms.s.cancel_taken  # the next close asks its cancel and waits for it anew
    assert "PROTECT_MISSING" not in r.pages and len(r.b.resting_stops(first.symbol)) == 1


def test_stuckstop_a_close_waits_for_a_stop_that_is_no_longer_the_trade_s_own(tmp_path: Path) -> None:
    """The trade's own stop has ended and another one of its stops is the stuck one: the close waits for that one, and
    the wait is known by it."""
    r, trades, _, _ = _night(tmp_path, 2, (0,), buyer=False)
    first, extra = trades[0], r.oms.s.ob.legs[trades[0].stop_cid]
    _minutes(r, 0.4)
    first.stop_broker_id = first.stop_cid = first.exit_hold_stop = first.exit_hold_until = ""
    assert (
        r.oms._exit(
            first,
            1,
            None,
            "KILL_3",
            r.gw.positions,
            r.gw.open_orders,
            kind="flatten",
            market=False,
            requester=None,
            halt_unknown_ok=False,
        )
        is False
    )
    assert first.exit_hold_stop == extra.cid and first.exit_hold_until and not sells(r, first.symbol)


@pytest.mark.parametrize("n", [1, 2])
def test_stuckstop_whoever_ends_the_stops_waits_for_a_stuck_one_only_when_the_trade_is_alone(
    tmp_path: Path, n: int
) -> None:
    """The watch of a stop-limit and a stop too many end stops too, not only a close."""
    r, trades, net, stuck = _night(tmp_path, n, (0,), buyer=False)
    first = trades[0]
    _minutes(r, 0.4)
    r.clock.sleep(61)  # the calls of the last minute are free again
    r.gw.poll()
    r.clock.sleep(61)
    r.oms.deadline = r.clock() + dt.timedelta(seconds=5)  # what a poll has
    before, asked = len(net.calls), len(stuck.asks)
    assert r.oms._end_stops(first, [first.stop_broker_id]) is False
    looks = sum(k == "id" for _, k, _ in net.calls[before:])
    if n == 1:
        assert looks > 15 and len(stuck.asks) == asked + 1
    else:
        assert looks <= 1 and len(stuck.asks) == asked


def test_stuckstop_a_poll_without_a_list_of_its_own_looks_the_stop_up(tmp_path: Path) -> None:
    """The lists of open orders fail from some time after the ask on: one lookup a poll learns the stop's end."""
    r, trades, net, stuck = _night(tmp_path, 2, (0,), lag=20.0, buyer=False)
    (stop,) = stuck.ids

    def age() -> float:
        return (r.clock() - stuck.asks[0]).total_seconds()

    while age() < 10:
        _minutes(r, POLL)
    assert r.oms.s.cancel_stuck(stop)
    net.dead = lambda kind, key: kind == "open"
    while trades[0].stop_broker_id == stop and age() < 45:
        _minutes(r, POLL)
    assert trades[0].stop_broker_id != stop and age() <= 40


def test_guard_stuckstop_a_trade_alone_waits_at_every_poll(tmp_path: Path) -> None:
    r, _, net, stuck = _night(tmp_path, 1, (0,))
    before = len(net.calls)
    _minutes(r, 0.3)
    assert len(stuck.asks) >= 3 and sum(k == "id" for _, k, _ in net.calls[before:]) >= 15
