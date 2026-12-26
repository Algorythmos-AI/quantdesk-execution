"""The first automatic night and the owner's own disarm at the console (the owner's rule of 25 Dec 2026: a clean first
night has no disarm and no kill). Such a night does not pass, also when the trade before it was perfect: it stays the
one-contract test, `pending`, with no fault page and no marker, because it was his act. A revoke after the noted take is
not a disarm. What this service cannot know (the api was not read at the end of the session) does not pass either.

The night's record keeps it (`owner_disarmed`). The journal's `disarm` rows are this service's own disarms and nothing else:
whoever scores the night reads each one as a fault."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from quantdesk_execution import jobs
from quantdesk_execution.auto_arm import clean, first_night, marker, night
from quantdesk_execution.risk.latches import durable_write
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _first_night, _polls, _stopped_out, enter, taken_and_confirmed

HELD = "OWNER_DISARMED"
NOT_KNOWN = "NOT_SEEN_TO_ITS_END"


def _at(r: Any, h: int, m: int, s: int = 0) -> None:
    r.clock.t = r.clock.t.astimezone(ET).replace(hour=h, minute=m, second=s, microsecond=0)


def _disarms(r: Any, *, new_yes: bool = False) -> None:
    """At the console: the api serves no arming, and the standing yes is over (or a new one was given since)."""
    r.arm_record = None
    r.auto = {**r.auto, "granted": new_yes}
    if new_yes:
        r.auto["granted_at"] = r.clock().isoformat()


def _close(r: Any) -> None:
    """The polls over the session's end: up to it every two seconds, and the api serves no arming from then on."""
    _at(r, 15, 59, 50)
    _polls(r, 4)
    _at(r, 16, 0)
    r.arm_record = None
    _polls(r, 3)


def _job(r: Any) -> dict[str, Any]:
    _at(r, 16, 45)
    r.build(job=True)
    r.pages.clear()
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    return next(f for e, f in reversed(r.logs) if e == "auto_night")


def _rows(r: Any) -> list[dict[str, Any]]:
    """Every `disarm` row of the night (the journal's first line is one of the day before)."""
    return [x for x in r.journal.records() if x.get("type") == "disarm" and x["ts"] >= "2026-12-01"]


def _his(r: Any) -> bool:
    return night.read(r.data).owner_disarmed


def _held(r: Any, got: dict[str, Any], why: str = HELD) -> None:
    assert got["judged"] and got["clean"] and got["held"] == [why] and got["reasons"] == []
    assert first_night.pending(r.data) and not marker.read(r.data).present
    assert clean.NOT_CLEAN not in r.pages and "AUTO_NIGHT_UNWRITTEN" not in r.pages


@pytest.mark.parametrize("new_yes", [False, True])
@pytest.mark.parametrize("when", ["before_the_trade", "with_the_trade_open", "after_it_closed", "then_a_restart"])
def test_owner_stop_a_first_night_he_disarmed_does_not_pass_and_is_no_fault(
    tmp_path: Path, when: str, new_yes: bool
) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    doc: Any = None
    if when == "with_the_trade_open":
        doc, res = enter(r, "ABC")
        assert res.status == "accepted"
        r.b.fill(r.trade(doc).entry_cid, "20.00")
        _polls(r, 2)
    elif when != "before_the_trade":
        _stopped_out(r)
    _at(r, 11, 0)
    _disarms(r, new_yes=new_yes)
    _polls(r, 2)
    assert not r.gw.armed() and night.read(r.data).status == night.ENDED and _his(r)
    if doc is not None:
        r.b.fill(r.b.resting_stops("ABC")[0].id, "18.99")
        _polls(r, 3)
    if when == "then_a_restart":
        r.restart()
        _polls(r, 2)
    _close(r)
    assert _his(r) and _rows(r) == []
    assert r.disarm_reports == []  # the api did it: there is nothing to tell
    got = _job(r)
    _held(r, got)
    assert got["traded"] is (when != "before_the_trade")


