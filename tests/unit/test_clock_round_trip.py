"""FF-4: a reading of the broker clock is worth what its own round trip leaves of it.

The broker stamped its answer at some moment between the request and the answer. The two clocks differ by no more than
the further end of that span is from the stamp: only when that is inside the bound does the reading prove the skew is.
A reading that proves neither (the nearer end inside the bound, the further one over it) is not a fresh reading: it
does not disarm, and it does not keep entries on. Before, answers two seconds late hid a true skew of 3.9 s for ever.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from doubles.rig import Rig
from quantdesk_execution.gateway import CLOCK_STALE_S
from quantdesk_execution.types import BrokerClock
from unit.test_clock_sample_span import CLOCK_EVERY_S, _s

STALE = "BROKER_CLOCK_STALE"


def _late(r: Rig, late_s: float, *, before_the_stamp: bool = True, answers: int | None = None) -> None:
    """Every clock answer from here on (or the next `answers`) takes `late_s`, where it hides most of a skew."""
    real: Callable[[], BrokerClock] = r.b.clock
    given = [0]

    def clock() -> BrokerClock:
        given[0] += 1
        if answers is not None and given[0] > answers:
            return real()
        if before_the_stamp:
            r.clock.sleep(late_s)
            return real()
        c = real()
        r.clock.sleep(late_s)
        return c

    r.b.clock = clock  # type: ignore[method-assign]


def _entry(r: Rig) -> list[str]:
    n = len(r.gw.intents)
    symbol = f"N{chr(65 + n)}"
    r.quotes.set(symbol, "9.99", "10.01")
    return list(r.submit(r.intent(symbol=symbol, qty=1, limit=10.0, stop=9.5)).codes)


def _polls_for(r: Rig, seconds: float) -> None:
    end = r.clock() + _s(seconds)
    while r.clock() < end:
        r.clock.sleep(2.0)
        r.beat()
        r.gw.poll()


@pytest.mark.parametrize(
    ("skew_s", "late_s"),
    [(3.9, 2.0), (-3.9, 2.0), (4.9, 2.9), (-4.9, 2.9), (2.1, 0.2)],
)
def test_ff4_a_true_skew_behind_late_answers_takes_no_entry_once_the_last_proof_is_old(
    tmp_path: Path, skew_s: float, late_s: float
) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert _entry(r) == []
    r.b.clock_skew = _s(skew_s)
    _late(r, late_s, before_the_stamp=skew_s > 0)
    _polls_for(r, CLOCK_STALE_S + CLOCK_EVERY_S)
    assert "CLOCK_SKEW" not in r.gw.disarmed  # none of the answers proves it either
    assert _entry(r) == [STALE]
    assert STALE in r.gw.engine_state("gap_hunter")["entries_off_codes"]


@pytest.mark.parametrize(("skew_s", "late_s"), [(3.9, 2.0), (4.9, 2.9)])
def test_ff4_a_new_process_that_only_ever_had_late_answers_takes_no_entry_at_all(
    tmp_path: Path, skew_s: float, late_s: float
) -> None:
    r = Rig(tmp_path)
    r.b.clock_skew = _s(skew_s)
    _late(r, late_s)
    r.arm()
    assert r.gw.armed() and _entry(r) == [STALE]


@pytest.mark.parametrize("late_s", [2.1, 3.0, 10.0])
@pytest.mark.parametrize("before_the_stamp", [True, False])
def test_ff4_one_late_answer_between_agreeing_clocks_neither_disarms_nor_holds_an_entry(
    tmp_path: Path, late_s: float, before_the_stamp: bool
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _late(r, late_s, before_the_stamp=before_the_stamp, answers=1)
    r.clock.sleep(CLOCK_EVERY_S)
    r.beat()
    r.gw.poll()
    r.gw.poll()  # the late answer made the first of these a stale view
    assert _entry(r) == [] and "CLOCK_SKEW" not in r.gw.disarmed
    _polls_for(r, CLOCK_STALE_S + CLOCK_EVERY_S)
    assert _entry(r) == [] and r.gw.armed()


def test_ff4_a_late_answer_does_not_count_a_failed_read_as_mended(tmp_path: Path) -> None:
    from quantdesk_execution.broker.base import TransportError

    r = Rig(tmp_path)
    r.arm()
    real = r.b.clock

    def fails() -> BrokerClock:
        raise TransportError("ReadTimeout")

    r.b.clock = fails  # type: ignore[method-assign]
    r.clock.sleep(CLOCK_EVERY_S)
    r.beat()
    r.gw.poll()
    assert _entry(r) == [STALE]
    r.b.clock = real  # type: ignore[method-assign]
    _late(r, 3.0, answers=1)
    _polls_for(r, CLOCK_EVERY_S)
    assert _entry(r) == [STALE]
    _polls_for(r, CLOCK_EVERY_S)
    assert _entry(r) == []


@pytest.mark.parametrize("skew_s", [2.0, -2.0, 1.0])
def test_ff4_a_prompt_answer_at_the_bound_is_a_fresh_reading(tmp_path: Path, skew_s: float) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.clock_skew = _s(skew_s)
    _polls_for(r, 2 * CLOCK_STALE_S)
    assert _entry(r) == [] and r.gw.armed()


def test_ff4_a_host_clock_stepped_during_a_read_is_not_taken_for_a_good_reading(tmp_path: Path) -> None:
    """The wall clock jumps a minute ahead while the answer is on its way: the stamp still falls inside the span."""
    r = Rig(tmp_path)
    r.arm()
    good = r.gw._clock_good_at
    _late(r, 60.0, before_the_stamp=False, answers=1)
    r.clock.sleep(CLOCK_EVERY_S)
    r.beat()
    r.gw.poll()
    assert r.gw._clock_good_at == good


def test_ff4_a_late_answer_whose_time_a_clock_set_back_hides_is_not_a_good_reading(tmp_path: Path) -> None:
    """Three seconds on its way, and the wall clock set back three seconds meanwhile: by the wall clock it took no
    time at all. The monotonic clock says what it took."""
    r = Rig(tmp_path)
    r.arm()
    good, mono, real = r.gw._clock_good_at, [0.0], r.b.clock
    r.gw.monotonic = lambda: r.clock().timestamp() + mono[0]

    def clock() -> BrokerClock:
        mono[0] += 3.0
        return real()

    r.b.clock = clock  # type: ignore[method-assign]
    r.clock.sleep(CLOCK_EVERY_S)
    r.beat()
    r.gw.poll()
    assert r.gw._clock_good_at == good and "CLOCK_SKEW" not in r.gw.disarmed
