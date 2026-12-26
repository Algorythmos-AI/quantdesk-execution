"""DB-3: in an outage the stop's cancel is asked, and the gateway does not get to see that it landed.

Nothing may be sent for the lots before the stop is known to have ended, and from the moment it has, they have nothing.
So the question is how soon the gateway knows: the complete view (account, orders, positions) may fail for a minute, and
our own call budget may have nothing left. The clock is simulated; the real budget stands in front of the double."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import TransportError
from unit.test_database_lost import WINDOW_S
from unit.test_database_lost_calls import OCCS, Many

VIEW = ("account", "open_orders", "positions")
WAITS_WITH = {"position": "positions"}  # one wait after a failed read for both (broker/alpaca.py `_read`)


class Unread(Many):
    """`bare`: (from, to), by the clock and not by the outage's age, of every time a trade's lots had neither a stop nor a sell; `fail`: the reads that fail, with
    from when and for how long, and with the adapter's own growing wait after each; `full_from`: from then on other traffic takes every free call of the minute."""

    timeout_s = 1.0  # what a read that fails takes
    fills_stop = False  # the stop fills where its cancel would have landed

    def __init__(self, tmp: Path, lots: tuple[int, ...] = (1,), *, call_s: float = 0.2, land_s: float = 0.0) -> None:
        super().__init__(tmp, lots, call_s=call_s)
        self.land_s = land_s
        self.fail: tuple[tuple[str, ...], float, float] = ((), 0.0, 0.0)
        self.wait: dict[str, tuple[float, float]] = {}  # a read that failed: its last wait, and until when
        self.dead: list[tuple[float, str]] = []  # (age, what) of every read that failed
        self.full_from = float("inf")
        self.bare: dict[int, list[list[float]]] = {i: [] for i in range(len(lots))}
        self._open: set[int] = set()
        self.beside: list[tuple[float, str]] = []  # a sell order sent for lots that another could still sell: never
        for name in ("account", "open_orders", "positions", "position", "get", "place", "cancel"):
            self._watch(name)

    @property
    def age(self) -> float:
        """Seconds since the last good renewal before the outage; it goes on when the store is back."""
        return super().age if self.lost_at is None else self.r.clock().timestamp() - self.lost_at

    def lose(self) -> None:
        super().lose()
        self.lost_at = self.store.good_at

    def _watch(self, name: str) -> None:
        real = getattr(self.r.b, name)

        def call(*a: Any, **k: Any) -> Any:
            if self.age >= self.full_from:
                self.use_up()
            names, start, long = self.fail
            path, now = WAITS_WITH.get(name, name), self.r.clock().timestamp()
            longest = 60.0
            if name == "get":  # each order has a wait of its own, never longer than 2 s for a stop or a sell (C3-P)
                path, longest = f"get {a[0]}", 2.0 if k.get("priority") else 60.0
            step, until = self.wait.get(path, (1.0, 0.0))
            if now < until:
                raise TransportError("BACKING_OFF")
            if WAITS_WITH.get(name, name) in names and start <= self.age < start + long:
                self.dead.append((self.age, name))
                self.r.clock.t += dt.timedelta(seconds=self.timeout_s)
                self.wait[path] = (min(step * 2, 60.0), self.r.clock().timestamp() + min(step * 2, longest))
                self.look()
                raise TransportError("probe")
            self.wait.pop(path, None)
            if name == "place" and a[0].side == "sell":
                self.one_order_a_lot(a[0].symbol, a[0].qty)
            try:
                return real(*a, **k)
            finally:
                self.look()

        setattr(self.r.b, name, call)

    def one_order_a_lot(self, symbol: str, qty: int) -> None:
        """Never a sell or a stop for lots that another order can still sell, whatever the broker would say to it. Kept,
        and looked at after every poll: raised from inside a call it would be one more error that the poll survives."""
        out = sum(x.qty - x.filled for x in self.r.b.orders.values() if x.symbol == symbol and x.side == "sell"
                  and statuses.can_fill(x.status))  # fmt: skip
        if out + qty > self.r.b.held_qty(symbol):
            self.beside.append((self.age, symbol))

    def land(self) -> None:
        if self.fills_stop:
            for _, oid in [x for x in self._landing if x[0] <= self.age]:
                rec = self.r.b.orders[oid]
                if rec.type == "stop" and statuses.can_fill(rec.status):
                    self.r.b.fill(oid, "1.50")
        super().land()

    def look(self) -> None:
        self.land()
        now = self.r.clock().timestamp()
        for i in self.bare:
            naked = self.r.b.held_qty(OCCS[i]) > self.stop_of(i) + sum(x.qty - x.filled for x in self.sells(i))
            if naked and i not in self._open:
                self.bare[i].append([now, now])
                self._open.add(i)
            elif self.bare[i] and i in self._open:
                self.bare[i][-1][1] = now
            if not naked:
                self._open.discard(i)

    def poll(self) -> None:
        super().poll()
        self.look()
        assert self.beside == []

    def longest(self, i: int = 0) -> float:
        return max((b - a for a, b in self.bare[i]), default=0.0)


