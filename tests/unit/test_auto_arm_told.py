"""Letting an automatic arming go is told to the api: `arm_taken` with `taken: false` and the reason, again and again
until a 200 or a 4xx, up to the session's close, and again after a restart when no answer had come (`auto_arm.Chain`)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution import auto_arm
from quantdesk_execution.auto_arm import night
from unit import auto_arm_rig as proto
from unit.auto_arm_world import T, World
from unit.test_auto_arm_holes import take


def said(w: World) -> list[tuple[bool, list[str]]]:
    return [(r["taken"], r["codes"]) for r in w.reports]


def _dropped(w: World, answers: list[Any]) -> None:
    """Taken and noted, never confirmed: let go at 09:59:01, with the api's next answers as given."""
    rec = w.take()
    w.reports.clear()
    w.report_answers = answers
    w.at(9, 59, 1)
    assert w.chain.step(rec) == auto_arm.DROP


def test_told_no_confirmation_by_0959_is_told_in_the_poll_that_lets_the_arming_go(tmp_path: Path) -> None:
    w = World(tmp_path)
    _dropped(w, [])
    assert said(w) == [(False, ["AUTO_UNCONFIRMED"])]
    assert w.reports[0]["issued_at"] == T.isoformat() and w.reports[0]["ny_date"] == "2026-12-01"
    assert w.night().status == night.DROPPED and w.night().codes == ("AUTO_UNCONFIRMED",)
    assert not w.marker().present  # telling it is no stop
    for _ in range(5):
        w.later(6)
        w.chain.step(None)
    assert len(w.reports) == 1  # answered: never again


def test_told_a_refusal_is_sent_again_and_again_until_a_200(tmp_path: Path) -> None:
    w = World(tmp_path)
    _dropped(w, [(503, ()), (None, ()), (200, ("X",)), (429, ())])
    for n, wait in [(1, 2), (2, 4), (3, 10), (4, 30), (4, 58), (5, 2), (5, 60), (5, 600)]:
        w.later(wait)
        w.chain.step(None)
        assert len(w.reports) == n, (n, wait)
    assert said(w) == [(False, ["AUTO_UNCONFIRMED"])] * 5


def test_told_a_4xx_ends_it_as_well(tmp_path: Path) -> None:
    w = World(tmp_path)
    _dropped(w, [(None, ()), (422, ("NO_SUCH_ARMING",))])
    for _ in range(4):
        w.later(6)
        w.chain.step(None)
    assert len(w.reports) == 2


@pytest.mark.parametrize(("close", "last"), [((16, 0), (15, 59, 58)), ((13, 0), (12, 59, 58))], ids=["full", "half"])
def test_told_it_is_sent_up_to_the_sessions_close_and_not_after(
    tmp_path: Path, close: tuple[int, int], last: tuple[int, int, int]
) -> None:
    w = World(tmp_path)
    end = T.replace(hour=close[0], minute=close[1])
    rec = w.take(expires_at=end.isoformat())
    w.report_answers = [(None, ())] * 50
    w.at(9, 59)
    assert w.chain.step(rec) == auto_arm.DROP
    w.at(*last)
    n = len(w.reports)
    w.chain.step(None)
    assert len(w.reports) == n + 1
    w.at(*close, 0)
    w.chain.step(None)
    w.later(60)
    w.chain.step(None)
    assert len(w.reports) == n + 1


def test_told_a_take_that_was_never_noted_is_not_said_again_after_the_deadline_only_that_it_was_let_go(
    tmp_path: Path,
) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 3
    rec = w.take()
    w.confirm()
    w.later(2)
    assert w.chain.step(rec) is None  # seen before the deadline
    w.at(9, 59)
    assert w.chain.step(rec) == auto_arm.DROP
    w.later(6)
    w.chain.step(None)
    assert said(w) == [(True, [])] + [(False, ["AUTO_TAKE_UNREPORTED"])] * 2  # confirmed, so not `AUTO_UNCONFIRMED`


def test_told_an_arming_the_api_refused_to_note_is_let_go_and_that_is_told(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(422, ("NO_SUCH_ARMING",)), (None, ())]
    rec = w.take()
    w.later(2)
    assert w.chain.step(rec) == auto_arm.DROP
    w.later(6)
    w.chain.step(None)
    assert said(w) == [(True, [])] + [(False, ["ARM_TAKE_REPORT_REFUSED"])] * 2


