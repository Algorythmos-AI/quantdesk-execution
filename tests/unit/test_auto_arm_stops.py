"""Every stop counts from its own time (`auto_arm.marker`, `auto_arm.Chain`): a standing yes given before the last
stop never ends the suspension, whatever came between the two; and one stop that lasts is one stop, written once."""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET, parse_ts
from quantdesk_core.safety import DisarmReason

from quantdesk_execution import auto_arm, jobs
from quantdesk_execution.auto_arm import marker, night
from quantdesk_execution.reconcile import eod
from quantdesk_execution.risk import latches
from quantdesk_execution.risk.latches import durable_write
from unit import auto_arm_rig as proto
from unit.auto_arm_world import World
from unit.test_auto_arm_holes import next_night, take, taken_and_confirmed

Writes = list[tuple[str, dt.datetime]]


def clock(hh: int, mm: int, ss: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, 1, hh, mm, ss, tzinfo=ET)


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> Writes:
    """Every marker that reached the disk, in order."""
    out: Writes = []

    def counting(p: Path, text: str) -> None:
        durable_write(p, text)
        doc = json.loads(text)
        out.append((doc["code"], parse_ts(doc["ts"])))

    monkeypatch.setattr(marker, "durable_write", counting)
    return out


def yes(w: World) -> None:
    """The owner's standing yes, given now."""
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}


def polls(w: World, n: int = 20, every: float = 2) -> None:
    """Long enough for the marker to be judged against the yes (every 30 s)."""
    for _ in range(n):
        w.later(every)
        w.chain.step(None)


def unreadable(w: World) -> None:
    (w.control / "stop").write_text("x")
    w.touch()


def all_cleared(w: World) -> None:
    (w.control / "stop").unlink(missing_ok=True)
    w.kill_clear()


def read_only(w: World) -> Callable[[], None]:
    assert os.geteuid() != 0
    w.data.chmod(0o555)
    return lambda: w.data.chmod(0o755)


# ---- a yes between two stops ends nothing --------------------------------------------------------------------------
def _unreadable_yes_kill(w: World) -> None:
    w.at(11, 0)
    unreadable(w)
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("KILL_UNREADABLE", clock(11, 0))
    w.at(11, 1)
    yes(w)
    w.at(11, 3)
    w.kill(1)


def _only_a_yes_after_the_last_stop_ends_it(w: World) -> None:
    polls(w)
    assert w.marker().present and w.marker().code == "KILL_UNREADABLE"  # the first stop's code
    w.at(11, 6)
    yes(w)
    polls(w)
    assert not w.chain.suspended()


@pytest.mark.parametrize("restart", [False, True])
def test_stops_a_yes_between_an_unreadable_kill_folder_and_a_real_kill_ends_nothing(
    tmp_path: Path, restart: bool
) -> None:
    w = World(tmp_path)
    _unreadable_yes_kill(w)
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("KILL_UNREADABLE", clock(11, 3))
    if restart:
        w.at(11, 3, 30)
        w.start()
    w.at(11, 4)
    all_cleared(w)
    _only_a_yes_after_the_last_stop_ends_it(w)


@pytest.mark.parametrize("restart", [False, True])
def test_stops_the_same_when_the_second_stop_could_not_be_written_at_first(tmp_path: Path, restart: bool) -> None:
    w = World(tmp_path)
    _unreadable_yes_kill(w)
    writable = read_only(w)
    try:
        w.chain.step(None)
        assert (w.marker().code, w.marker().ts) == ("KILL_UNREADABLE", clock(11, 0))  # the old file, untouched
        assert w.chain._owed is not None and w.chain._owed[1] == clock(11, 3)
        assert w.pages == ["AUTO_SUSPEND_UNWRITTEN"]
    finally:
        writable()
    w.later(2)
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("KILL_UNREADABLE", clock(11, 3))  # its own time, not the repair's
    if restart:
        w.start()
    w.at(11, 4)
    all_cleared(w)
    _only_a_yes_after_the_last_stop_ends_it(w)


