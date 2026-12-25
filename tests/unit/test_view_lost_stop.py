"""DB-3, the store there all the time: a close has cancelled its stop, and the view of the account stops coming.

Once the last view is too old (30 s) the poll leaves every trade alone. A stop that this gateway asked away is then read
by its id, and one rests again once it has ended; the close goes on by itself when the view is back."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.gateway import SNAPSHOT_MAX_AGE_S
from unit.test_database_lost_calls import OCCS
from unit.test_database_lost_unread_stop import VIEW, Unread

LONGEST_S = SNAPSHOT_MAX_AGE_S + 6  # the last view counts for 30 s, then one poll


def begin(tmp: Path, who: str, lots: int = 1, *, land_s: float = 3.0) -> Unread:
    """`who` closes the trade; the scene stops where the cancel of its stop has just gone out."""
    s = Unread(tmp, (lots,), land_s=land_s)
    if who == "close":
        t = s.r.clock.t
        s.r.clock.t = t + (dt.datetime.combine(t.date(), dt.time(20, 49, 50), t.tzinfo) - t)  # 15:49:50 in New York
    s.r.beat()
    s.r.gw.poll()
    s.lost_at = s.r.clock().timestamp()
    if who == "kill 3":
        s.r.kill(3, "options_clone")
    elif who == "exit":
        s.ask("exit", 0, lots)
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    return s


@pytest.mark.parametrize("long", [40.0, 100.0, 300.0])
@pytest.mark.parametrize("who", ["kill 3", "close", "exit"])
@pytest.mark.parametrize("read", VIEW)
def test_db3_the_stop_of_a_close_goes_back_when_the_view_stays_away(
    tmp_path: Path, read: str, who: str, long: float
) -> None:
    s = begin(tmp_path, who, land_s=40.0)  # it ends when the last view no longer counts
    s.fail = ((read,), s.age, long)
    stops = len(s.sent("place", "stop"))
    s.run_for(long - 5)
    assert s.longest() <= LONGEST_S
    if long > 40:
        assert s.bare[0] and s.under_stops() and len(s.sent("place", "stop")) == stops + 1
        assert max(s.sent("cancel", "stop")) < max(s.sent("place", "stop"))  # not taken away again without a view
    s.sells_fill, s.land_s = True, 1.0
    s.run_for(120)
    assert s.r.b.held_qty(OCCS[0]) == 0 or (who == "exit" and s.under_stops())  # the engine asks its exit again


@pytest.mark.parametrize("read", VIEW)
def test_db3_a_stop_that_filled_unseen_is_booked_and_nothing_is_sent(tmp_path: Path, read: str) -> None:
    s = begin(tmp_path, "kill 3", land_s=40.0)
    s.fills_stop, s.fail = True, ((read,), s.age, 300.0)
    sent = len(s.sent("place"))
    s.run_for(60)
    assert s.r.b.held_qty(OCCS[0]) == 0 and s.trades[0].state == "closed" and s.trades[0].exit_reason == "stop"
    assert len(s.sent("place")) == sent


def selling(tmp: Path, who: str, lots: int, what: str) -> Unread:
    """`who`'s sell rests and does not fill; the scene stops where it (`place`) or its cancel (`cancel`) went out."""
    s = begin(tmp, who, lots, land_s=1.0)
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    s.land_s = 40.0
    if what == "cancel":
        s.poll_until(lambda: bool(s.sent("cancel", "limit")))
    return s


@pytest.mark.parametrize("filled", [0, 1, 2])
@pytest.mark.parametrize("who", ["kill 3", "exit"])
@pytest.mark.parametrize("read", VIEW)
def test_db3_a_sell_asked_away_is_followed_to_its_end_and_the_stop_is_for_what_is_left(
    tmp_path: Path, read: str, who: str, filled: int
) -> None:
    s = selling(tmp_path, who, 2, "cancel")
    s.fail = ((read,), s.age, 300.0)
    sells = len(s.sent("place", "limit"))
    s.run_for(20)
    assert s.sells(0)  # still out: no stop beside it (`one_order_a_lot`)
    if filled:
        s.r.b.fill(s.sells(0)[0].id, "1.90", qty=filled)
    s.run_for(60)
    assert s.longest() <= LONGEST_S and s.under_stops() and s.r.b.held_qty(OCCS[0]) == 2 - filled
    assert (s.trades[0].state == "closed") == (filled == 2) and s.trades[0].held == 2 - filled
    assert len(s.sent("place", "limit")) == sells


