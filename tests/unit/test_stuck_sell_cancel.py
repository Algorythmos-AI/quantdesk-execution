"""STUCK: a sell whose cancel stays unconfirmed at the broker takes neither the time nor the calls of the other trades.

An ordinary exit that does not fill is cancelled after ten seconds, and its trade waits for the broker to show the
end: up to twenty reads, five seconds. That wait came again at every poll for as long as the broker showed the sell
working, so with one such sell kill 3 did not close the other trades, and a stop one of them lost did not come back. Now
the wait is made once, over two polls when the first one's time runs out. While another trade is open and the broker's
list still shows the sell working after it, a poll reads the sell once at the most and asks the cancel again only when it
is overdue. A trade that is alone keeps the wait it had, and so does a sell that has left the list.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from doubles.night import PatientRig, sells
from doubles.real_reads import RealReads
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.manager import CANCEL_OVERDUE_S
from quantdesk_execution.oms.trades import Trade
from unit.test_close_in_turn import ENGINE, _due, _held, _minutes, _on_the_budget, _sent

NEVER = 1e9
POLL = 2 / 60  # the gateway polls every two seconds


class Stuck:
    """The broker takes the cancel of a sell of `t` and shows the sell working for `lag` seconds more. `asks`: when each
    cancel of such a sell was asked. `lost`: that many of the requests get no answer and never arrive. `refuses`: from
    then on a further cancel of a sell that has one on its way is refused with a 422."""

    refuses = False

    def __init__(self, r: PatientRig, t: Trade, lag: float = NEVER, *, lost: int = 0) -> None:
        self.r, self.asks, self.took = r, [], {}  # type: PatientRig, list[dt.datetime], dict[str, dt.datetime]
        inner, left = r.b.cancel, [lost]

        def cancel(broker_order_id: str, *, protective: bool = True) -> None:
            o = r.b.orders[broker_order_id]
            if o.symbol != t.symbol or o.type != "limit" or o.side != "sell":
                return inner(broker_order_id, protective=protective)
            self.asks.append(r.clock())
            if left[0]:
                left[0] -= 1
                raise TransportError("no answer")
            if self.refuses and broker_order_id in self.took:
                raise BrokerRejected(422, "order is already being cancelled")
            self.took.setdefault(broker_order_id, r.clock())
            r.b.slow_cancel = True
            try:
                return inner(broker_order_id, protective=protective)
            finally:
                r.b.slow_cancel = False

        def lands() -> None:
            if any(i in r.b.pending_cancel and self._age(at) >= lag for i, at in self.took.items()):
                r.b.settle()

        r.b.cancel = cancel  # type: ignore[method-assign]
        r.clock.on_sleep.append(lands)

    def _age(self, at: dt.datetime) -> float:
        return (self.r.clock() - at).total_seconds()


def _exit(r: PatientRig, t: Trade) -> None:
    """The engine's ordinary exit of the whole trade."""
    doc = r.intent("exit", engine=ENGINE, option=True, occ=t.symbol, qty=1, limit=1.95, stop=None, reason="TARGET")
    r.submit(doc)


def _stuck_exit(
    tmp_path: Path, n: int, lag: float = NEVER, *, lost: int = 0
) -> tuple[PatientRig, list[Trade], RealReads, Stuck]:
    """`n` trades at noon; the first one's exit does not fill and its cancel does not land. As it was just asked."""
    r, trades = _held(tmp_path, n, "kill_3")
    net = _on_the_budget(r)
    stuck = Stuck(r, trades[0], lag, lost=lost)
    _exit(r, trades[0])
    while not stuck.asks:
        _minutes(r, POLL)
    return r, trades, net, stuck


def _reads(r: PatientRig, net: RealReads, minutes: float) -> list[int]:
    """The lookups of one order by its id in each poll of the next `minutes`."""
    out, end = [], r.clock() + dt.timedelta(minutes=minutes)
    while r.clock() < end:
        before = len(net.calls)
        _minutes(r, POLL)
        out.append(sum(kind == "id" for _, kind, _ in net.calls[before:]))
    return out


def test_stuck_kill_3_closes_the_other_two_trades_while_one_sell_s_cancel_never_lands(tmp_path: Path) -> None:
    r, trades, _, _ = _stuck_exit(tmp_path, 3)
    _minutes(r, 0.5)
    for t in trades[1:]:
        r.fill_sells_when_sleeping(t.symbol)
    r.kill(3)
    _minutes(r, 0.5)  # 3 s, or up to 24 s when it comes just after the one wait has used the minute's calls
    assert [t.state for t in trades[1:]] == ["closed", "closed"]
    assert [len(sells(r, t.symbol)) for t in trades] == [1, 1, 1]
    assert trades[0].held == 1  # its sell may still fill: no other goes out and no stop beside it
    assert not r.b.resting_stops(trades[0].symbol)


def test_stuck_the_stop_another_trade_lost_comes_back_while_one_sell_s_cancel_never_lands(tmp_path: Path) -> None:
    r, trades, _, _ = _stuck_exit(tmp_path, 2)
    _minutes(r, 1.2)
    other = trades[1].symbol
    for o in r.b.resting_stops(other):  # ended at the broker, by nobody here
        r.b._cancel_now(r.b.orders[o.id])
    _minutes(r, 0.1)
    assert len(r.b.resting_stops(other)) == 1


