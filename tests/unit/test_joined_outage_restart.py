"""Joined: the rule for a lost lease store (DB-3) has taken a trade's stop away, and then the process ends. The next one
may not send anything before it has the lease, and the rule's own page is not raised by a new process. So the watch of
the trades (`NO_KNOWN_STOP`) must tell it, whatever the trade's state is and with the lease or without."""

from __future__ import annotations

from pathlib import Path

import pytest

from unit.test_database_lost_unread_stop import Unread

RINGS = 55.0, 80.0  # after the new process knows the trade: 60 s, and up to two slow polls


@pytest.mark.parametrize("state", ["open", "exiting"])  # the states in which a trade holds lots
@pytest.mark.parametrize(
    ("away", "dead"),
    [(True, ()), (True, ("account",)), (True, ("open_orders",)), (False, ("account",)), (False, ("open_orders",))],
    ids=[
        "store away",
        "store away, no account",
        "store away, no list",
        "lease back, no account",
        "lease back, no list",
    ],
)
@pytest.mark.parametrize("ended", ["the stop", "the stop and the sell"])
def test_joined_a_trade_left_bare_by_a_restart_in_an_outage_is_told_after_60_s(
    tmp_path: Path, ended: str, away: bool, dead: tuple[str, ...], state: str
) -> None:
    s = Unread(tmp_path, land_s=5.0 if ended == "the stop" else 0.0)
    s.lose()
    if ended == "the stop":
        s.poll_until(lambda: bool(s.sent("cancel", "stop")))  # it lands in the next process
    else:
        s.poll_until(lambda: bool(s.sells(0)))
        for x in s.sells(0):
            x.status = "canceled"
    t = s.trades[0]
    t.state = state
    s.r.oms.save(t)
    s.r.pages.clear()
    s.r.restart()
    s.r.b.account_verified = "account" not in dead  # as the adapter of a new process that could not read it yet
    start, s.store.down, s.fail = s.age, away, (dead, s.age, 400.0)
    while s.age < start + 100 and "NO_KNOWN_STOP" not in s.r.pages:
        s.poll()
    assert RINGS[0] <= s.age - start <= RINGS[1]
    assert s.stop_of(0) == 0 and not s.sells(0) and s.r.b.held_qty(t.symbol) == 1


def test_joined_a_stop_for_one_of_two_lots_after_a_restart_in_an_outage_is_told_after_60_s(tmp_path: Path) -> None:
    """The lot without a stop is counted, not the trade: a stop that is too small ends no minute. The orders are read,
    and nothing may be sent without the lease, so the stop is not made whole. One for both lots rings nothing."""
    pages = []
    for lots in (1, 2):
        s = Unread(tmp_path / str(lots), (2,))
        s.lose()
        (stop,) = [x for x in s.r.b.orders.values() if x.type != "limit" and x.side == "sell"]
        stop.qty = lots
        s.r.pages.clear()
        s.r.restart()
        start = s.age
        while s.age < start + 100 and "NO_KNOWN_STOP" not in s.r.pages:
            s.poll()
        pages.append("NO_KNOWN_STOP" in s.r.pages)
        assert lots == 2 or RINGS[0] <= s.age - start <= RINGS[1]
        assert s.stop_of(0) == lots and not s.sells(0) and s.r.b.held_qty(s.trades[0].symbol) == 2
    assert pages == [True, False]