def test_db3_a_sell_that_nobody_asked_away_is_left_to_work_without_a_view(tmp_path: Path) -> None:
    s = selling(tmp_path, "kill 3", 1, "place")
    s.fail = (("account",), s.age, 300.0)
    s.r.gw._view_at -= SNAPSHOT_MAX_AGE_S  # type: ignore[operator]
    cancels = len(s.sent("cancel", "limit"))
    s.run_for(60)
    assert s.sells(0) and len(s.sent("cancel", "limit")) == cancels


def test_db3_a_stop_the_broker_refuses_starts_no_sell_without_a_view(tmp_path: Path) -> None:
    s = begin(tmp_path, "kill 3", land_s=40.0)
    s.fail, sells = (("account",), s.age, 100.0), len(s.sent("place", "limit"))
    real = s.r.b.place

    def place(req: Any, **k: Any) -> Any:
        if req.type == "stop":
            raise BrokerRejected(422, "refused")
        return real(req, **k)

    s.r.b.place = place  # type: ignore[method-assign]
    s.run_for(95)
    assert s.trades[0].protect_given_up and len(s.sent("place", "limit")) == sells
    s.sells_fill, s.land_s = True, 1.0
    s.run_for(90)
    assert s.r.b.held_qty(OCCS[0]) == 0  # the ordinary close, with the view


def test_db3_the_stop_goes_back_with_the_trades_own_calls(tmp_path: Path) -> None:
    """Other traffic has every window full, so no read of the view goes out for that reason alone. The trade then has
    one read of its own: a cancel that lands after it is seen with the next free call only."""
    s = begin(tmp_path, "kill 3", land_s=10.0)
    s.full_from = s.age
    s.run_for(100)
    assert s.bare[0] and s.longest() <= LONGEST_S and s.under_stops()


@pytest.mark.parametrize("read", VIEW)
def test_db3_a_view_that_comes_and_goes_costs_one_stop_a_turn(tmp_path: Path, read: str) -> None:
    s = begin(tmp_path, "kill 3", land_s=3.0)
    for _ in range(4):
        s.fail = ((read,), s.age, 60.0)
        s.wait.clear()
        s.run_for(60)
        before = len(s.sent("place", "stop"))
        s.poll()
        s.poll()
        assert len(s.sent("place", "stop")) - before <= 1
    assert s.longest() <= LONGEST_S and len(s.sent("place", "stop")) <= 10


@pytest.mark.parametrize("again", [31.0, 45.0, 75.0])
@pytest.mark.parametrize("read", VIEW)
def test_db3_an_exit_asked_again_while_the_view_stays_away_leaves_no_lot_alone(
    tmp_path: Path, read: str, again: float
) -> None:
    s = begin(tmp_path, "exit", land_s=5.0)
    s.fail = ((read,), s.age, 300.0)
    s.run_for(again)
    s.ask("exit", 0, 1)
    s.run_for(100)
    assert s.longest() <= LONGEST_S and (s.under_stops() or s.r.b.held_qty(OCCS[0]) == 0)


@pytest.mark.parametrize("read", VIEW)
def test_db3_after_a_restart_the_stop_goes_back_with_the_first_view(tmp_path: Path, read: str) -> None:
    """Which cancels were asked is known in memory only: the new process sends nothing before it has seen the account."""
    s = begin(tmp_path, "exit", land_s=5.0)
    s.fail = ((read,), s.age, 30.0)
    s.r.restart()
    s.r.sender.confirm_polls = 20
    s.run_for(200)
    assert s.under_stops() or s.r.b.held_qty(OCCS[0]) == 0


@pytest.mark.parametrize("order", ["stop", "limit"])
@pytest.mark.parametrize(("free", "first"), [(0, ""), (2, "get"), (3, "account"), (4, "get")])
def test_db3_the_read_of_an_order_asked_away_never_takes_the_last_call_that_the_view_needs(
    tmp_path: Path, order: str, free: int, first: str
) -> None:
    """The view takes three free calls. With fewer it cannot come, so the read costs it nothing."""
    s = begin(tmp_path, "kill 3", land_s=10_000.0) if order == "stop" else selling(tmp_path, "kill 3", 1, "cancel")
    s.land_s, s._landing = 10_000.0, []
    s.r.gw._view_at -= SNAPSHOT_MAX_AGE_S  # type: ignore[operator]
    s.r.sender.release(s.trades[0].trade_id, keep=1)  # the call of its new stop
    s.use_up(leave=free)
    s.calls.clear()
    s.poll()
    asked = [what for _, what, _ in s.calls]
    assert (asked[0] if asked else "") == (f"get {order}" if first == "get" else first)
    assert s.r.gw._snapshot_usable() == (free >= 3)
