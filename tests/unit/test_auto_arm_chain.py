"""The chain between the take and the close (`auto_arm.Chain.step`, `suspend`, `entry_codes`, `cap_qty`): every
stop writes the suspended marker, armed or not; the confirm lock and its 09:59 deadline; the first night's one
contract and one entry; the marker's repair when it could not be written, and its clearing by a later standing yes."""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillFiles

from quantdesk_execution import auto_arm
from quantdesk_execution.auto_arm import first_night, marker, night
from quantdesk_execution.reconcile import eod
from unit.auto_arm_rig import lift
from unit.auto_arm_world import ENGINES, SHA, T, World


# ---- the confirm lock ------------------------------------------------------------------------------------------------
def test_chain_every_entry_is_refused_until_the_confirmation_is_valid(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    for _ in range(3):
        w.later(2)
        assert w.chain.step(rec) is None
        assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    w.confirm()
    w.later(1)
    assert w.chain.entry_codes(rec) == []  # at the entry itself: it does not wait for the next poll
    assert w.night().confirmed and w.night().status == night.TAKEN


@pytest.mark.parametrize(
    "over",
    [{"figures_sha256": "cd" * 32}, {"ny_date": "2026-11-30"}, {"schema": "quantdesk-infra/arm-decision@1"},
     {"ts": "2026-12-01T09:59:00-05:00"}, {"ts": "2026-11-30T09:50:00-05:00"}],
)  # fmt: skip
def test_chain_a_confirmation_that_is_not_valid_confirms_nothing(tmp_path: Path, over: dict[str, Any]) -> None:
    w = World(tmp_path)
    rec = w.take()
    w.later(10)
    w.confirm(**over)
    w.later(1)
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]


def test_chain_the_confirmation_is_checked_against_the_hash_the_arming_was_taken_with(tmp_path: Path) -> None:
    """The api's state gave the hash at the take. What it says later does not move the lock."""
    w = World(tmp_path)
    rec = w.take()
    w.auto = {**w.auto, "grant_figures_sha256": "cd" * 32}
    w.later(5)
    w.confirm(figures_sha256="cd" * 32)
    assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    w.confirm()  # the hash of the take
    assert w.chain.entry_codes(rec) == []
    assert w.night().figures_sha256 == SHA


