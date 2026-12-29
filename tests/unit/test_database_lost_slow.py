"""DB-3 with a slow broker: single slow calls do not keep the rule from selling, its stop is not taken away for a sell that
cannot go, and a broker that turns as slow as a call can be still leaves the time to rest the stop inside the window."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.rig import OCC
from quantdesk_execution.broker.base import CALL_CONNECT_S, CALL_READ_S, TransportError
from quantdesk_execution.risk.database_lost import CUT_OFF_S
from unit.test_database_lost import WINDOW_S, Sim

LONGEST_S = CALL_CONNECT_S + CALL_READ_S


class Slow(Sim):
    """`Sim` with a position read that is one call, as at the broker (the double makes it out of a second one), and with
    the age at which each cancel and each order was sent."""

    def __init__(self, tmp: Path, **kw: Any) -> None:
        super().__init__(tmp, **kw)
        self.r.b.position = self._position  # type: ignore[method-assign]
        self.started: list[float] = []
        for name in ("place", "cancel"):
            self._note(name)

    def _position(self, symbol: str) -> Any:
        self.r.clock.t += dt.timedelta(seconds=self.call_s(self.age, "position"))
        self.land()
        return next((p for p in type(self.r.b).positions(self.r.b) if p.symbol == symbol), None)

    def _note(self, name: str) -> None:
        real = getattr(self.r.b, name)

        def call(*a: Any, **k: Any) -> Any:
            self.started.append(self.age)
            return real(*a, **k)

        setattr(self.r.b, name, call)

    def lose(self) -> None:
        super().lose()
        self.started.clear()


def one_slow(at: float, call_s: float) -> Callable[[float, str], float]:
    """The first broker call from the age `at` on takes `call_s`, every other 0.2 s."""
    used: list[str] = []

    def f(age: float, name: str) -> float:
        if age >= at and not used:
            used.append(name)
            return call_s
        return 0.2

    return f


@pytest.mark.parametrize("call_s", [3.9, 5.0, 10.0, 13.0])
@pytest.mark.parametrize("at", [0.0, 20.0, 35.0])
@pytest.mark.parametrize("lots", [1, 2])
def test_db3_one_slow_call_does_not_keep_the_rule_from_selling(
    tmp_path: Path, lots: int, at: float, call_s: float
) -> None:
    s = Slow(tmp_path, lots=lots)
    s.sells_fill = True
    s.lose()
    s.call_s = one_slow(at, call_s)
    s.run(WINDOW_S)
    assert s.t.state == "closed" and s.t.exit_reason == "DATABASE_LOST" and s.r.b.held_qty(OCC) == 0
    assert len(s.sent("place", "limit")) == 1 and 45 <= s.sent("place", "limit")[0] < CUT_OFF_S
    assert s.working("stop") == []


DAYS = pytest.mark.parametrize("day", [(2026, 12, 1, 15, 20), (2026, 12, 24, 12, 20)], ids=["a full day", "a half day"])


@DAYS
@pytest.mark.parametrize("call_s", [0.2, 4.5, 10.0], ids=["no slow reply", "one of 4.5 s", "one of 10 s"])
def test_db3_the_store_lost_half_an_hour_before_the_forced_close_leaves_nothing_open_at_the_bell(
    tmp_path: Path, day: tuple[int, int, int, int, int], call_s: float
) -> None:
    s = Slow(tmp_path, now=dt.datetime(*day, tzinfo=ET))
    s.sells_fill = True
    s.lose()
    s.call_s = one_slow(20.0, call_s)
    s.run(45 * 60)
    assert s.r.b.held_qty(OCC) == 0 and s.t.state == "closed"
    assert not any("CANNOT_CLOSE" in p for p in s.r.pages)


@DAYS
def test_db3_the_store_lost_before_the_forced_close_with_a_broker_slow_all_the_time_stays_open_and_is_paged(
    tmp_path: Path, day: tuple[int, int, int, int, int]
) -> None:
    """The known limit: nothing is sold, the forced close included. The stop is a day order: it ends at the bell."""
    s = Slow(tmp_path, now=dt.datetime(*day, tzinfo=ET))
    s.sells_fill = True
    s.lose()
    s.call_s = lambda _age, _name: 4.5
    s.run(45 * 60)
    assert s.r.b.held_qty(OCC) == 1 and s.stop_rests() and s.sent("cancel", "stop") == []
    assert [x.tif for x in s.working("stop")] == ["day"]
    assert any("CANNOT_CLOSE" in p for p in s.r.pages)


def test_db3_a_slow_call_is_forgotten_once_as_many_as_an_exit_makes_were_quick(tmp_path: Path) -> None:
    s = Slow(tmp_path)
    rule = s.r.gw.database_lost
    rule.took(10.0)
    for _ in range(4):
        rule.took(0.2)
    assert rule.cut_off_s() == 110 - 20 - 5 - 5 * 10
    rule.took(0.2)
    assert rule.cut_off_s() == CUT_OFF_S


@pytest.mark.parametrize("why", ["BACKING_OFF", "RATE_BUDGET"])
@pytest.mark.parametrize("path", ["the view", "an exit"])
def test_db3_a_read_the_adapter_did_not_make_says_nothing_of_the_broker(tmp_path: Path, path: str, why: str) -> None:
    """Refused unsent it takes no time: five of them would make a slow broker look quick."""
    s = Slow(tmp_path)
    rule = s.r.gw.database_lost

    def refused() -> None:
        raise TransportError(why)

    rule.took(10.0)
    for _ in range(5):
        with pytest.raises(TransportError):
            s.r.gw._timed("positions", refused) if path == "the view" else rule.timed(refused)
    assert rule.cut_off_s() == 110 - 20 - 5 - 5 * 10


def test_db3_a_list_refused_after_a_slow_first_page_counts_as_a_slow_call(tmp_path: Path) -> None:
    s = Slow(tmp_path)
    rule = s.r.gw.database_lost
    _then_quick(s)

    def refused() -> None:
        s.r.clock.t += dt.timedelta(seconds=8)
        raise TransportError("RATE_BUDGET")

    with pytest.raises(TransportError):
        rule.timed(refused)
    assert rule.cut_off_s() == 110 - 20 - 5 - 5 * 8


def _then_quick(s: Sim) -> None:
    s.r.gw.database_lost.took(10.0)
    for _ in range(20):
        s.r.gw.database_lost.took(0.2)


def test_db3_with_two_trades_the_slowest_call_of_two_minutes_counts(tmp_path: Path) -> None:
    """70 s alone do not leave the time to rest two stops with calls as long as they can take."""
    s = Slow(tmp_path)
    s.r.entered(symbol="ABC")
    _then_quick(s)
    assert s.r.gw.database_lost.cut_off_s() == 110 - 20 - 5 - 10 * 10


@pytest.mark.parametrize("turns", [49, 51, 55, 61])
def test_db3_two_trades_after_a_slow_reply_keep_their_stops_when_the_broker_turns_slow(
    tmp_path: Path, turns: int
) -> None:
    s = Slow(tmp_path)
    s.r.entered(symbol="ABC", qty=1)
    s.lose()
    early = one_slow(20.0, 10.0)
    s.call_s = lambda age, name: LONGEST_S if age >= turns else early(age, name)
    s.run(WINDOW_S + 40)
    held = [t for t in s.r.oms.active() if t.held > 0]
    assert len(held) == 2 and all([x.type for x in s.r.b.working(t.symbol)] == ["stop"] for t in held)


def test_db3_with_a_second_stop_the_slowest_call_of_two_minutes_counts(tmp_path: Path, monkeypatch: Any) -> None:
    s = Slow(tmp_path)
    _then_quick(s)
    monkeypatch.setattr(s.r.oms, "second_stop_calls", lambda _t, _but="": 3)
    assert s.r.gw.database_lost.cut_off_s() == 110 - 20 - 5 - 8 * 10


def test_db3_for_a_part_the_slowest_call_of_two_minutes_counts(tmp_path: Path) -> None:
    s = Slow(tmp_path, lots=2)
    s.lose()
    s.poll()
    _then_quick(s)
    assert not s.r.oms._too_late(s.t) and s.r.oms._too_late(s.t, part=True)


@pytest.mark.parametrize("call_s", [5.0, 10.0, LONGEST_S])
@pytest.mark.parametrize("before", [0.2, 10.0])
def test_db3_a_broker_that_turns_slow_at_any_moment_leaves_the_time_to_rest_the_stop(
    tmp_path: Path, before: float, call_s: float
) -> None:
    """Nobody buys. `before`: a slow call at 20 s, forgotten by the start."""
    for turns in range(45, 74):
        s = Slow(tmp_path / str(turns))
        s.lose()
        early = one_slow(20.0, before)
        s.call_s = lambda age, name, t=turns, e=early: call_s if age >= t else e(age, name)  # type: ignore[misc]
        s.run(WINDOW_S + 40)
        assert s.stop_rests() and max(s.started, default=0.0) < WINDOW_S, turns


def test_db3_the_cut_off_leaves_three_calls_of_the_longest_kind_inside_the_window(tmp_path: Path) -> None:
    assert Slow(tmp_path).r.gw.lease.window_s > CUT_OFF_S + 3 * LONGEST_S


@pytest.mark.parametrize("every", [3, 6, 7])
def test_db3_a_broker_with_a_slow_call_now_and_then_never_ends_without_the_stop(tmp_path: Path, every: int) -> None:
    for phase in range(every):
        s = Slow(tmp_path / str(phase))
        n = [phase]

        def f(_age: float, _name: str, n: list[int] = n) -> float:
            n[0] += 1
            return LONGEST_S if n[0] % every == 0 else 0.2

        s.lose()
        s.call_s = f
        s.run(WINDOW_S + 40)
        assert s.stop_rests() and max(s.started, default=0.0) < WINDOW_S, phase