@pytest.mark.parametrize("arms_again", [False, True])
def test_owner_stop_his_disarm_leaves_no_disarm_row_in_the_journal(tmp_path: Path, arms_again: bool) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    before = [x for x in r.journal.records() if x.get("type") == "disarm"]
    _at(r, 11, 0)
    _disarms(r)
    if arms_again:
        r.arm_record = r.arm_doc(env="paper", issued_at=r.clock().isoformat())
    _polls(r, 3)
    assert _his(r) and r.gw.armed() is arms_again
    _close(r)
    _job(r)
    assert [x for x in r.journal.records() if x.get("type") == "disarm"] == before and _rows(r) == []


def test_owner_stop_a_perfect_night_he_left_alone_passes(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _close(r)
    got = _job(r)
    assert got["clean"] and got["traded"] and "held" not in got and not _his(r) and _rows(r) == []
    assert not first_night.pending(r.data)


def test_owner_stop_a_revoke_after_the_noted_take_is_not_a_disarm(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _at(r, 11, 0)
    r.auto = {**r.auto, "granted": False}  # the api goes on serving the arming to its end
    _polls(r, 3)
    assert r.gw.armed()
    _close(r)
    got = _job(r)
    assert got["clean"] and "held" not in got and not _his(r) and not first_night.pending(r.data)


def test_owner_stop_with_the_api_unreachable_from_then_to_the_job_is_not_known(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _at(r, 11, 0)
    r.arm_down = True
    _disarms(r)
    _polls(r, 3)
    _close(r)
    assert not _his(r) and night.read(r.data).status == night.ENDED
    _held(r, _job(r), NOT_KNOWN)


@pytest.mark.parametrize("back", [(16, 0, 1), (16, 20, 0)])
def test_owner_stop_an_api_back_after_the_close_tells_nothing_of_the_time_before(tmp_path: Path, back: Any) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _at(r, 15, 59, 50)
    _polls(r, 1)
    r.arm_down = True
    _polls(r, 3)
    r.arm_record = None
    _at(r, *back)
    r.arm_down = False
    _polls(r, 3)
    _held(r, _job(r), NOT_KNOWN)


def test_owner_stop_an_api_unreachable_for_a_while_in_the_session_costs_nothing(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    r.arm_down = True
    _polls(r, 30)
    r.arm_down = False
    _polls(r, 2)
    _close(r)
    assert "held" not in _job(r) and not first_night.pending(r.data)


@pytest.mark.parametrize("he", [False, True])
def test_owner_stop_a_first_read_lost_after_the_close_is_not_known(tmp_path: Path, he: bool) -> None:
    """Served three seconds before the end, and nothing after it could be read: he may have disarmed in between."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _at(r, 15, 59, 57)
    _polls(r, 1)
    if he:
        _disarms(r)
    _at(r, 16, 0)
    r.arm_down = True
    _polls(r, 3)
    assert not _his(r)
    _held(r, _job(r), NOT_KNOWN)


def test_owner_stop_a_read_lost_after_the_night_was_ended_costs_nothing(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _close(r)
    r.arm_down = True
    _polls(r, 3)
    assert "held" not in _job(r) and not first_night.pending(r.data)


@pytest.mark.parametrize(("ahead_s", "early"), [(1, False), (5, False), (6, True)])
def test_owner_stop_the_apis_clock_may_be_five_seconds_ahead_at_the_close(
    tmp_path: Path, ahead_s: int, early: bool
) -> None:
    """The api serves none a little before this clock says 16:00: that is the window's end, while his yes still stands."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _at(r, 15, 59, 50)
    _polls(r, 1)
    _at(r, 15, 59, 60 - ahead_s)
    r.arm_record = None
    _polls(r, 1, 0)
    _at(r, 16, 0)
    _polls(r, 2)
    assert _his(r) is early
    assert _job(r).get("held", []) == ([HELD] if early else []) and first_night.pending(r.data) is early


def test_owner_stop_an_end_a_second_early_with_the_yes_already_revoked_is_not_known(tmp_path: Path) -> None:
    """The api's clock, or his disarm: with no yes standing before either, nothing tells them apart."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    r.auto = {**r.auto, "granted": False}
    _at(r, 15, 59, 57)
    _polls(r, 1)
    r.arm_record = None
    _polls(r, 1, 0)
    _at(r, 16, 0)
    _polls(r, 2)
    assert not _his(r)
    _held(r, _job(r), NOT_KNOWN)


def test_owner_stop_a_disarm_in_the_last_seconds_does_not_pass(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _at(r, 15, 59, 55)
    _polls(r, 1)
    _disarms(r)
    _polls(r, 1)
    _at(r, 16, 0)
    _polls(r, 2)
    _held(r, _job(r), NOT_KNOWN)


@pytest.mark.parametrize(("frozen", "revoked"), [(False, True), (True, True), (True, False)])
def test_owner_stop_a_service_that_stood_still_over_the_close_knows_only_by_the_yes(
    tmp_path: Path, frozen: bool, revoked: bool
) -> None:
    """The same yes still stands: no disarm since. With the yes revoked before, only a read near the end can say so."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    r.auto = {**r.auto, "granted": not revoked}
    _at(r, 15, 59, 29) if frozen else _at(r, 15, 59, 30)
    _polls(r, 1, 0)
    _at(r, 16, 0, 1)
    r.arm_record = None
    _polls(r, 2)
    known = not frozen or not revoked
    assert _job(r).get("held", []) == ([] if known else [NOT_KNOWN]) and first_night.pending(r.data) is not known


def test_owner_stop_his_own_arming_after_it_is_not_touched_by_it(tmp_path: Path) -> None:
    """Disarmed and armed again by hand between two polls: the night's record keeps the disarm, over a restart too."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _at(r, 11, 0)
    r.arm_record = r.arm_doc(env="paper", issued_at=r.clock().isoformat())
    _polls(r, 2)
    assert r.gw.armed() and _his(r) and not night.read(r.data).seen_out
    r.restart()
    r.verify_pager()
    _polls(r, 3)
    assert r.gw.armed(), (r.gw.disarmed, r.gw.arm_refused)
    assert _his(r) and _rows(r) == []


def test_owner_stop_an_answer_that_is_no_arming_is_on_the_disk_at_once_and_written_once(tmp_path: Path) -> None:
    """The api serves something else, which cannot be read as an arming: the automatic one stays in force here until its
    end, and the disarm does not wait for that."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    r.arm_record = {
        **r.arm_doc(env="paper", issued_at=(r.clock() + dt.timedelta(seconds=1)).isoformat()),
        "actor": None,
    }
    _polls(r, 1)
    seen = (r.data / night.FILE).read_bytes()
    assert r.gw.arm_refused == ["ARM_INVALID"] and night.read(r.data).status == night.TAKEN and _his(r)
    _polls(r, 5)
    assert (r.data / night.FILE).read_bytes() == seen
    r.restart()  # a restart under an automatic arming is a fault as ever
    assert _his(r) and marker.read(r.data).code == "AUTO_RESTART" and _rows(r) == []


def test_owner_stop_an_arming_of_his_that_is_refused_ends_the_night_at_that_poll(tmp_path: Path) -> None:
    """The api serves his new arming, so the automatic one is over, whatever this service has against his."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    r.arm_record = r.arm_doc(env="live", issued_at=(r.clock() + dt.timedelta(seconds=1)).isoformat())
    _polls(r, 1)
    seen = (r.data / night.FILE).read_bytes()
    assert "ENV_MISMATCH" in r.gw.arm_refused and night.read(r.data).status == night.ENDED and _his(r)
    _polls(r, 5)
    assert (r.data / night.FILE).read_bytes() == seen
    r.restart()  # no automatic arming is in force any more: no fault
    _polls(r, 2)
    assert _his(r) and not marker.read(r.data).present and _rows(r) == []


@pytest.mark.parametrize("what", ["fault", "kill"])
def test_owner_stop_a_stop_of_the_services_own_is_still_a_fault(tmp_path: Path, what: str) -> None:
    """The api serves none because this service disarmed: that is no act of his at the console."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    if what == "fault":
        r.gw.disarm("CLOCK_SKEW")
    else:
        r.kill(1)
        proto.touch(r)
    _polls(r, 2)
    _disarms(r)
    _polls(r, 2)
    _close(r)
    assert not _his(r) and len(_rows(r)) == 1
    got = _job(r)
    assert (
        not got["clean"]
        and "held" in got
        and got["held"] != [HELD]
        and "DISARMED" in got["reasons"]
        and clean.NOT_CLEAN in r.pages
    )
    assert marker.read(r.data).present and first_night.pending(r.data)


def test_owner_stop_a_fault_outranks_his_disarm(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    _disarms(r)
    _polls(r, 2)
    r.gw.disarm("CLOCK_SKEW")
    assert _his(r) and night.read(r.data).suspended  # the marker's write keeps both
    _polls(r, 2)
    _close(r)
    got = _job(r)
    assert (
        not got["clean"]
        and "DISARMED" in got["reasons"]
        and got["held"] == [HELD]
        and marker.read(r.data).present
        and clean.NOT_CLEAN in r.pages
    )


def test_owner_stop_a_take_the_api_never_noted_is_not_disarmed_by_him(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    r.take_answer = (None, ())
    proto.issue(r)
    r.gw.poll()
    _disarms(r)
    _polls(r, 3)
    assert not _his(r) and night.read(r.data).status == night.DROPPED


def test_owner_stop_of_his_own_arming_is_not_kept(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    r.arm(env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed()
    _disarms(r)
    _polls(r, 3)
    assert not r.gw.armed() and not _his(r) and _rows(r) == []


@pytest.mark.parametrize("fails", [1, 2])
def test_owner_stop_a_record_that_cannot_be_written_is_a_night_that_does_not_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: int
) -> None:
    """One write lost: the night's end brings it. Both lost: the record says neither that it ended nor that it was seen."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    left = [None] * fails

    def full(p: Path, text: str) -> None:
        if p.name == night.FILE and left:
            left.pop()
            raise OSError(28, "no space")
        durable_write(p, text)

    monkeypatch.setattr("quantdesk_execution.auto_arm.night.durable_write", full)
    _disarms(r)
    _polls(r, 1)
    assert left == [] and r.gw.arming is None and not night.read(r.data).seen_out
    assert _his(r) is (fails == 1) and "AUTO_NIGHT_UNWRITABLE" in r.pages
    _close(r)
    got = _job(r)
    if fails == 1:
        _held(r, got)
    else:
        assert got["reasons"] == ["NIGHT_NOT_ENDED"] and got["held"] == [NOT_KNOWN] and first_night.pending(r.data)


def _tomorrow(r: Any) -> None:
    r.clock.t = (r.clock.t + dt.timedelta(days=1)).astimezone(ET).replace(hour=9, minute=47, second=50)
    r.verify_pager()
    _polls(r, 2)
    r.auto = {**r.auto, "granted": True, "granted_at": r.clock().isoformat()}
    _polls(r, 2)
    taken_and_confirmed(r)


def test_owner_stop_the_next_night_is_judged_on_its_own(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _disarms(r)
    _polls(r, 2)
    _tomorrow(r)
    _stopped_out(r)
    _close(r)
    got = _job(r)
    assert got["clean"] and got["traded"] and "held" not in got and not first_night.pending(r.data)


def test_owner_stop_a_state_that_cannot_be_looked_at_stops_no_poll(tmp_path: Path) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    r.chain._at_hand = lambda: 1 / 0
    _close(r)
    n = night.read(r.data)
    assert n.status == night.ENDED and not n.seen_out
