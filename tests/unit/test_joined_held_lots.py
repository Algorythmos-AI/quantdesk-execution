"""Joined: LO-16 takes the count of a missing stop back when the broker says that the stop still holds the lots, and past
the cut-off of an outage (DB-3) a missing stop is not counted. What was not counted is not taken back."""

from __future__ import annotations

from pathlib import Path

from doubles.rig import OCC
from unit.test_database_lost import WINDOW_S, Sim
from unit.test_refused_second_stop import UNCOVERED, _hidden, _refuses


def test_joined_a_missing_stop_that_an_outage_did_not_count_is_not_taken_back_from_the_tries(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.r.quotes.q.pop(OCC)  # nothing can be sold
    s.lose()
    s.run(75)  # past the cut-off
    refused = _refuses(s.r, UNCOVERED)
    _hidden(s.r, s.t.stop_broker_id, says_404=True)
    s.run(WINDOW_S)
    said = [n[1] for n in s.t.notes]
    assert refused and "PROTECT_MISSING" in said and "LOTS_HELD_BY_A_STOP" in said
    assert s.t.rerests == 0 and not s.t.protect_given_up and s.r.b.held_qty(OCC) == 1
