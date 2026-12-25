"""The chain between the take and the close (`auto_arm.Chain.step`, `suspend`, `entry_codes`, `cap_qty`): every
stop writes the suspended marker, armed or not; the confirm lock and its 09:59 deadline; the first night's one
contract and one entry; the marker's repair when it could not be written, and its clearing by a later standing yes."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillFiles

from quantdesk_execution import auto_arm
from quantdesk_execution.auto_arm import first_night, marker, night
from quantdesk_execution.reconcile import eod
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


def test_chain_a_kill_folder_that_cannot_be_read_is_a_kill(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.control.rename(tmp_path / "gone")
    w.chain.step(None)
    assert w.marker().code == "KILL"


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
    w.kill_clear()
    w.chain.step(None)  # the clearing of the kill is itself a change of the kill folder
    assert w.marker().present
    w.later(100)
    w.chain.step(None)
    assert not w.marker().present  # the kill is gone and the yes is later than the stop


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
    first_night.write(w.data, "passed", w.t)
    assert w.chain.cap_qty(rec, 10) == 10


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


def test_chain_after_a_passed_first_night_there_is_no_one_entry_limit(tmp_path: Path) -> None:
    w = World(tmp_path)
    first_night.write(w.data, "passed", w.t)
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
            assert act == (auto_arm.KILL if held == "automatic" else None)  # an unreadable kill folder is a kill
        # the confirmation cannot be read any more: no entry under the automatic arming; the owner's is untouched
        assert w.chain.entry_codes(arming) == (["AUTO_UNCONFIRMED"] if held == "automatic" else [])
        assert w.chain.cap_qty(arming, 10) == (1 if held == "automatic" else 10)
        w.later(1)
        raw, rec = w.record()
        codes = w.judge(raw, rec, armed=arming is not None)
        assert codes and w.judge(raw, rec) is None  # refused, and final
        w.chain.settle(codes)
        w.chain.settle([])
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
    w.later(40)
    w.auto = {**w.auto, "granted_at": w.now().isoformat()}  # the owner switches it on again
    w.later(1)
    assert w.chain.step(None) is None
    assert not w.chain.suspended()