# ---- the complete view fails -------------------------------------------------------------------------------------
@pytest.mark.parametrize("land_s", [3.0, 5.0, 10.0, 30.0])
@pytest.mark.parametrize("start", [30.0, 47.0, 56.0])
@pytest.mark.parametrize("read", VIEW)
def test_db3_a_stop_that_ended_while_the_view_fails_is_seen_and_put_back(
    tmp_path: Path, read: str, start: float, land_s: float
) -> None:
    s = Unread(tmp_path, land_s=land_s)
    s.fail = ((read,), start, 90.0)
    s.lose()
    s.run(WINDOW_S - 5)
    assert s.longest() <= 6  # one poll, with its failing read, and the calls to the stop
    # with no position to be read the stop is not cancelled in the first place
    assert s.bare[0] or (read == "positions" and not s.sent("cancel", "stop"))
    assert s.under_stops() and s.latched
    assert "DATABASE_LOST_STOP_KEPT_T1" in s.r.pages


def test_db3_a_slow_broker_and_a_view_that_fails_leave_the_lots_bare_for_two_polls_at_most(tmp_path: Path) -> None:
    s = Unread(tmp_path, call_s=2.0, land_s=3.0)
    s.fail = (("positions",), 60.0, 65.0)
    s.lose()
    s.run(WINDOW_S - 5)
    assert s.bare[0] and s.longest() <= 14 and s.under_stops()


@pytest.mark.parametrize("read", VIEW)
def test_db3_the_last_cancel_before_the_cut_off_is_read_although_no_view_comes(tmp_path: Path, read: str) -> None:
    """No full window and no late landing: the first sell did not fill and was taken back, the stop is cancelled again
    for a second one just before the cut-off, and that is when the view fails."""
    s = Unread(tmp_path, call_s=0.3, land_s=1.0)
    s.fail = ((read,), 54.0, 60.0)
    s.lose()
    s.run(WINDOW_S - 5)
    assert s.under_stops() and s.longest() <= 6


@pytest.mark.parametrize("read", VIEW)
def test_db3_a_stop_that_filled_while_the_view_fails_is_booked_and_nothing_is_sold_twice(
    tmp_path: Path, read: str
) -> None:
    s = Unread(tmp_path, land_s=5.0)
    s.fills_stop = True
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.fail = ((read,), s.age, 90.0)
    s.run(WINDOW_S - 5)
    assert s.r.b.held_qty(OCCS[0]) == 0 and s.trades[0].state == "closed" and s.trades[0].exit_reason == "stop"
    assert not s.sent("place")  # neither a sell nor a stop after it


@pytest.mark.parametrize("land_s", [3.0, 10.0])
def test_db3_the_rest_of_a_part_comes_back_whole_while_the_view_fails(tmp_path: Path, land_s: float) -> None:
    s = Unread(tmp_path, (2,), land_s=0.0)
    s.lose()
    s.at = [(12.0, lambda: s.ask("exit", 0, 1)), (44.0, lambda: setattr(s, "land_s", land_s))]
    s.fail = (("positions",), 47.0, 90.0)
    s.run(WINDOW_S - 5)
    assert s.under_stops() and s.longest() <= 6


def test_db3_an_exit_posted_after_the_cut_off_with_the_stops_cancel_still_out_says_it_is_held(tmp_path: Path) -> None:
    s = Unread(tmp_path, land_s=40.0)
    s.lose()
    s.run(72)
    assert s.sent("cancel", "stop") and s.stop_of(0)
    answer = s.ask("exit", 0, 1).detail
    assert answer["flat"] is False and answer["held"] == "EXIT_DEFERRED_DATABASE_LOST"


