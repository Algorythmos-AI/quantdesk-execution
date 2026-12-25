"""Joined: what the lost and unread orders (a second stop, one lookup a round, the order list) meet in the other branches."""

from __future__ import annotations

from pathlib import Path

import pytest

from doubles.night import NightRig, option_trade, run
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.sender import SELL_CALLS
from quantdesk_execution.oms.turns import LookupTurns
from unit.test_database_lost import Store
from unit.test_two_stops import resting, two_stops


def _fails(*_a: object, **_k: object) -> object:
    raise TransportError("ReadTimeout")


# ---- an exit carried out inside a poll (the lost lease store) is a round inside a round -------------------------------------
def test_joined_a_poll_goes_on_under_its_one_lookup_after_an_exit_it_carried_out_itself() -> None:
    turns = LookupTurns()
    with turns.one("poll"):
        n = turns.round
        with turns.one("intent"):
            assert turns.may("a", True)
            turns.had("a", False)
            assert not turns.may("b", True)
        assert turns.round == n and not turns.may("b", True)
    with turns.one("poll"):
        turns.had("a", False)
        with turns.one("intent"):
            assert turns.may("b", True)  # an intent has a lookup of its own
            turns.had("b", True)
        assert not turns.may("c", True)  # the poll has spent its own
    assert turns.may("a", True)  # outside every round nothing is held back


# ---- how long a cancel takes (the closers' `_fits`) --------------------------------------------------------------------------
def test_joined_a_wait_for_a_cancel_that_was_broken_off_says_nothing_of_how_long_one_takes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    s = r.oms.s
    s.cancel_took.clear()
    real, r.b.get = r.b.get, _fails  # type: ignore[method-assign,assignment]
    with s.turns.one("poll"):
        assert s.confirm_terminal(t.stop_broker_id, priority=True) == (False, None)
    assert list(s.cancel_took) == []
    r.b.get = real  # type: ignore[method-assign]
    with s.turns.one("poll"):
        s.confirm_terminal(t.stop_broker_id, priority=True)  # waited out: it takes at least that long
    assert len(s.cancel_took) == 1 and s.cancel_took[0] > 0


# ---- two stops in an outage of the lease store --------------------------------------------------------------------------------
def test_joined_a_trade_under_two_stops_is_kept_under_them_in_an_outage_and_not_paged_as_bare(tmp_path: Path) -> None:
    r, t, _, _, _ = two_stops(tmp_path)
    store = Store(r.clock)
    store.rows = r.lease_store.rows
    r.gw.lease.store = store
    r.quotes.q.pop(OCC)  # no price, so no close for the outage: the stops are all there is
    r.beat()
    r.gw.poll()
    store.down = True
    for _ in range(60):
        r.clock.sleep(2)
        r.beat()
        r.gw.poll()
    assert resting(r) == [1, 2] and t.held == 3
    assert "DATABASE_LOST_STOP_KEPT" in r.pages and "DATABASE_LOST_NO_STOP" not in r.pages, r.pages


def test_joined_the_time_an_exit_needs_in_an_outage_counts_every_stop_it_cancels(tmp_path: Path) -> None:
    r, t, _, _, extra = two_stops(tmp_path)
    assert r.oms.sell_calls(t) == SELL_CALLS + 3
    r.b.fill(extra, "1.50")
    run_plain(r, 10)
    assert r.oms.sell_calls(t) == SELL_CALLS


def run_plain(r: Rig, seconds: float) -> None:
    for _ in range(int(seconds / 2)):
        r.clock.sleep(2)
        r.beat()
        r.gw.poll()


# ---- a trade held because the order list was never read -----------------------------------------------------------------------
@pytest.mark.parametrize("stop", ["rests", "gone"])
def test_joined_a_trade_s_own_stop_does_not_end_the_hold_for_an_order_nobody_knows(tmp_path: Path, stop: str) -> None:
    """The two views that end the hold must show every lot free. A stop of the trade that rests for them hides whatever
    else may hold or have asked for them: the trade stays held, under that stop. With none, the hold ends."""
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r)
    r.clock.sleep(120)
    r.restart()
    r.b.orders_since = _fails  # type: ignore[method-assign,assignment]
    if stop == "gone":
        r.b._cancel_now(r.b.resting_stops(OCC)[0])
    run(r, 300)
    (t,) = r.oms.trades.values()
    assert (t.trade_id in r.oms.unread) is (stop == "rests")
    assert len(r.b.resting_stops(OCC)) == 1