def test_told_a_refused_take_with_no_answer_goes_on_past_0959(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.pre_arm = ["LATCHED"]
    w.report_answers = [(None, ())] * 2
    raw, rec = w.record()
    w.settle(w.judge(raw, rec))
    for at in ((10, 30), (11, 0), (11, 1)):
        w.at(*at)
        w.chain.step(None)
    assert said(w) == [(False, ["LATCHED"])] * 3


# ---- over a restart --------------------------------------------------------------------------------------------------
def test_told_a_drop_with_no_answer_yet_is_told_again_after_a_restart_and_only_until_it_is_answered(
    tmp_path: Path,
) -> None:
    w = World(tmp_path)
    _dropped(w, [(None, ())])
    w.reports.clear()
    w.later(30)
    w.start()
    assert w.reports == [] and not w.marker().present  # a dropped night was not in force; the first poll tells it
    w.chain.step(None)
    assert said(w) == [(False, ["AUTO_UNCONFIRMED"])] and w.reports[0]["issued_at"] == T.isoformat()
    assert w.night().status == night.DROPPED
    w.later(1)
    w.chain.step(None)  # the answer is picked up, and is on the disk
    w.start()
    w.later(6)
    w.chain.step(None)
    assert len(w.reports) == 1


def test_told_an_unanswered_drop_keeps_its_reason_when_the_api_still_serves_the_arming(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, _rec = w.record()
    _dropped(w, [(None, ())] * 2)
    w.start()
    w.reports.clear()
    raw2, rec2 = w.record(issued_at=T.isoformat())
    assert raw2 == raw
    codes = w.judge(raw2, rec2)
    assert codes == ["AUTO_RESTART"]
    w.settle(codes)
    assert said(w) == [(False, ["AUTO_UNCONFIRMED"])]


def test_told_a_restart_under_the_arming_is_told_at_any_hour_until_it_is_answered(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.taken_and_confirmed()
    w.at(12, 0)
    w.start()
    w.reports.clear()
    w.report_answers = [(None, ()), (503, ())]
    for _ in range(5):
        w.chain.step(None)
        w.later(6)
    assert said(w) == [(False, ["AUTO_RESTART"])] * 3
    assert w.night().status == night.ENDED and w.marker().code == "AUTO_RESTART"


def test_told_a_crash_inside_the_judgement_is_told_by_the_next_process(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == [] and w.night().status == night.JUDGING  # and the process is gone
    w.start()
    w.chain.step(None)
    assert said(w) == [(False, ["AUTO_RESTART"])]


@pytest.mark.parametrize("when", ["after_the_close", "the_next_day"])
def test_told_a_start_too_late_tells_nothing(tmp_path: Path, when: str) -> None:
    w = World(tmp_path)
    _dropped(w, [(None, ())])
    w.at(16, 0)
    if when == "the_next_day":
        w.later(17 * 3600 + 50 * 60)
    w.reports.clear()
    w.start()
    w.chain.step(None)
    assert w.reports == []


def test_told_a_night_record_of_before_this_rule_reads_and_is_not_told(tmp_path: Path) -> None:
    w = World(tmp_path)
    doc = {"ny_date": "2026-12-01", "status": "dropped", "issued_at": T.isoformat(), "codes": [], "confirmed": False}
    (w.data / night.FILE).write_text(json.dumps(doc))
    w.start()
    w.chain.step(None)
    assert w.night().status == night.DROPPED and w.reports == []


def test_told_through_the_real_gateway(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    assert r.gw.armed()
    r.take_answer = (None, ())
    r.clock.t = T.replace(minute=59)
    r.gw.poll()
    assert r.gw.arming is None
    r.restart()
    r.take_answer = (200, ())
    r.arm_record = None
    for _ in range(4):
        r.clock.t += dt.timedelta(seconds=6)
        r.gw.poll()
    assert [(x["taken"], x["codes"]) for x in r.take_reports] == [(True, [])] + [(False, ["AUTO_UNCONFIRMED"])] * 2