def test_chain_no_confirmation_by_0959_drops_the_arming_with_no_marker(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    w.at(9, 58, 59)
    assert w.chain.step(rec) is None
    w.at(9, 59, 0)
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.night().status == night.DROPPED
    assert not w.marker().present and "AUTO_SUSPEND_UNWRITTEN" not in w.pages
    w.later(2)
    assert w.chain.step(None) is None  # the gateway let it go
    assert w.night().status == night.DROPPED  # and that is not "ended"
    assert w.chain.entry_codes(None) == []


def test_chain_a_dropped_arming_stays_dropped_even_if_the_gateway_still_holds_it(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    w.at(9, 59, 30)
    assert w.chain.step(rec) == auto_arm.DROP
    w.confirm(ts="2026-12-01T09:58:00-05:00")  # a file that appears afterwards changes nothing
    w.later(2)
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]


def test_chain_a_confirmed_arming_is_not_dropped_at_the_deadline(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    for hh, mm in ((9, 59), (10, 30), (15, 59)):
        w.at(hh, mm)
        assert w.chain.step(rec) is None
        assert w.chain.entry_codes(rec) == []
    assert w.night().status == night.TAKEN


def test_chain_a_confirmation_that_goes_away_locks_entries_again_but_does_not_drop(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    (w.decisions / "2026-12-01.confirm.json").unlink()
    w.at(10, 15)
    assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    assert w.chain.step(rec) is None


def test_chain_no_decisions_folder_configured_never_confirms_and_drops_at_the_deadline(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.chain.decisions_dir = None
    rec = w.take()
    w.confirm()
    assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    w.at(9, 59, 1)
    assert w.chain.step(rec) == auto_arm.DROP


def test_chain_the_owners_own_arming_is_exempt(tmp_path: Path) -> None:
    w = World(tmp_path)
    owner = w.owner_record()
    w.trade_file()
    w.at(10, 30)
    assert w.chain.step(owner) is None
    assert w.chain.entry_codes(owner) == [] and w.chain.cap_qty(owner, 10) == 10
    assert not w.marker().present and w.night().status is None


def test_chain_an_automatic_arming_this_chain_never_took_is_never_confirmed(tmp_path: Path) -> None:
    """Whatever arming the gateway holds, a chain that did not take it does not unlock it."""
    w = World(tmp_path)
    _raw, rec = w.record()
    w.confirm()
    assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    assert w.chain.cap_qty(rec, 10) == 10 and w.chain.step(rec) is None


# ---- the window's end and the owner's withdrawal: no marker ---------------------------------------------------------
def test_chain_the_end_of_the_window_ends_the_night_with_no_marker(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.taken_and_confirmed()
    w.at(16, 0, 1)
    assert w.chain.step(None) is None
    assert w.night().status == night.ENDED and not w.marker().present
    w.start()  # and a restart after it finds nothing in force
    assert not w.marker().present


# ---- every stop writes the marker, armed or not ---------------------------------------------------------------------
def test_chain_every_disarm_writes_the_marker_with_its_code_and_time(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("RECONCILE_MISMATCH")
    m = w.marker()
    assert m.present and m.code == "RECONCILE_MISMATCH" and m.ts == w.t


def test_chain_a_kill_writes_the_marker_with_no_arming_at_all(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(3, 0)  # at any hour
    w.touch()
    w.start()
    assert w.chain.step(None) is None and not w.marker().present
    w.later(5)
    w.kill(1)
    assert w.chain.step(None) is None
    assert w.marker().present and w.marker().code == "KILL"


def test_chain_a_kill_set_and_cleared_between_two_polls_still_writes_the_marker(tmp_path: Path) -> None:
    w = World(tmp_path)
    assert w.chain.step(None) is None
    w.later(1)
    w.kill(2, "options_clone")
    w.kill_clear()
    KillFiles(w.control, "options_clone", engines=ENGINES).clear("engine", "host", "HOST", w.t)
    w.touch()
    assert not any(p.name in (*ENGINES, "ROOT") for p in w.control.iterdir())  # no kill file is left
    assert w.chain.step(None) is None
    assert w.marker().present and w.marker().code == "KILL"


def test_chain_a_kill_under_the_automatic_arming_asks_the_gateway_to_disarm(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    w.later(30)
    w.kill(1)
    assert w.chain.step(rec) == auto_arm.KILL
    assert w.marker().code == "KILL"
    w.later(2)
    assert w.chain.step(rec) == auto_arm.KILL  # for as long as it is in force


def test_chain_a_kill_between_the_take_and_the_confirmation_disarms_before_anything_else(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    w.later(3)
    w.kill(1)
    w.confirm()
    assert w.chain.step(rec) == auto_arm.KILL


def test_chain_a_kill_under_the_owners_arming_writes_the_marker_and_leaves_the_arming_alone(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.later(5)
    w.kill(1)
    assert w.chain.step(w.owner_record()) is None
    assert w.marker().present


def _folder_gone(w: World) -> None:
    w.control.rename(w.tmp / "gone")


def _stray_file(w: World) -> None:
    (w.control / "stop").write_text("x")


def _garbled_kill(w: World) -> None:
    (w.control / "ROOT").write_text("{")


UNREADABLE_KILLS = [_folder_gone, _stray_file, _garbled_kill]


@pytest.mark.parametrize("make", UNREADABLE_KILLS)
def test_chain_a_kill_folder_that_cannot_be_read_stops_as_a_fault_not_as_the_owners_kill(
    tmp_path: Path, make: Callable[[World], None]
) -> None:
    w = World(tmp_path)
    arming = w.taken_and_confirmed()
    make(w)
    for _ in range(2):
        assert w.chain.step(arming) == auto_arm.KILL_UNREADABLE
    assert w.marker().code == "KILL_UNREADABLE"


@pytest.mark.parametrize("engine", [None, "options_clone"])
@pytest.mark.parametrize("make", [_stray_file, _garbled_kill])
def test_chain_a_real_kill_beside_something_unreadable_is_the_owners_kill(
    tmp_path: Path, make: Callable[[World], None], engine: str | None
) -> None:
    """State 1 is also what the kill reader answers for a file it cannot read: the kill's own file decides."""
    w = World(tmp_path)
    arming = w.taken_and_confirmed()
    if make is _garbled_kill and engine is None:
        engine = ENGINES[0]  # the garbled file is the root's own
    w.kill(1, engine)
    make(w)
    assert w.chain.step(arming) == auto_arm.KILL
    assert w.marker().code == "KILL"


@pytest.mark.parametrize("make", UNREADABLE_KILLS)
def test_chain_a_real_kill_after_an_unreadable_folder_asks_for_the_owners_disarm_and_the_first_code_stands(
    tmp_path: Path, make: Callable[[World], None]
) -> None:
    w = World(tmp_path)
    arming = w.taken_and_confirmed()
    make(w)
    assert w.chain.step(arming) == auto_arm.KILL_UNREADABLE
    if make is _folder_gone:
        (w.tmp / "gone").rename(w.control)
    first = w.marker()
    w.later(2)
    w.kill(1, ENGINES[0])
    assert w.chain.step(arming) == auto_arm.KILL
    assert w.marker().code == first.code == "KILL_UNREADABLE" and w.marker().ts == w.t  # its own time


@pytest.mark.parametrize("make", UNREADABLE_KILLS)
def test_chain_the_repair_of_an_unreadable_kill_folder_is_never_taken_for_a_kill_of_the_owner(
    tmp_path: Path, make: Callable[[World], None]
) -> None:
    """Taking the bad file away changes the folder's time, as a kill set and cleared does. With no kill seen, and
    none that could have been seen, that is still the same fault. The next change is a kill again."""
    w = World(tmp_path)
    arming = w.taken_and_confirmed()
    make(w)
    assert w.chain.step(arming) == auto_arm.KILL_UNREADABLE
    if make is _folder_gone:
        (w.tmp / "gone").rename(w.control)
    else:
        for name in ("stop", "ROOT"):
            (w.control / name).unlink(missing_ok=True)
        w.touch()
    assert w.chain.step(arming) != auto_arm.KILL
    assert w.chain.step(arming) is None and w.marker().code == "KILL_UNREADABLE"
    w.touch(w.t + dt.timedelta(seconds=5))
    assert w.chain.step(arming) == auto_arm.KILL


def test_chain_a_start_that_cannot_read_the_kill_folder_suspends_even_when_the_first_poll_can(tmp_path: Path) -> None:
    """What happened in the folder before this start can never be known."""
    w = World(tmp_path)
    w.control.rename(tmp_path / "gone")
    w.start()
    (tmp_path / "gone").rename(w.control)
    assert w.chain.step(None) is None
    assert w.marker().code == "KILL_UNREADABLE"


@pytest.mark.parametrize("kind", ["day", "week", "correlated", "unprotected", "stop_slippage"])
def test_chain_every_latch_writes_the_marker_armed_or_not(tmp_path: Path, kind: str) -> None:
    w = World(tmp_path)
    w.at(12, 0)
    assert w.chain.step(None) is None and not w.marker().present
    day = w.t.date()
    key = {
        "day": day.isoformat(),
        "correlated": day.isoformat(),
        "week": f"{day.isocalendar()[0]}-W{day.isocalendar()[1]:02d}",
    }
    w.latches.trip(kind, key.get(kind, "standing"), "TEST", w.t)
    assert w.latches.active(day), "the latch is not in force: the test's key is wrong"
    w.chain.step(None)
    assert w.marker().present and w.marker().code == f"LATCH_{kind.upper()}"  # the latch's kind, as free text


def test_chain_a_latch_file_that_cannot_be_read_writes_the_marker(tmp_path: Path) -> None:
    w = World(tmp_path)
    (w.data / "latches").mkdir(exist_ok=True)
    (w.data / "latches" / "day").write_text("{")
    if not w.latches.active(w.t.date()):
        pytest.fail("the unreadable latch file is not where the latches look")
    w.chain.step(None)
    assert w.marker().code == "LATCH_DAY_UNREADABLE"


def test_chain_the_marker_outlives_the_latch(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.latches.trip("day", w.t.date().isoformat(), "TEST", w.t)
    w.chain.step(None)
    w.later(8 * 86400)
    assert not w.latches.active(w.t.date())
    w.chain.step(None)
    m = w.marker()
    assert m.present and m.ts == T  # the first stop's time, still


# ---- a marker that could not be written ------------------------------------------------------------------------------
def test_chain_a_marker_that_cannot_be_written_is_owed_paged_and_written_at_a_later_poll(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    w = World(tmp_path)
    w.at(11, 0)
    stop_at = w.t
    w.data.chmod(0o555)
    try:
        w.chain.suspend("LATCH")
        w.chain.suspend("JOURNAL_FAILURE")
        assert w.pages == ["AUTO_SUSPEND_UNWRITTEN"]  # once
        assert w.chain.suspended() and not w.marker().present
        w.later(2)
        w.chain.step(None)
        assert not w.marker().present
    finally:
        w.data.chmod(0o755)
    w.later(2)
    w.chain.step(None)
    m = w.marker()
    assert m.present and m.code == "LATCH" and m.ts == stop_at  # the first stop, at its own time


def test_chain_no_automatic_arming_is_taken_while_a_marker_is_owed(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    w = World(tmp_path)
    w.data.chmod(0o555)
    try:
        w.chain.suspend("LATCH")
    finally:
        w.data.chmod(0o755)
    marker_write = marker.write

    def full_disk(*_a: Any, **_k: Any) -> None:
        raise OSError(28, "No space left on device")

    marker.write = full_disk
    try:
        raw, rec = w.record()
        assert w.judge(raw, rec) == ["AUTO_SUSPENDED"]
    finally:
        marker.write = marker_write


def test_chain_suspend_never_raises_whatever_fails(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.chain.now = lambda: dt.datetime(2026, 12, 1, 11, 0)  # a clock that lost its zone
    w.chain.suspend("LATCH")
    assert w.chain.suspended()


# ---- the owner switches it on again ---------------------------------------------------------------------------------
def test_chain_a_later_standing_yes_clears_the_marker_at_a_poll(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("RECONCILE_MISMATCH")
    for _ in range(2):  # the first poll that reads the api after the stop still finds the old yes
        w.later(40)
        w.chain.step(None)
    assert w.marker().present  # the yes of the evening before is older than the stop
    w.later(3600)
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    w.later(60)
    w.chain.step(None)
    assert not w.marker().present
    assert ("auto_arm_marker_cleared", {"code": "RECONCILE_MISMATCH"}) in w.logs


def test_chain_the_api_is_not_asked_while_nothing_is_suspended_and_not_at_every_poll(tmp_path: Path) -> None:
    w = World(tmp_path)
    asked: list[int] = []
    state = w.chain._auto_state

    def counting() -> object:
        asked.append(1)
        return state()

    w.chain._auto_state = counting
    for _ in range(5):
        w.later(2)
        w.chain.step(None)
    assert asked == []
    w.chain.suspend("LATCH")
    for _ in range(10):
        w.later(2)
        w.chain.step(None)
    assert len(asked) == 1


@pytest.mark.parametrize("content", ["", "{", '{"code": "X"}'])
def test_chain_a_marker_with_no_readable_time_is_never_cleared_and_the_api_is_not_asked(
    tmp_path: Path, content: str
) -> None:
    w = World(tmp_path)
    (w.data / marker.FILE).write_text(content)
    w.auto = {**w.auto, "granted_at": (w.t + dt.timedelta(days=1)).isoformat()}
    asked: list[int] = []

    def counting() -> object:
        asked.append(1)
        return w.auto

    w.chain._auto_state = counting
    w.later(120)
    w.chain.step(None)
    assert asked == [] and (w.data / marker.FILE).read_text() == content


def test_chain_the_marker_is_not_cleared_while_a_kill_or_a_latch_is_in_force(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.later(5)
    w.kill(1)
    w.chain.step(None)
    w.later(100)
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    w.later(100)
    w.chain.step(None)
    assert w.marker().present
    for _ in range(3):  # the first yes is taken for one from before the stop; a later one is not
        w.auto = {**w.auto, "granted_at": w.t.isoformat()}
        w.later(100)
        w.chain.step(None)
        assert w.marker().present
    w.kill_clear()
    w.chain.step(None)  # the clearing of the kill is itself a change of the kill folder
    assert w.marker().present
    w.later(100)
    w.chain.step(None)
    assert w.marker().present  # and a stop of its own time: the yes given during the kill is older
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    w.later(100)
    w.chain.step(None)
    assert not w.marker().present  # the kill is gone and the yes is later than the last stop


def test_chain_an_api_that_cannot_be_read_clears_nothing(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.chain.suspend("LATCH")

    def down() -> object:
        raise ConnectionError

    w.chain._auto_state = down
    w.later(100)
    w.chain.step(None)
    assert w.marker().present


# ---- the first night ------------------------------------------------------------------------------------------------
def test_chain_first_night_one_contract(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    assert [w.chain.cap_qty(rec, q) for q in (1, 2, 10)] == [1, 1, 1]
    first_night.write(w.data, "passed", w.t - dt.timedelta(days=1))
    lift(w.data)
    assert w.chain.cap_qty(rec, 10) == 1  # never in the middle of a night: the next arming's
    (tmp_path / "next").mkdir()
    w = World(tmp_path / "next")
    first_night.write(w.data, "passed", w.t - dt.timedelta(days=1))
    lift(w.data)
    assert w.chain.cap_qty(w.taken_and_confirmed(), 10) == 10


def test_chain_a_first_night_passed_today_still_holds_its_limits_for_the_whole_day(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    w.trade_file()
    first_night.write(w.data, "passed", w.t)
    assert w.chain.cap_qty(rec, 10) == 1 and w.chain.entry_codes(rec) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"]
    w.start()  # and after a restart, with no arming held
    assert w.chain.entry_codes(None) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"]


def test_chain_first_night_one_entry_then_the_code_and_never_a_stop(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    assert w.chain.entry_codes(rec) == []
    w.trade_file()  # the gateway accepted it: its trade file is on the disk before the order is sent
    for _ in range(3):
        w.later(60)
        assert w.chain.entry_codes(rec) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"]
        assert w.chain.step(rec) is None
    assert not w.marker().present and w.night().status == night.TAKEN


def test_chain_first_night_an_entry_refused_before_the_confirmation_does_not_count(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    assert w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]  # refused: no trade file was written
    w.later(10)
    w.confirm()
    assert w.chain.entry_codes(rec) == []


def test_chain_first_night_yesterdays_trade_and_a_delivery_do_not_use_the_entry(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    w.trade_file(day=w.t.date() - dt.timedelta(days=1))
    w.trade_file(engine="execution", salt="d")
    assert w.chain.entry_codes(rec) == []


def test_chain_first_night_trades_that_cannot_be_listed_are_the_limit_reached(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    w = World(tmp_path)
    rec = w.taken_and_confirmed()
    w.trades.mkdir()
    w.trades.chmod(0)
    try:
        assert w.chain.entry_codes(rec) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"]
    finally:
        w.trades.chmod(0o755)


def test_chain_first_night_a_record_of_a_later_day_does_not_free_the_entry(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.taken_and_confirmed()
    w.trade_file()
    night.write(w.data, w.night().to(night.ENDED, ny_date="2026-12-02"), w.t)
    assert w.chain.entry_codes(None) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"]


def test_chain_after_a_passed_first_night_and_the_owners_word_there_is_no_one_entry_limit(tmp_path: Path) -> None:
    w = World(tmp_path)
    lift(w.data)
    first_night.write(w.data, "passed", w.t - dt.timedelta(days=1))
    rec = w.taken_and_confirmed()
    w.trade_file()
    w.trade_file(salt="b")
    assert w.chain.entry_codes(rec) == []


def test_chain_a_first_night_file_that_cannot_be_read_keeps_the_limit(tmp_path: Path) -> None:
    w = World(tmp_path)
    (w.data / first_night.FILE).write_text(json.dumps({"state": "passed"})[:-3])
    rec = w.taken_and_confirmed()
    w.trade_file()
    assert w.chain.entry_codes(rec) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"] and w.chain.cap_qty(rec, 5) == 1


# ---- a reconcile block seen by the serving process -------------------------------------------------------------------
def test_chain_a_reconcile_block_on_the_disk_writes_the_marker(tmp_path: Path) -> None:
    """The end-of-day job writes the marker itself. Should it not have (an older job, a write that failed), the
    serving process sees the block at its next poll and writes it."""
    w = World(tmp_path)
    w.at(16, 46)
    assert w.chain.step(None) is None and not w.marker().present
    eod.write_block(w.data, eod.EodResult(w.t.date(), mismatches=["X"]))
    w.chain.step(None)
    assert w.marker().present and w.marker().code == "RECONCILE_MISMATCH"


def test_chain_the_marker_is_not_cleared_while_the_reconcile_block_is_there(tmp_path: Path) -> None:
    w = World(tmp_path)
    eod.write_block(w.data, eod.EodResult(w.t.date(), mismatches=["X"]))
    w.chain.step(None)
    w.later(100)
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    w.later(100)
    w.chain.step(None)
    assert w.marker().present


# ---- the one entry, from the disk, whatever a restart left ----------------------------------------------------------
def test_chain_first_night_the_one_entry_is_remembered_with_no_arming_held_after_a_restart(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.taken_and_confirmed()
    w.trade_file()
    w.later(60)
    w.start()  # the automatic arming is never restored: the gateway holds none
    assert w.chain.entry_codes(None) == ["AUTO_FIRST_NIGHT_ONE_ENTRY"]
    assert w.chain.entry_codes(w.owner_record()) == []  # the owner's own arming is exempt


def test_chain_with_no_arming_held_an_unused_first_night_adds_no_code(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.taken_and_confirmed()
    w.later(60)
    w.start()
    assert w.chain.entry_codes(None) == []  # the gateway's own guard says why: it is not armed


def test_chain_with_no_automatic_night_today_a_trade_file_adds_no_code(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.trade_file()
    assert w.chain.entry_codes(None) == []
    w.take()
    w.later(86400)  # yesterday's automatic night is not today's
    w.trade_file()
    assert w.chain.entry_codes(None) == []


# ---- nothing the gateway calls may raise ----------------------------------------------------------------------------
def _boom(*_a: Any, **_k: Any) -> Any:
    raise RuntimeError("everything around the chain is down")


class _NoLatches:
    def active(self, day: dt.date, engine: str | None = None) -> list[str]:
        raise RuntimeError("latches cannot be read")


def _break_the_world(w: World, *, disk: bool) -> None:
    c = w.chain
    c._auto_state, c._report_take, c._page, c._log = _boom, _boom, _boom, _boom
    c.latches = _NoLatches()
    c.kill_root = w.tmp / "no-such-kill-folder"
    c.decisions_dir = w.tmp / "no-such-decisions"
    if disk:
        w.data.chmod(0o000)


@pytest.mark.parametrize("disk", [False, True], ids=["api_pager_log_latches_kill_down", "and_the_disk"])
@pytest.mark.parametrize("held", ["nothing", "automatic", "owner"])
def test_chain_no_call_from_the_gateway_raises_whatever_is_down_and_every_answer_is_the_closed_one(
    tmp_path: Path, disk: bool, held: str
) -> None:
    """The gateway calls the chain inside a disarm and inside a poll, ahead of its stops: an exception there would
    cost a disarm or a poll's protective work. With the api, the pager, the log, the latches, the kill folder, the
    decisions folder (and the disk) all failing, every call returns, and returns the closed answer."""
    w = World(tmp_path)
    arming = w.taken_and_confirmed() if held == "automatic" else w.owner_record() if held == "owner" else None
    _break_the_world(w, disk=disk)
    try:
        w.chain.suspend("JOURNAL_FAILURE")
        assert w.chain.suspended()
        for _ in range(3):
            w.later(31)
            act = w.chain.step(arming)
            # an unreadable kill folder stops it as a kill does
            assert act == (auto_arm.KILL_UNREADABLE if held == "automatic" else None)
        # the confirmation cannot be read any more: no entry under the automatic arming; the owner's is untouched
        assert w.chain.entry_codes(arming) == (["AUTO_UNCONFIRMED"] if held == "automatic" else [])
        assert w.chain.cap_qty(arming, 10) == (1 if held == "automatic" else 10)
        w.later(1)
        raw, rec = w.record()
        codes = w.judge(raw, rec, armed=arming is not None)
        assert codes and w.judge(raw, rec) is None  # refused, and final
        w.settle(codes)
        w.settle([])
        assert w.chain.step(None) is None
        w.chain.started()
    finally:
        w.data.chmod(0o755)
    assert w.chain.suspended()


def test_chain_a_log_that_raises_never_stops_a_poll_and_the_marker_is_still_cleared(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(11, 0)
    w.chain.suspend("RECONCILE_MISMATCH")
    w.chain._log = _boom
    for _ in range(2):
        w.later(20)
        w.chain.step(None)
    w.later(40)
    w.auto = {**w.auto, "granted_at": w.now().isoformat()}  # the owner switches it on again
    w.later(1)
    assert w.chain.step(None) is None
    assert not w.chain.suspended()


# ---- what the marker says is told to the api: a report, never a control ------------------------------------------
def told(w: World) -> list[tuple[Any, Any, Any]]:
    return [(d["suspended"], d["reason_code"], d["since"]) for d in w.switch_docs]


def test_chain_the_first_poll_tells_the_api_what_the_marker_says(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    assert w.switch_docs == []  # not from the start itself: the first poll's own work comes first
    w.chain.step(None)
    assert w.switch_docs == [
        {
            "schema": "quantdesk/auto_suspended@1",
            "account_ref": "live-main",
            "suspended": False,
            "reason_code": None,
            "since": None,
            "ts": "2026-12-01T14:48:00+00:00",
        }
    ]


def test_chain_a_start_under_a_marker_tells_the_api_it_is_suspended(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    marker.write(tmp_path / "data", "OWNER", T)
    w = World(tmp_path, switch=True)
    w.chain.step(None)
    assert told(w) == [(True, "OWNER", "2026-12-01T14:48:00+00:00")]


def test_chain_a_marker_written_at_a_poll_is_told_in_that_poll(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    w.chain.step(None)
    w.later(3)
    w.kill()
    stop = w.t
    w.chain.step(None)
    assert told(w)[1:] == [(True, "KILL", stop.astimezone(dt.UTC).isoformat())]
    w.later(3)
    w.chain.step(None)
    assert len(w.switch_docs) == 2  # told once; the next is the 60 s one


def test_chain_a_marker_written_by_a_disarm_is_told_at_the_next_poll(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    w.chain.step(None)
    w.later(1)
    w.chain.suspend("JOURNAL_FAILURE")  # inside the gateway's disarm: nothing is sent from there
    assert len(w.switch_docs) == 1
    w.later(1)
    w.chain.step(None)
    assert told(w)[-1][:2] == (True, "JOURNAL_FAILURE")


def test_chain_a_marker_written_by_another_process_is_told_at_the_next_poll(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    w.chain.step(None)
    w.later(5)
    marker.write(w.data, "AUTO_NIGHT_NOT_CLEAN", w.t)  # the end-of-day job
    w.later(1)
    w.chain.step(None)
    assert told(w)[-1][:2] == (True, "AUTO_NIGHT_NOT_CLEAN") and len(w.switch_docs) == 2


def test_chain_a_marker_cleared_by_a_later_standing_yes_is_told_in_that_poll(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    w.chain.suspend("OWNER")
    w.chain.step(None)
    w.chain.step(None)
    w.later(60)
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    w.later(1)
    w.chain.step(None)
    assert not w.marker().present
    assert told(w) == [(True, "OWNER", "2026-12-01T14:48:00+00:00"), (False, None, None)]


def test_chain_told_every_60_s_with_no_change(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    for _ in range(301):
        w.chain.step(None)
        w.later(1)
    assert len(w.switch_docs) == 6 and {d["suspended"] for d in w.switch_docs} == {False}
    assert [d["ts"][14:19] for d in w.switch_docs] == ["48:00", "49:00", "50:00", "51:00", "52:00", "53:00"]


@pytest.mark.parametrize("how", ["not_json", "empty", "a_folder", "no_time", "no_permission"])
def test_chain_a_marker_that_cannot_be_read_is_told_as_suspended_and_unreadable(tmp_path: Path, how: str) -> None:
    assert os.geteuid() != 0
    w = World(tmp_path, switch=True)
    f = w.data / marker.FILE
    if how == "a_folder":
        f.mkdir()
    else:
        f.write_text({"not_json": "{", "empty": "", "no_time": '{"code": "KILL"}'}.get(how, '{"code": "KILL"}'))
    if how == "no_permission":
        f.chmod(0)
    try:
        w.chain.step(None)
    finally:
        if how == "no_permission":
            f.chmod(0o644)
    assert told(w) == [(True, "AUTO_MARK_UNREADABLE", None)]


def test_chain_a_stop_still_owed_to_the_disk_is_told_as_suspended(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    w = World(tmp_path, switch=True)
    w.chain.step(None)
    w.later(2)
    stop = w.t
    w.data.chmod(0o555)
    try:
        w.chain.suspend("LATCH")
        w.later(2)
        w.chain.step(None)
        assert not w.marker().present
        assert told(w)[-1] == (True, "LATCH", stop.astimezone(dt.UTC).isoformat())
    finally:
        w.data.chmod(0o755)
    w.later(2)
    w.chain.step(None)
    assert w.marker().present and len(w.switch_docs) == 2  # written now, and it says the same: nothing new to tell


def test_chain_the_api_is_told_on_every_way_out_of_a_poll(tmp_path: Path) -> None:
    """A poll that ends in the kill's disarm, and one that drops an unconfirmed arming, tell the api as any other."""
    w = World(tmp_path, switch=True)
    rec = w.take()
    w.chain.step(rec)
    w.later(2)
    w.kill()
    assert w.chain.step(rec) == auto_arm.KILL
    assert told(w)[-1][:2] == (True, "KILL") and len(w.switch_docs) == 2
    w2 = World(tmp_path / "two", switch=True)
    rec = w2.take()
    w2.at(9, 59, 0)
    assert w2.chain.step(rec) == auto_arm.DROP
    assert told(w2) == [(False, None, None)]


@pytest.mark.parametrize("answer", [(None, ()), (503, ()), (403, ("SCOPE",)), (422, ("INVALID",)), None, "boom"])
def test_chain_a_report_the_api_does_not_take_changes_nothing_here(tmp_path: Path, answer: Any) -> None:
    """Armed and confirmed, with the api refusing or missing every report for ten minutes: the arming is held,
    entries stay open, no marker is written, nothing is paged; one log line says the reports are failing."""
    w = World(tmp_path, switch=True)
    w.switch_answers = [answer] * 50
    if answer == "boom":

        def boom(_doc: Any) -> Any:
            raise RuntimeError("no route to the api")

        assert w.chain.switch is not None
        w.chain.switch.send = boom
    rec = w.taken_and_confirmed()
    pages, taken = list(w.pages), len(w.reports)
    for _ in range(600):
        w.later(1)
        assert w.chain.step(rec) is None
    assert w.chain.entry_codes(rec) == [] and w.chain.cap_qty(rec, 5) == 1
    assert not w.marker().present and not w.chain.suspended() and w.night().status == night.TAKEN
    assert w.pages == pages and len(w.reports) == taken
    assert [e for e, _ in w.logs if e.startswith("auto_suspended")] == ["auto_suspended_report_failed"]


def test_chain_a_suspended_marker_is_still_the_control_while_no_report_gets_through(tmp_path: Path) -> None:
    w = World(tmp_path, switch=True)
    w.switch_answers = [(None, ())] * 50
    w.chain.step(None)
    w.chain.suspend("OWNER")
    w.later(5)
    w.chain.step(None)
    raw, rec = w.record()
    assert w.judge(raw, rec) == ["AUTO_SUSPENDED"]
    assert w.marker().code == "OWNER" and w.pages == []


@pytest.mark.parametrize("who", ["a_job", "no_report_wired", "not_wired"])
def test_chain_only_the_serving_process_with_a_report_wired_tells_the_api(tmp_path: Path, who: str) -> None:
    if who == "a_job":
        w = World(tmp_path, switch=True)
        chain = w.start(serving=False)
    elif who == "no_report_wired":
        w = World(tmp_path)
        chain = w.chain
        assert chain.switch is None
    else:
        w = World(tmp_path, switch=True)
        chain = auto_arm.Chain.unwired(w.data, w.now)
        assert chain.switch is None
    for _ in range(3):
        chain.step(None)
        w.later(60)
    assert w.switch_docs == []


def test_chain_a_report_that_cannot_even_be_asked_for_never_stops_a_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path, switch=True)
    rec = w.take()

    def bad(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("anything")

    assert w.chain.switch is not None
    monkeypatch.setattr(w.chain.switch, "step", bad)
    assert w.chain.step(rec) is None
    w.kill()
    assert w.chain.step(rec) == auto_arm.KILL and w.marker().code == "KILL"
