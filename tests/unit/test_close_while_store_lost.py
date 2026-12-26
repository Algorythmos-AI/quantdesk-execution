"""KR-1, not finished: a close of the gateway's own goes on while the lease store is lost.

The cancel of its stop lands after the exit's hold of 15 s. Without the change a new stop is rested each time and asked
away again, and nothing is sold until the store is back. Two cases below are open and fail as expected."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from doubles.rig import OCC
from unit.test_database_lost import WINDOW_S, Sim


class Slow(Sim):
    """A cancel lands `land_s` after it was first asked. `bare`: the longest time with a lot under no order."""

    def __init__(self, tmp: Path, land_s: float, *, buyer: bool) -> None:
        self.due: dict[str, float] = {}
        self.bare, self.since = 0.0, -1.0
        super().__init__(tmp)
        self.lose()
        self.run(10)
        self.land_s, self.sells_fill = land_s, buyer
        self.r.kill(3)

    def land(self) -> None:
        for _, oid in self._landing:
            self.due.setdefault(oid, self.age + self.land_s)
        self._landing = []
        for oid in [i for i, at in self.due.items() if at <= self.age]:
            del self.due[oid]
            self.r.b._cancel_now(self.r.b.orders[oid])
        if self.r.b.held_qty(OCC) <= sum(x.qty - x.filled for x in self.r.b.working(OCC)):
            self.since = -1.0
        elif self.since < 0:
            self.since = self.age
        else:
            self.bare = max(self.bare, self.age - self.since)

    def until(self, seen: Callable[[], bool], age: float) -> None:
        while self.age < age and not seen():
            self.poll()


@pytest.mark.parametrize("land_s", [16.0, 30.0])
def test_kr1_a_close_with_the_store_lost_sells_when_its_cancel_lands_after_the_hold(
    tmp_path: Path, land_s: float
) -> None:
    s = Slow(tmp_path, land_s, buyer=True)
    s.until(lambda: s.r.b.held_qty(OCC) == 0, WINDOW_S)
    assert s.r.b.held_qty(OCC) == 0 and len(s.sent("place", "limit")) == 1 and not s.sent("place", "stop")


def test_kr1_with_the_lists_dead_the_stop_that_a_close_asked_away_is_back_at_once(tmp_path: Path) -> None:
    """The account, the positions and the order list fail from the cancel on; a read by its id still answers."""
    s = Slow(tmp_path, 20.0, buyer=True)
    s.until(lambda: bool(s.sent("cancel", "stop")), 60)
    s.r.b.fail_reads = 10**6
    s.run(WINDOW_S + 20)
    assert s.stop_rests() and s.bare <= 6


@pytest.mark.xfail(
    strict=True,
    reason="open: an early sell must only go when its own cancel, as slow as the stop's was, still lands in time",
)
def test_kr1_no_early_sell_whose_cancel_would_land_too_late_for_a_stop(tmp_path: Path) -> None:
    s = Slow(tmp_path, 38.0, buyer=False)
    s.run(WINDOW_S + 50)
    assert s.stop_rests() and s.bare <= 6


@pytest.mark.xfail(
    strict=True,
    reason="open: an early sell that never arrived is settled only after the lease's window, with no stop until then",
)
def test_kr1_an_early_sell_that_never_arrived_leaves_the_lot_under_a_stop(tmp_path: Path) -> None:
    s = Slow(tmp_path, 16.0, buyer=True)
    s.until(lambda: bool(s.sent("cancel", "stop")), 60)
    s.r.b.fail_next_place = "never_arrived"
    s.sells_fill = False  # nothing arrives that could fill
    s.run(WINDOW_S + 50)
    assert s.stop_rests()
