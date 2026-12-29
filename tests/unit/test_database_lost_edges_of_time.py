"""DB-3: the start and the cut-off at their exact seconds, a look that has to wait first, and a process that has measured
no call yet."""

from __future__ import annotations

from pathlib import Path

import pytest

from quantdesk_execution.risk.database_lost import CUT_OFF_S, START_S, DatabaseLost
from unit.test_database_lost import Sim


def _at(s: Sim, monkeypatch: pytest.MonkeyPatch, age: float) -> DatabaseLost:
    monkeypatch.setattr(s.r.gw.lease, "unrenewed_s", lambda: age)
    return s.r.gw.database_lost


@pytest.mark.parametrize(("age", "late"), [(START_S - 0.1, False), (START_S, True)])
def test_db3_the_cut_off_is_in_force_from_the_start_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age: float, late: bool
) -> None:
    """Before three renewals have failed. With calls of 10 s it lies before the start."""
    rule = _at(Sim(tmp_path), monkeypatch, age)
    rule.took(10.0)
    assert rule.cut_off_s() == 35 and rule.late() is late


@pytest.mark.parametrize(("age", "late"), [(CUT_OFF_S - 0.1, False), (CUT_OFF_S, True)])
def test_db3_at_the_cut_off_itself_it_is_late(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age: float, late: bool
) -> None:
    rule = _at(Sim(tmp_path), monkeypatch, age)
    assert rule.cut_off_s() == CUT_OFF_S and rule.late() is late


def test_db3_the_wait_before_a_look_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rule = _at(Sim(tmp_path), monkeypatch, CUT_OFF_S - 2)
    assert rule.late(0, 2.0) and not rule.late(0, 1.0)


def test_db3_with_no_call_measured_the_longest_read_counts(tmp_path: Path) -> None:
    rule = Sim(tmp_path).r.gw.database_lost
    rule._calls.clear()
    assert rule.cut_off_s() == 110 - 20 - 5 - 5 * 10


def test_db3_an_entry_that_holds_nothing_yet_is_no_second_trade(tmp_path: Path) -> None:
    """It has no stop to rest again, so a slow call is forgotten as with one trade."""
    s = Sim(tmp_path)
    s.r.entered(symbol="ABC", qty=1, fill=False)
    assert sorted(t.held for t in s.r.oms.active()) == [0, 1]
    rule = s.r.gw.database_lost
    rule.took(10.0)
    for _ in range(5):
        rule.took(0.2)
    assert rule.cut_off_s() == CUT_OFF_S
