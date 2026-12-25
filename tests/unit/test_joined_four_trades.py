"""Joined parts: four trades while the lease store is lost, and the broker or our own call budget gives nothing more.

The rule for a lost store (DB-3) reads each trade's cancelled stop by its id in every poll. Each order has a wait of its
own after a failed read (C3-P), so it is the one unanswered lookup a poll (`oms/turns.py`) that keeps a dark broker from
taking a time-out for each trade."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.risk.database_lost import START_S
from unit.test_database_lost import WINDOW_S
from unit.test_database_lost_unread_stop import VIEW, Unread

BARE_S = 125.0  # the longest that lots may be without a stop and a sell in an outage


@pytest.mark.parametrize("timeout_s", [1.0, 10.0])
@pytest.mark.parametrize("names", [("get",), (*VIEW, "get")], ids=["reads by id", "every read"])
def test_joined_a_dark_broker_takes_one_lookups_time_out_a_poll_and_four_trades_come_back_under_their_stops(
    tmp_path: Path, names: tuple[str, ...], timeout_s: float
) -> None:
    s = Unread(tmp_path, (1, 1, 1, 1), land_s=1.0)
    s.timeout_s = timeout_s
    s.lose()
    s.poll_until(lambda: len(s.sent("cancel", "stop")) >= 4)
    s.fail = (names, s.age, 30.0)
    polls: list[tuple[float, int]] = []
    real = s.r.gw.poll

    def poll() -> Any:
        age, n = s.age, len(s.dead)
        out = real()
        polls.append((s.age - age, sum(1 for _, what in s.dead[n:] if what == "get")))
        return out

    s.r.gw.poll = poll  # type: ignore[method-assign]
    s.run(WINDOW_S - 5)
    assert max(n for _, n in polls) == 1
    # one time-out for a lookup, one for the view, and what the poll does besides
    assert max(took for took, _ in polls) <= timeout_s * (2 if len(names) > 1 else 1) + 6
    assert s.under_stops() and all(s.bare[i] and s.longest(i) <= BARE_S for i in range(4))


@pytest.mark.parametrize("land_s", [0.0, 5.0])
@pytest.mark.parametrize("full", ["from the start", "from the first cancel"])
def test_joined_four_trades_in_an_outage_with_every_window_used_up_end_under_their_stops(
    tmp_path: Path, full: str, land_s: float
) -> None:
    s = Unread(tmp_path, (1, 1, 1, 1), land_s=land_s)
    s.lose()
    if full == "from the start":
        s.full_from = START_S - 2
    else:
        s.poll_until(lambda: bool(s.sent("cancel", "stop")))
        s.full_from = 0.0
    s.run(WINDOW_S - 5)
    assert s.under_stops() and all(s.longest(i) <= BARE_S for i in range(4))
    assert bool(s.sent("cancel", "stop")) is (full != "from the start")  # no call to come back with: no stop goes
