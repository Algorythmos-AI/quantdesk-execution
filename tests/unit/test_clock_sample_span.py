"""The clock check: what one read of the broker clock proves, and no more.

`tests/unit/test_clock_sample.py` states the requirement (one slow clock read never disarms; a true skew over 2 s
still does). These pin the rule the fix judges a sample by (`gateway._host_time_at`): the broker's stamp is compared
with the moment nearest to it between this host's time before the request and its time after the answer, so the
sample counts for the least difference it proves. A slow answer therefore hides at most its own duration of a true
skew, and the two cases with no such span are judged exactly as before the fix (against the time after the answer).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from doubles.rig import T0, Rig
from quantdesk_execution.gateway import _host_time_at
from quantdesk_execution.types import BrokerClock

CLOCK_EVERY_S = 31.0  # past the 30 s between two reads of the broker clock


def _s(seconds: float) -> dt.timedelta:
    return dt.timedelta(seconds=seconds)


@pytest.mark.parametrize(
    ("stamp_s", "least_skew_s"),
    [
        (0.0, 0.0),  # stamped as the request left
        (1.5, 0.0),  # stamped while the read was under way: nothing is proved
        (3.0, 0.0),  # stamped as the answer came in
        (-0.5, 0.5),  # older than the request: this host is ahead by that much at least
        (-2.5, 2.5),
        (3.5, -0.5),  # later than the answer: this host is behind by that much at least
        (5.5, -2.5),
    ],
)
def test_clock_sample_counts_for_the_least_difference_it_proves(stamp_s: float, least_skew_s: float) -> None:
    asked, answered = T0, T0 + _s(3.0)  # a read that took three seconds
    stamp = T0 + _s(stamp_s)
    host = _host_time_at(stamp, asked, answered)
    assert asked <= host <= answered
    assert (host - stamp).total_seconds() == least_skew_s


def test_clock_sample_with_no_span_is_judged_against_the_time_after_the_answer_as_before() -> None:
    answered = T0
    asked = T0 + _s(4.0)  # the wall clock was set back four seconds while the read was under way
    for stamp_s in (-10.0, -1.0, 0.0, 2.0, 4.0, 10.0):
        assert _host_time_at(T0 + _s(stamp_s), asked, answered) == answered
    naive = T0.replace(tzinfo=None)  # a stamp with no zone cannot be placed between the two: core refuses it
    assert _host_time_at(naive, T0, T0 + _s(3.0)) == T0 + _s(3.0)


@pytest.mark.parametrize(
    ("skew_s", "late_s", "disarms"),
    [
        (4.5, 2.0, True),  # two seconds late, and still 2.5 s older than the request: proved
        (-4.5, 2.0, True),  # 2.5 s later than the answer: proved
        (4.0, 2.0, False),  # exactly the bound is left: not over it
        (3.0, 2.0, False),  # one second is left: a skew this size is not told apart from the slow answer
        (-3.0, 2.0, False),
    ],
)
def test_clock_answer_that_is_late_hides_no_more_of_a_true_skew_than_the_time_it_took(
    tmp_path: Path, skew_s: float, late_s: float, disarms: bool
) -> None:
    """The delay is put where it hides most: before the stamp when this host is ahead, after it when behind."""
    r = Rig(tmp_path)
    r.arm()
    r.b.clock_skew = _s(skew_s)  # this host is `skew_s` ahead of the broker
    real = r.b.clock

    def late() -> BrokerClock:
        if skew_s > 0:
            r.clock.sleep(late_s)
            return real()
        c = real()
        r.clock.sleep(late_s)
        return c

    r.b.clock = late  # type: ignore[method-assign]
    r.clock.sleep(CLOCK_EVERY_S)
    r.beat()
    r.gw.poll()
    assert ("CLOCK_SKEW" in r.gw.disarmed) is disarms and r.gw.armed() is not disarms
    assert r.pages.count("DISARMED_CLOCK_SKEW") == (1 if disarms else 0)