@pytest.mark.parametrize("how", ["expiry", "session_end", "kill_3"])
def test_stuck_with_no_buyer_the_others_get_their_sells_beside_a_close_that_never_ends(
    tmp_path: Path, how: str
) -> None:
    r, trades = _held(tmp_path, 3, how)
    _on_the_budget(r)
    Stuck(r, trades[0])
    beat = _due(r, how)
    _minutes(r, 7, beat)
    sent = _sent(r, trades)
    assert sent[0] == 1 and min(sent[1:]) >= 4, sent


def test_stuck_a_later_poll_reads_the_sell_once_at_the_most_and_asks_its_cancel_again_when_overdue(
    tmp_path: Path,
) -> None:
    r, trades, net, stuck = _stuck_exit(tmp_path, 2)
    _minutes(r, 0.15)  # the rest of the one wait
    first = len(stuck.asks)
    assert first <= 2
    reads = _reads(r, net, 2 * CANCEL_OVERDUE_S / 60 + 0.5)
    gaps = [(b - a).total_seconds() for a, b in zip(stuck.asks[first - 1 :], stuck.asks[first:], strict=False)]
    assert len(gaps) == 2 and all(CANCEL_OVERDUE_S <= g <= CANCEL_OVERDUE_S + 10 for g in gaps), gaps
    assert sum(n > 1 for n in reads) == 2, reads  # the polls that asked again waited for it
    assert len(sells(r, trades[0].symbol)) == 1


def test_stuck_kill_3_does_not_ask_a_cancel_again_that_the_broker_has(tmp_path: Path) -> None:
    """Kill 3 cancels the exits that work, at every poll: each ask is a call, and begins the wait for the next one."""
    r, _, _, stuck = _stuck_exit(tmp_path, 3)
    _minutes(r, 0.3)
    r.kill(3)
    asked = len(stuck.asks)
    _minutes(r, 1.5)
    assert len(stuck.asks) == asked


def test_stuck_after_a_restart_a_sell_whose_cancel_is_on_its_way_is_not_waited_for_at_every_poll(
    tmp_path: Path,
) -> None:
    """The new process never asked that cancel; the broker shows it on its way and refuses another one."""
    r, trades, net, stuck = _stuck_exit(tmp_path, 2)
    _minutes(r, 0.4)
    (sell,) = stuck.took
    r.b.orders[sell].status, stuck.refuses = "pending_cancel", True
    r.restart()
    trades = [r.oms.trades[t.trade_id] for t in trades]
    _minutes(r, 1.5)
    asked = len(stuck.asks)
    assert max(_reads(r, net, 1)) <= 1 and len(stuck.asks) == asked
    assert trades[0].held == 1 and len(sells(r, trades[0].symbol)) == 1


def _stop_back(tmp_path: Path, n: int, lag: float) -> float:
    """Seconds from the first ask of the cancel to the trade's own stop, back at the broker."""
    r, trades, _, stuck = _stuck_exit(tmp_path / str(n), n, lag)
    while not r.b.resting_stops(trades[0].symbol):
        _minutes(r, POLL)
    return (r.clock() - stuck.asks[0]).total_seconds()


@pytest.mark.parametrize("lag", [0.0, 20.0, 60.0])
def test_guard_stuck_the_trade_has_its_stop_back_as_soon_as_if_it_were_alone(tmp_path: Path, lag: float) -> None:
    assert _stop_back(tmp_path, 2, lag) <= min(_stop_back(tmp_path, 1, lag), lag) + 2  # one poll


def test_guard_stuck_a_trade_alone_keeps_its_wait_and_its_cancel_is_asked_at_every_poll(tmp_path: Path) -> None:
    r, _, net, stuck = _stuck_exit(tmp_path, 1)
    reads = _reads(r, net, 0.3)
    assert max(reads) >= 20 and len(stuck.asks) >= 4, (reads, stuck.asks)


def test_guard_stuck_a_cancel_whose_request_was_lost_is_asked_again_by_the_next_poll(tmp_path: Path) -> None:
    r, trades, _, stuck = _stuck_exit(tmp_path, 2, 0.0, lost=2)
    _minutes(r, 0.4)
    assert len(stuck.asks) >= 3 and len(r.b.resting_stops(trades[0].symbol)) == 1


@pytest.mark.parametrize("n", [1, 2])
def test_guard_stuck_a_poll_without_a_list_of_its_own_looks_the_sell_up(tmp_path: Path, n: int) -> None:
    """The list of open orders gets no answer: for half a minute the polls go on with the last one, which shows the
    sell working after its cancel has landed."""
    r, trades, net, stuck = _stuck_exit(tmp_path, n, 20.0)

    def age() -> float:
        return (r.clock() - stuck.asks[0]).total_seconds()

    while age() < 10:
        _minutes(r, POLL)
    net.dead = lambda kind, key: kind == "open"
    leg = r.oms._working_sell(trades[0])
    assert leg is not None
    while not leg.terminal and age() < 35:
        _minutes(r, POLL)
    assert leg.terminal and age() <= 26


def test_guard_stuck_with_the_lease_store_lost_and_no_time_left_the_cancel_is_asked_at_every_poll(
    tmp_path: Path,
) -> None:
    r, trades = _held(tmp_path, 2, "lost")
    _on_the_budget(r)
    stuck = Stuck(r, trades[0])
    _due(r, "lost")
    while not r.oms.s.outage.late():
        _minutes(r, POLL)
    assert r.oms._working_sell(trades[0]) is not None
    before = len(stuck.asks)
    _minutes(r, 0.25)
    assert len(stuck.asks) - before >= 2
