"""Acceptance: one slow broker reply near a database failure must not cancel the emergency sale.

The clock is simulated (test_database_lost.Sim). `at` is seconds after the last good renewal; below 0 is before it."""

from pathlib import Path

import pytest

from doubles.rig import OCC
from unit.test_database_lost import Sim


def _night(tmp: Path, spike: float, at: float, *, fills: bool, land_s: float = 0.0) -> Sim:
    s = Sim(tmp, call_s=0.2)
    s.sells_fill, s.land_s = fills, land_s
    lead = 102.0
    start = s.r.clock().timestamp() + lead
    used: list[int] = []

    def call_s(_age: float, _name: str) -> float:
        if not used and s.r.clock().timestamp() - start >= at:
            used.append(1)
            return spike
        # never a stop beside a working sell, and never short, at any call to the broker
        assert not (s.working("stop") and s.working("limit"))
        assert s.r.b.held_qty(OCC) >= 0
        return 0.2

    s.call_s = call_s
    s.run_for(lead - 3)
    s.lose()
    s.run(170)
    return s


@pytest.mark.parametrize("spike", [3.9, 6.0, 9.5])
@pytest.mark.parametrize("at", [-60, -40, -20, -5, 5, 20, 30])
def test_one_slow_reply_does_not_cancel_the_sale(tmp_path: Path, spike: float, at: float) -> None:
    s = _night(tmp_path, spike, at, fills=True)
    assert s.r.b.held_qty(OCC) == 0, "still held: the emergency sale never happened"


@pytest.mark.parametrize("land_s", [0.0, 3.0, 8.0])
@pytest.mark.parametrize("at", [-40, -5, 20, 44, 50, 60])
def test_with_no_buyer_the_stop_is_back_before_the_window_ends(tmp_path: Path, at: float, land_s: float) -> None:
    s = _night(tmp_path, 9.5, at, fills=False, land_s=land_s)
    assert s.r.b.held_qty(OCC) == 1 and s.stop_rests()


@pytest.mark.parametrize("call_s", [4.0, 6.0, 9.0])
def test_a_broker_that_is_slow_all_the_time_never_costs_the_stop(tmp_path: Path, call_s: float) -> None:
    s = Sim(tmp_path, call_s=0.2)
    s.call_s = lambda _a, _n: call_s
    s.lose()
    s.run(170)
    assert s.stop_rests()
