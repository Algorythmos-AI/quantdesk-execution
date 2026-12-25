"""The clock check: one slow clock read never disarms.

Every 30 s the poll reads the broker's clock and compares its stamp with this host's time taken AFTER the answer
arrived (`Gateway._view`, `SkewMonitor.observe`). The sample is therefore the skew plus the time the answer took, and
one sample over 2 s disarms: a clock answer that is three seconds on its way ends the session although the two
clocks agree. The disarm row is journalled and reported whether or not anything is armed.

Required:
  * an answer that arrives late while the true skew is zero does not disarm and writes no disarm row, armed or not;
  * a true skew over 2 s still disarms;
  * the 2 s bound is not widened.

The late answer here: the broker stamps its answer when the request reaches it, and the answer is then `late_s` on
its way back, so this host reads its own time `late_s` after the stamp. One read is late; the reads after it are
prompt. Only what the clock check itself does is judged (its disarm, its page, its journal row, its report).

`test_guard_...` tests pass today and must pass after any fix.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import MAX_SKEW_S, SkewMonitor

from doubles.rig import Rig
from quantdesk_execution.types import BrokerClock

CLOCK_EVERY_S = 31.0  # past the 30 s between two reads of the broker clock


def _rig(tmp: Path, *, armed: bool) -> Rig:
    """A gateway that has read the broker clock once, promptly; armed by the owner, or not armed at all."""
    r = Rig(tmp)
    if armed:
        r.arm()
    else:
        r.beat()
        r.gw.poll()
    assert r.gw.armed() is armed and (r.gw.arming is None) is not armed
    assert r.b.calls["clock"] == 1 and _clock_artefacts(r) == []
    return r


def _one_late_answer(r: Rig, late_s: float) -> list[int]:
    """The next clock answer is `late_s` on its way back; the ones after it are prompt. Returns the late answers
    given so far (a one-item list the test reads)."""
    real, given = r.b.clock, [0]

    def clock() -> BrokerClock:
        c = real()  # stamped by the broker now
        if not given[0]:
            given[0] = 1
            r.clock.sleep(late_s)  # and read here this much later
        return c

    r.b.clock = clock  # type: ignore[method-assign]
    return given


def _read_clock(r: Rig) -> None:
    """The poll that reads the broker clock next."""
    reads = r.b.calls["clock"]
    r.clock.sleep(CLOCK_EVERY_S)
    r.beat()
    r.gw.poll()
    assert r.b.calls["clock"] == reads + 1


def _disarm_rows(r: Rig) -> list[dict[str, Any]]:
    return [x for x in r.journal.records() if x.get("schema") == "quantdesk/control@1" and x.get("type") == "disarm"]


def _clock_artefacts(r: Rig) -> list[str]:
    """Everything a clock-skew disarm leaves behind."""
    out = []
    if "CLOCK_SKEW" in r.gw.disarmed:
        out.append("disarmed for CLOCK_SKEW")
    if "DISARMED_CLOCK_SKEW" in r.pages:
        out.append("paged DISARMED_CLOCK_SKEW")
    if any(x["reason_code"] == "CLOCK_SKEW" for x in _disarm_rows(r)):
        out.append("a CLOCK_SKEW disarm row in the journal")
    if any(x["reason_code"] == "CLOCK_SKEW" for x in r.disarm_reports):
        out.append("a CLOCK_SKEW disarm reported to the api")
    return out


def _after_one_late_answer(tmp: Path, late_s: float, *, armed: bool) -> list[str]:
    r = _rig(tmp, armed=armed)
    given = _one_late_answer(r, late_s)
    _read_clock(r)
    assert given == [1]  # the late answer was the one read
    found = _clock_artefacts(r)
    _read_clock(r)  # a prompt answer: the late one is not acted on afterwards either
    return found or _clock_artefacts(r)


@pytest.mark.parametrize("armed", [True, False], ids=["armed", "not_armed"])
@pytest.mark.parametrize("late_s", [3.0, 10.0])
def test_a_clock_answer_seconds_late_with_no_true_skew_does_not_disarm_or_write_a_disarm_row(
    tmp_path: Path, late_s: float, armed: bool
) -> None:
    found = _after_one_late_answer(tmp_path, late_s, armed=armed)
    assert not found, f"the clocks agree and one answer was {late_s:g} s late: " + ", ".join(found)


@pytest.mark.parametrize("armed", [True, False], ids=["armed", "not_armed"])
def test_guard_a_clock_answer_one_second_late_does_not_disarm_or_write_a_disarm_row(
    tmp_path: Path, armed: bool
) -> None:
    assert _after_one_late_answer(tmp_path, 1.0, armed=armed) == []


@pytest.mark.parametrize("skew_s", [2.001, -2.001, 5.0, -5.0, 60.0])
def test_guard_a_true_skew_over_two_seconds_disarms_at_a_prompt_read(tmp_path: Path, skew_s: float) -> None:
    r = _rig(tmp_path, armed=True)
    r.b.clock_skew = dt.timedelta(seconds=skew_s)  # this host is `skew_s` ahead of the broker
    _read_clock(r)
    assert "CLOCK_SKEW" in r.gw.disarmed and not r.gw.armed()
    assert r.pages.count("DISARMED_CLOCK_SKEW") == 1
    assert [x["reason_code"] for x in _disarm_rows(r)].count("CLOCK_SKEW") == 1
    assert [x["reason_code"] for x in r.disarm_reports].count("CLOCK_SKEW") == 1


@pytest.mark.parametrize("skew_s", [2.0, -2.0, 0.0])
def test_guard_a_true_skew_of_two_seconds_or_less_does_not_disarm(tmp_path: Path, skew_s: float) -> None:
    r = _rig(tmp_path, armed=True)
    r.b.clock_skew = dt.timedelta(seconds=skew_s)
    _read_clock(r)
    assert _clock_artefacts(r) == [] and r.gw.armed()


@pytest.mark.parametrize(("skew_s", "late_s"), [(10.0, 3.0), (-5.0, 3.0), (60.0, 10.0)])
def test_guard_a_late_answer_does_not_hide_a_true_skew_past_the_next_prompt_read(
    tmp_path: Path, skew_s: float, late_s: float
) -> None:
    r = _rig(tmp_path, armed=True)
    r.b.clock_skew = dt.timedelta(seconds=skew_s)
    given = _one_late_answer(r, late_s)
    _read_clock(r)  # late: whatever is made of this sample ...
    _read_clock(r)  # ... the prompt one after it shows the skew
    assert given == [1]
    assert "CLOCK_SKEW" in r.gw.disarmed and not r.gw.armed()
    assert r.pages.count("DISARMED_CLOCK_SKEW") == 1


def test_guard_the_skew_bound_is_two_seconds_and_cannot_be_set_wider(tmp_path: Path) -> None:
    r = _rig(tmp_path, armed=True)
    assert r.gw.skew.max_s == 2.0 and MAX_SKEW_S == 2.0
    assert SkewMonitor().max_s == 2.0
    with pytest.raises(ValueError, match="skew limit"):
        SkewMonitor(max_s=2.001)