def test_stops_a_restart_with_the_second_stop_still_owed_and_in_force_finds_it_again(tmp_path: Path) -> None:
    w = World(tmp_path)
    _unreadable_yes_kill(w)
    writable = read_only(w)
    try:
        w.chain.step(None)
    finally:
        writable()
    w.at(11, 3, 30)
    w.start()
    w.chain.step(None)
    assert w.marker().ts == clock(11, 3, 30)
    w.at(11, 4)
    all_cleared(w)
    _only_a_yes_after_the_last_stop_ends_it(w)


def test_stops_one_while_the_api_is_out_counts_from_its_own_time(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("JOURNAL_FAILURE")
    answer = w.chain._auto_state

    def out() -> object:
        raise ConnectionError

    w.at(11, 1)
    yes(w)  # given, and not seen here: the api cannot be reached
    w.chain._auto_state = out
    polls(w)
    w.at(11, 3)
    w.chain.suspend("CLOCK_SKEW")
    polls(w)
    w.chain._auto_state = answer
    polls(w)
    assert (w.marker().code, w.marker().ts) == ("JOURNAL_FAILURE", clock(11, 3))
    yes(w)
    polls(w)
    assert not w.marker().present


def test_stops_the_clock_set_back_between_two_stops_never_takes_the_time_back(tmp_path: Path, writes: Writes) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("JOURNAL_FAILURE")
    w.at(10, 50)
    w.chain.suspend("CLOCK_SKEW")
    assert w.marker().ts == clock(11, 0) and len(writes) == 1
    w.at(10, 55)
    yes(w)
    polls(w)
    assert w.marker().present


def test_stops_a_later_stop_still_owed_is_not_lost_to_one_on_a_clock_set_back(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("JOURNAL_FAILURE")
    writable = read_only(w)
    try:
        w.at(11, 3)
        w.chain.suspend("CLOCK_SKEW")
    finally:
        writable()
    w.at(11, 2)
    w.chain.suspend("RECONCILE_MISMATCH")
    assert not w.chain._owed and w.marker().ts == clock(11, 3)


def test_stops_what_is_owed_keeps_the_first_code_and_the_latest_time(tmp_path: Path) -> None:
    w = World(tmp_path)
    writable = read_only(w)
    try:
        w.at(11, 0)
        w.chain.suspend("JOURNAL_FAILURE")
        w.at(11, 3)
        w.chain.suspend("CLOCK_SKEW")
        w.at(11, 2)
        w.chain.suspend("CONTRACT_MISMATCH")
        assert w.chain._owed == ("JOURNAL_FAILURE", clock(11, 3))
    finally:
        writable()
    w.at(11, 5)
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("JOURNAL_FAILURE", clock(11, 3))


def test_stops_a_yes_given_during_a_kill_does_not_outlive_the_kills_clearing(tmp_path: Path) -> None:
    """The clearing changes the kill folder, as a second kill set and cleared between two polls does: the two cannot
    be told apart, so both are a stop of that moment."""
    w = World(tmp_path)
    w.at(11, 0)
    w.kill(1)
    w.chain.step(None)
    w.at(11, 1)
    yes(w)
    w.at(11, 2)
    w.kill_clear()
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("KILL", clock(11, 2))
    polls(w)
    assert w.marker().present


def test_stops_the_end_of_day_verdict_moves_the_time_of_an_earlier_stop(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    marker.write(r.data, "LATCH", r.clock())
    proto.later(r, 60)
    jobs._suspend(r.gw, r.data, "RECONCILE_MISMATCH")
    assert (marker.read(r.data).code, marker.read(r.data).ts) == ("LATCH", r.clock())


# ---- one stop that lasts is written once ---------------------------------------------------------------------------
def _latch(w: World) -> None:
    w.latches.trip("unprotected", "standing", "TEST", w.t)


def _block(w: World) -> None:
    eod.write_block(w.data, eod.EodResult(w.t.date(), mismatches=["X"]))


LASTING = [("KILL", lambda w: w.kill(1)), ("KILL_UNREADABLE", unreadable), ("LATCH_UNPROTECTED", _latch),
           ("RECONCILE_MISMATCH", _block)]  # fmt: skip


@pytest.mark.parametrize(("code", "begin"), LASTING, ids=[c for c, _ in LASTING])
def test_stops_one_that_lasts_over_many_polls_is_written_once_at_its_beginning(
    tmp_path: Path, writes: Writes, code: str, begin: Callable[[World], None]
) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    begin(w)
    w.chain.step(None)
    polls(w, 300)
    assert writes == [(code, clock(11, 0))]


@pytest.mark.parametrize("begin", [_latch, _block], ids=["latch", "block"])
def test_stops_a_yes_given_while_a_latch_or_a_block_lasts_ends_it_once_it_is_gone(
    tmp_path: Path, begin: Callable[[World], None]
) -> None:
    """The usual evening: a stop of the day, and the owner's yes for the next night while it is still in force."""
    w = World(tmp_path)
    w.at(14, 0)
    begin(w)
    polls(w)
    w.at(20, 0)
    yes(w)
    polls(w)
    assert w.marker().present
    for p in (w.data / eod.BLOCK_FILE, w.data / "latches" / "unprotected.json", w.data / "latches" / "unprotected"):
        p.unlink(missing_ok=True)
    assert not w.latches.active(w.t.date())
    polls(w)
    assert not w.marker().present


def test_stops_a_second_latch_while_the_first_one_lasts_is_a_stop_of_its_own(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.latches.trip("day", w.t.date().isoformat(), "TEST", w.t)
    polls(w, 3)
    w.at(11, 30)
    _latch(w)
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("LATCH_DAY", clock(11, 30))


def test_stops_a_latch_that_ends_while_another_lasts_is_no_new_stop(tmp_path: Path, writes: Writes) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.latches.trip("day", w.t.date().isoformat(), "TEST", w.t)
    _latch(w)
    polls(w, 3)
    w.later(86400)  # the day's latch has ended
    polls(w, 3)
    assert len(writes) == 1


def test_stops_a_disarm_repeated_at_every_poll_is_written_once(tmp_path: Path, writes: Writes) -> None:
    w = World(tmp_path)
    for _ in range(100):
        w.later(2)
        w.chain.suspend("CONTRACT_MISMATCH")
        w.chain.step(None)
    assert len(writes) == 1


def test_stops_the_same_disarm_after_a_quiet_poll_is_a_stop_of_its_own(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("JOURNAL_FAILURE")
    polls(w, 2)
    w.at(11, 0, 6)
    w.chain.suspend("JOURNAL_FAILURE")
    assert w.marker().ts == clock(11, 0, 6)


def test_stops_the_same_disarm_a_while_later_with_no_poll_between_is_a_stop_of_its_own(tmp_path: Path) -> None:
    """A poll that never ends its round counts nothing: only a stop reported a moment ago is the same one."""
    w = World(tmp_path)
    w.at(10, 59)
    w.chain.step(None)
    w.at(11, 0)
    w.chain.suspend("JOURNAL_FAILURE")
    w.at(11, 3)
    w.chain.suspend("JOURNAL_FAILURE")
    assert w.marker().ts == clock(11, 3)


def test_stops_the_latch_disarm_after_a_broker_outage_is_still_the_same_latch(tmp_path: Path, writes: Writes) -> None:
    """The gateway judges the latches on a fresh view only: during an outage it reports none, and after it the same."""
    w = World(tmp_path)
    w.at(11, 0)
    _latch(w)
    w.chain.suspend("LATCH")
    polls(w, 30)
    w.chain.suspend("LATCH")
    polls(w, 3)
    assert {ts for _, ts in writes} <= {clock(11, 0), clock(11, 0, 2)}


def test_stops_a_marker_removed_by_hand_while_the_stop_lasts_is_written_again(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.kill(1)
    polls(w, 3)
    (w.data / marker.FILE).unlink()
    w.later(2)
    w.chain.step(None)
    assert (w.marker().code, w.marker().ts) == ("KILL", w.t)


def test_stops_a_kill_under_a_held_arming_is_not_written_at_every_poll_of_the_gateway(
    tmp_path: Path, writes: Writes
) -> None:
    r: Any = proto.rig(tmp_path)
    taken_and_confirmed(r)
    r.kill(1)
    proto.touch(r)
    r.gw.poll()
    begun = len(writes)
    for _ in range(50):
        proto.later(r, 2)
        r.gw.poll()
    assert 1 <= begun <= 2 and len(writes) == begun  # the kill, and the disarm it caused
    assert not r.gw.armed() and auto_arm.marker.read(r.data).code == "KILL"


def test_stops_a_clock_that_fails_or_loses_its_zone_owes_the_stop_until_a_good_one(tmp_path: Path) -> None:
    w = World(tmp_path)
    good = w.chain.now

    def broken() -> dt.datetime:
        raise RuntimeError("no clock")

    w.chain._polls = 1
    w.chain.now = lambda: dt.datetime(2026, 12, 1, 11, 0)
    w.chain.suspend("CLOCK_SKEW")
    assert w.chain._owed is not None and not w.marker().present
    w.chain.now = good
    w.at(11, 3)
    w.chain.suspend("CLOCK_SKEW")
    assert w.chain._owed is None and (w.marker().code, w.marker().ts) == ("CLOCK_SKEW", clock(11, 3))
    w.chain.now = broken
    w.chain.suspend("LATCH")
    assert w.chain.suspended()


def test_stops_the_same_disarm_in_a_process_that_never_polls_is_a_stop_of_its_own(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("JOURNAL_FAILURE")
    w.at(11, 0, 10)
    w.chain.suspend("JOURNAL_FAILURE")
    assert w.marker().ts == clock(11, 0, 10)


# ---- the night never ends on the disk while a stop is owed ----------------------------------------------------------
def _full(*_a: Any, **_k: Any) -> None:
    raise OSError(28, "No space left on device")


def _next_night_is_refused(r: Any) -> None:
    next_night(r)
    take(r)
    assert not r.gw.armed() and "AUTO_SUSPENDED" in r.gw.arm_refused


@pytest.mark.parametrize("end", ["restart", "window_end", "withdrawal"])
def test_stops_a_night_is_not_ended_on_the_disk_while_its_marker_is_owed(tmp_path: Path, end: str) -> None:
    """Only the marker's file cannot be written; the night's record can. The process is replaced before a repair: the
    next one must still find a night that was in force."""
    r: Any = proto.rig(tmp_path)
    taken_and_confirmed(r)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(marker, "durable_write", _full)
        if end == "restart":
            r.restart()
        else:
            r.gw.disarm(DisarmReason.CLOCK_SKEW)
        for i in range(3):
            if i == 1 and end == "window_end":
                r.clock.t = clock(16, 1)
            elif i == 1 and end == "withdrawal":
                r.arm_record = None
            proto.later(r, 2)
            r.beat()
            r.gw.poll()
        assert not marker.read(r.data).present and night.read(r.data).in_force
    r.restart()
    assert marker.read(r.data).code == "AUTO_RESTART"
    _next_night_is_refused(r)


def test_stops_a_refused_night_is_not_closed_on_the_disk_while_a_marker_is_owed(tmp_path: Path) -> None:
    w = World(tmp_path)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(marker, "durable_write", _full)
        w.chain.suspend("CLOCK_SKEW")
        raw, rec = w.record()
        codes = w.judge(raw, rec)
        assert codes == ["AUTO_SUSPENDED"]
        w.settle(codes)
        w.chain.step(None)
        assert w.night().in_force
    w.start()
    assert w.marker().code == "AUTO_RESTART"


def test_stops_the_nights_end_is_written_as_soon_as_the_marker_is(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(marker, "durable_write", _full)
        w.chain.suspend("CLOCK_SKEW")
        w.chain.step(rec)
        w.later(2)
        w.chain.step(None)
        assert w.night().status == night.TAKEN and w.chain._night.status == night.ENDED
    w.later(2)
    w.chain.step(None)
    assert w.marker().code == "CLOCK_SKEW" and w.night().status == night.ENDED


# ---- a latch under a held arming ------------------------------------------------------------------------------------
@pytest.mark.parametrize("trade", [False, True])
@pytest.mark.parametrize("kind", ["database_lost", "unprotected"])
def test_stops_a_latch_tripped_under_an_automatic_arming_names_itself_in_the_marker_and_lets_the_arming_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, trade: bool
) -> None:
    """The gateway disarms with its one reason for every latch; the marker says which latch it was."""
    if kind not in latches.STANDING:  # the lease database's latch comes with its own change
        monkeypatch.setattr(latches, "STANDING", (*latches.STANDING, kind))
    r: Any = proto.rig(tmp_path)
    taken_and_confirmed(r)
    if trade:
        r.entered(qty=1)
    r.gw.latches.trip(kind, "standing", kind.upper(), r.clock())
    proto.later(r, 2)
    r.beat()
    r.gw.poll()
    assert not r.gw.armed() and r.disarm_reports[-1]["reason_code"] == "LATCH"
    assert marker.read(r.data).code == f"LATCH_{kind.upper()}"
    _next_night_is_refused(r)


# ---- a yes this process has seen is older than every stop that comes after it ----------------------------------------
@pytest.mark.parametrize("back_min", [0, 5, 15])
def test_stops_the_old_yes_never_clears_a_newer_stop_when_the_clock_was_set_back_between_them(
    tmp_path: Path, back_min: int
) -> None:
    r: Any = proto.rig(tmp_path)
    r.auto["granted_at"] = given = (r.clock() - dt.timedelta(minutes=10)).isoformat()
    taken_and_confirmed(r)
    proto.later(r, -60 * back_min)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    assert marker.read(r.data).ts == max(r.clock(), parse_ts(given))
    for _ in range(40):
        proto.later(r, 2)
        r.beat()
        r.gw.poll()
    assert marker.read(r.data).present
    _next_night_is_refused(r)


def test_stops_a_yes_from_an_api_clock_that_is_ahead_does_not_clear_a_later_stop(tmp_path: Path) -> None:
    """Seen with the poll's own read of the arming, long before any judgement or clearing asks for it."""
    w = World(tmp_path)
    w.chain._at_hand = lambda: w.auto
    w.at(11, 0)
    w.auto = {**w.auto, "granted_at": clock(11, 0, 4).isoformat()}
    w.chain.step(None)
    w.later(2)
    w.chain.suspend("CLOCK_SKEW")
    assert w.marker().ts == clock(11, 0, 4)
    polls(w)
    assert w.marker().present
    yes(w)
    polls(w)
    assert not w.marker().present


def test_stops_a_yes_first_read_in_the_poll_of_the_stop_is_older_than_it(tmp_path: Path) -> None:
    """It came with the arming of the stop's own poll and is nowhere on the disk yet; the api's clock is ahead."""
    w = World(tmp_path)
    w.chain._at_hand = lambda: w.auto
    w.at(11, 0)
    w.chain.step(None)
    w.auto = {**w.auto, "granted_at": clock(11, 0, 9).isoformat()}
    w.later(2)
    w.chain.suspend("CLOCK_SKEW")
    assert w.marker().ts == clock(11, 0, 9)


@pytest.mark.parametrize("auto", [None, "x", {}, {"granted_at": "soon"}, {"granted_at": 5}])
def test_stops_a_state_with_no_readable_yes_leaves_the_stops_own_time(tmp_path: Path, auto: Any) -> None:
    w = World(tmp_path)
    w.chain._at_hand = lambda: auto
    w.at(11, 0)
    w.chain.suspend("CLOCK_SKEW")
    assert w.marker().ts == clock(11, 0)