def test_db3_a_stop_whose_cancel_never_reached_the_broker_is_asked_again_and_the_trade_is_sold(tmp_path: Path) -> None:
    s = Unread(tmp_path)
    real, lost = s.r.b.cancel, list[str]()

    def cancel(oid: str, *, protective: bool = True) -> None:
        if not lost:
            lost.append(oid)
            raise TransportError("probe")
        real(oid, protective=protective)

    s.r.b.cancel = cancel  # type: ignore[method-assign, assignment]
    s.lose()
    s.run(65)
    assert s.sells(0) and s.stop_of(0) == 0


# ---- our own budget has nothing left -----------------------------------------------------------------------------
@pytest.mark.parametrize("call_s", [0.05, 0.2, 0.5])
@pytest.mark.parametrize("land_s", [3.0, 5.0, 10.0, 30.0])
def test_db3_a_stop_that_ended_with_every_window_used_up_is_seen_with_the_trades_own_calls(
    tmp_path: Path, land_s: float, call_s: float
) -> None:
    s = Unread(tmp_path, call_s=call_s, land_s=land_s)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.full_from = 0.0  # from the poll after the cancel on
    s.run(WINDOW_S - 5)
    assert s.under_stops() and s.bare[0]
    assert s.longest() <= max(6.0, land_s)  # its reads come at growing distances: never later than as long again


@pytest.mark.parametrize("land_s", [1.0, 3.0, 5.0, 8.0])
def test_db3_a_sells_cancel_that_lands_late_with_every_window_used_up_is_seen_too(
    tmp_path: Path, land_s: float
) -> None:
    s = Unread(tmp_path)
    s.lose()
    s.poll_until(lambda: bool(s.sells(0)))
    s.full_from, s.land_s = 0.0, land_s
    s.run(WINDOW_S - 5)
    assert s.under_stops() and s.sent("cancel", "limit")
    assert s.longest() <= max(6.0, land_s)


@pytest.mark.parametrize("land_s", [3.0, 5.0])
def test_db3_with_every_window_used_up_a_stop_that_ends_late_is_still_followed_by_the_sell(
    tmp_path: Path, land_s: float
) -> None:
    """No stop rests, so there is none to keep: the read of the position before the stop's cancel is not made."""
    s = Unread(tmp_path, land_s=land_s)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.full_from = 0.0
    s.run(WINDOW_S - 5)
    assert s.sent("place", "limit") and s.under_stops()


def test_db3_the_reads_of_a_stops_cancel_leave_the_call_of_the_new_stop(tmp_path: Path) -> None:
    s = Unread(tmp_path, land_s=60.0)
    s.ask("exit", 0, 1)  # its stop's cancel is out before the store is lost: the least a trade can hold
    s.lose()
    s.poll()
    s.full_from, trade = 0.0, s.trades[0].trade_id
    assert s.r.sender.holding(trade) == 4
    s.run(65)
    assert s.r.sender.holding(trade) == 1


def test_db3_with_every_window_used_up_no_call_is_spent_before_the_stop_is_known_to_have_ended(tmp_path: Path) -> None:
    s = Unread(tmp_path, land_s=8.0)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.full_from, asked = 0.0, s.sent("cancel", "stop")[0]
    s.calls.clear()
    s.run(asked + 8)
    assert [w for _, w, _ in s.calls if w != "get stop"] == []
    assert 1 <= len(s.seen("get stop")) <= 3


# ---- the store comes back ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("land_s", [1.0, 3.0, 5.0])
@pytest.mark.parametrize("after", [0.0, 2.0])
def test_db3_the_store_back_between_a_stops_cancel_and_its_landing_leaves_the_lots_bare_for_two_polls_at_most(
    tmp_path: Path, after: float, land_s: float
) -> None:
    """The close was this rule's own and does not go on. Nobody sells, so the stop is not kept away for that sell."""
    s = Unread(tmp_path, land_s=land_s)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")) and s.age >= s.sent("cancel", "stop")[0] + after)
    s.store.down = False
    s.run_for(40)
    assert s.under_stops() and s.longest() <= 6


def _back_unseen(tmp: Path, read: str, long: float = 60.0, *, land_s: float = 5.0, **kw: Any) -> Unread:
    """The store comes back while a stop's cancel is under way, and from then on `read` fails for `long` seconds."""
    s = Unread(tmp, land_s=land_s, **kw)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.store.down, s.fail = False, ((read,), s.age, long)
    return s


@pytest.mark.parametrize("land_s", [3.0, 5.0, 10.0, 45.0])
@pytest.mark.parametrize("read", VIEW)
def test_db3_a_stop_that_ends_after_the_return_is_followed_although_no_view_comes(
    tmp_path: Path, read: str, land_s: float
) -> None:
    s = _back_unseen(tmp_path, read, land_s=land_s)
    s.run_for(55)
    assert s.bare[0] and s.longest() <= 6 and s.under_stops()
    s.run_for(60)
    assert s.under_stops() and not s.sells(0)


@pytest.mark.parametrize("early", [0.0, 2.0])
@pytest.mark.parametrize("read", VIEW)
def test_db3_a_stop_cancelled_when_the_store_was_back_but_not_yet_asked_is_followed(
    tmp_path: Path, read: str, early: float
) -> None:
    """The store answers again, no renewal has been asked of it since, and the rule's cancel goes out."""
    s = Unread(tmp_path, land_s=5.0)
    real = s.r.b.cancel

    def cancel(oid: str, *, protective: bool = True) -> None:
        if s.store.down:
            s.store.down, s.fail = False, ((read,), s.age + early, 60.0)
        real(oid, protective=protective)

    s.r.b.cancel = cancel  # type: ignore[method-assign, assignment]
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.run_for(55)
    assert not s.store.down and s.bare[0]
    assert s.longest() <= 6 and s.under_stops()


def test_db3_a_stop_that_ends_after_the_return_is_followed_with_the_trades_own_calls(tmp_path: Path) -> None:
    """Every window used up from the return on: not one read of the view goes out either."""
    s = _back_unseen(tmp_path, "account", 0.0)
    s.full_from = 0.0
    s.run_for(60)
    assert s.bare[0] and s.longest() <= 8 and s.under_stops()


@pytest.mark.parametrize("wait", [0.0, 6.0, 20.0, 40.0])
@pytest.mark.parametrize("who", ["kill 3", "exit", "flatten"])
@pytest.mark.parametrize("read", VIEW)
def test_db3_a_close_by_another_hand_right_after_the_return_leaves_no_lot_alone(
    tmp_path: Path, read: str, who: str, wait: float
) -> None:
    """Never two orders for one lot (`one_order_a_lot`), and the stop put back is not taken away and forgotten."""
    s = _back_unseen(tmp_path, read)
    s.run_for(wait)
    if who == "kill 3":
        s.r.kill(3, "options_clone")
    else:
        s.ask(who, 0, 1)
    s.run_for(60)
    assert s.longest() <= 12
    s.sells_fill = True
    s.run_for(80)
    assert s.r.b.held_qty(OCCS[0]) == 0 or (who != "kill 3" and s.under_stops())


@pytest.mark.parametrize("read", VIEW)
def test_db3_a_stop_that_fills_after_the_return_is_booked_although_no_view_comes(tmp_path: Path, read: str) -> None:
    s = _back_unseen(tmp_path, read)
    s.fills_stop = True
    s.run_for(50)
    assert s.r.b.held_qty(OCCS[0]) == 0 and s.trades[0].state == "closed" and s.trades[0].exit_reason == "stop"
    assert not s.sent("place")


@pytest.mark.parametrize("read", VIEW)
def test_db3_a_restart_right_after_the_return_puts_the_stop_back_with_the_first_view(tmp_path: Path, read: str) -> None:
    s = _back_unseen(tmp_path, read, 20.0)
    s.r.restart()
    s.r.sender.confirm_polls = 20
    s.run_for(160)  # the new process has the lease once the old one's row has run out
    assert s.under_stops() and not s.sells(0)


def test_db3_the_follow_up_moves_no_stop_on_an_old_view(tmp_path: Path) -> None:
    """A stop move that waited for the budget needs a view, as on any day: the stop that rests is not cancelled."""
    s = _back_unseen(tmp_path, "positions", 90.0)
    s.run_for(40)
    assert s.under_stops() and not s.r.gw._snapshot_usable()
    t = s.trades[0]
    t.stop_deferred, asked = t.stop_price + Decimal("0.10"), len(s.sent("cancel", "stop"))
    s.run_for(30)
    assert not s.r.gw._snapshot_usable() and len(s.sent("cancel", "stop")) == asked


def test_db3_a_trade_left_bare_for_60_s_after_the_return_is_paged_once(tmp_path: Path) -> None:
    s = _back_unseen(tmp_path, "positions", 200.0)
    s.fail = (("positions", "get"), s.age, 200.0)
    s.run_for(50)
    assert not [p for p in s.r.pages if "DATABASE_LOST_NO_STOP" in p]  # `NO_STOP_ORDER_UNKNOWN` tells it sooner (LO-7)
    s.run_for(50)
    assert s.r.pages.count("DATABASE_LOST_NO_STOP_T1") == 1


def _no_stop(s: Unread) -> list[str]:
    return [p for p in s.r.pages if "DATABASE_LOST_NO_STOP" in p]


def test_db3_a_sell_whose_cancel_is_out_and_cannot_be_read_does_not_silence_the_page(tmp_path: Path) -> None:
    """The lots may have neither a stop nor a sell: only a sell nobody asked away counts as one that works."""
    s = Unread(tmp_path, land_s=5.0)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "limit")))
    s.store.down, s.fail = False, (("positions", "get"), s.age, 200.0)
    s.r.pages.clear()  # the outage may have paged it: nobody knows whether that is still so
    s.run_for(50)
    assert not _no_stop(s)
    s.run_for(40)
    assert s.longest() > 60 and s.r.pages.count("DATABASE_LOST_NO_STOP_T1") == 1


def test_db3_the_page_counts_from_the_last_time_the_trade_became_bare(tmp_path: Path) -> None:
    """Bare for 40 s, then a second outage in which its stop came back: the count begins again."""
    s = _back_unseen(tmp_path, "positions")
    s.fail = (("positions", "get"), s.age, 40.0)
    s.run_for(40)
    assert s.longest() > 30 and not _no_stop(s)
    s.store.down = True
    s.poll_until(s.under_stops)
    cancels = len(s.sent("cancel", "stop"))
    s.poll_until(lambda: len(s.sent("cancel", "stop")) > cancels)
    s.store.down, s.fail = False, (("positions", "get"), s.age, 200.0)
    s.run_for(45)
    assert not _no_stop(s)
    s.run_for(40)
    assert len(_no_stop(s)) >= 1


def test_db3_a_store_that_comes_and_goes_does_not_start_the_count_again(tmp_path: Path) -> None:
    s = _back_unseen(tmp_path, "positions")
    s.fail = (("positions", "get"), s.age, 200.0)
    for _ in range(6):
        s.run_for(12)
        s.store.down = True
        s.poll()
        s.store.down = False
    assert s.longest() > 60 and "DATABASE_LOST_NO_STOP_T1" in s.r.pages


# ---- only the account is unread (FV-1): the orders and the positions are the broker's own, half a minute old at most --
def test_fv1_after_the_return_a_stop_move_goes_on_while_only_the_account_is_unread(tmp_path: Path) -> None:
    """The same move as in a night without the fault: to the level asked, and the lots are bare no longer than there."""
    s = _back_unseen(tmp_path, "account", 90.0)
    s.run_for(40)
    t = s.trades[0]
    t.stop_deferred = level = t.stop_price + Decimal("0.10")
    s.run_for(30)
    assert not s.r.gw._snapshot_usable()
    assert t.stop_price == level and t.stop_deferred is None and s.under_stops() and s.longest() <= 6


def test_fv1_after_the_return_no_trade_stays_bare_while_only_the_account_is_unread(tmp_path: Path) -> None:
    """The cancelled stop cannot be read by its id either: the two lists tell its end, at the next closing read."""
    s = _back_unseen(tmp_path, "account", 200.0)
    s.fail = (("account", "get"), s.age, 200.0)
    s.run_for(100)
    assert s.bare[0] and s.longest() <= 34 and s.under_stops() and not s.sells(0)
    assert not _no_stop(s)


# ---- a restart ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("read", VIEW)
def test_db3_a_restart_between_the_cancel_and_its_landing_puts_the_stop_back_once_the_lease_is_there(
    tmp_path: Path, read: str
) -> None:
    s = Unread(tmp_path, land_s=5.0)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.fail = ((read,), s.age, 20.0)
    s.r.restart()
    s.r.sender.confirm_polls = 20
    s.run(75)
    s.store.down = False
    s.run_for(20)
    assert s.under_stops()
