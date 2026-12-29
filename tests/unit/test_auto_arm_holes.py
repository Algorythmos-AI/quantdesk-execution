"""The holes found in the automatic-arming prototype, each pinned through the real gateway. Carried from the
prototype's hole tests with the interface's names (every change is listed in the pull request text):

Hole B   a stop the api never heard of must still keep automatic arming off: a durable marker on this disk, set by
         every real fault, kill or loss limit (armed or not), cleared by the owner alone. A missing confirmation, the
         end of the window and the owner's own disarm at the api set none.
Hole C1  no entry between an automatic arming and root's confirmation; no confirmation by 09:59, the arming is dropped.
Hole C2  the api withdraws an arming it has no take report for; here, what execution does when it reads none.
Hole F   the first automatic night allows one entry, whatever became of it."""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.kill import KillFiles
from quantdesk_core.safety import DisarmReason

from doubles.rig import Rig
from quantdesk_execution import gateway, jobs
from quantdesk_execution.auto_arm import confirm as confirm_file
from quantdesk_execution.auto_arm import first_night
from quantdesk_execution.auto_arm import marker as marker_file
from quantdesk_execution.auto_arm import night as night_file
from quantdesk_execution.outbox.journal import JournalError
from quantdesk_execution.reconcile import eod
from quantdesk_execution.risk import latches as latch_files
from unit import auto_arm_rig as proto  # the rig helpers: `rig`, `issue`, `touch`, `later`, `arms`

T = proto.T  # Tue 1 Dec 2026, 09:48 New York: the first second of the request window

SUSPENDED_FILE = marker_file.FILE  # `auto-arm-suspended`, in the data folder: written at every disarm, kill, latch
SUSPENDED_CODE = "AUTO_SUSPENDED"  # why an automatic arming is refused while that file is there
UNCONFIRMED_CODE = "AUTO_UNCONFIRMED"  # why an entry is refused before the confirmation
CONFIRM_BY = dt.time(9, 59)  # the confirmation's deadline, New York
ONE_ENTRY_CODE = "AUTO_FIRST_NIGHT_ONE_ENTRY"  # why a second entry is refused on the first night


# ---- helpers ---------------------------------------------------------------------------------------------------------
def take(r: Rig) -> None:
    """Everything green: an automatic arming issued this second and read by the gateway."""
    proto.issue(r)
    r.gw.poll()


def confirm(r: Rig, figures_sha256: str = proto.SHA) -> None:
    """Root's confirmation of tonight's arming, written now into its dated file in the decisions folder (schema,
    today's date, the time, the figures hash of the standing yes), then one poll."""
    assert isinstance(r, proto.AutoRig)
    day = r.gw.ny_date().isoformat()
    doc = {
        "schema": "quantdesk-infra/arm-confirm@1",
        "ny_date": day,
        "ts": r.clock().isoformat(),
        "figures_sha256": figures_sha256,
    }
    (r.decisions / f"{day}.confirm.json").write_text(json.dumps(doc), encoding="utf-8")
    r.gw.poll()


def taken_and_confirmed(r: Rig) -> None:
    take(r)
    confirm(r)
    assert r.gw.armed() and r.gw.arming is not None and r.gw.arming.actor == "auto.standing", r.gw.arm_refused


def enter(r: Rig, symbol: str, **kw: Any) -> tuple[dict[str, Any], Any]:
    r.beat()
    r.quotes.set(symbol, "19.99", "20.01")
    doc = r.intent(symbol=symbol, **kw)
    return doc, r.submit(doc)


def next_night(r: Rig, *, days: int = 1, restart: bool = False) -> None:
    """The same disk at 09:48 on a later session day: the api's window ended at the close, the pager check passed
    again, the kill folder was not touched since yesterday. Optionally a new process."""
    r.arm_record = None
    r.gw.poll()
    r.clock.t = (r.clock() + dt.timedelta(days=days)).astimezone(ET).replace(hour=9, minute=48, second=0, microsecond=0)
    if restart:
        r.restart()
    r.verify_pager()
    r.beat()
    r.gw.poll()
    r.gw.poll()
    r.pages.clear()


# ---- hole B ----------------------------------------------------------------------------------------------------------
def _fault(r: Rig) -> None:
    r.gw.disarm(DisarmReason.CLOCK_SKEW)


def _kill_then_clear(r: Rig) -> None:
    """A kill on the host, seen by one poll, then `clear`: no file is left, only the disarm it caused."""
    r.kill(1)
    proto.touch(r)
    r.gw.poll()
    KillFiles(r.control, r.engines[0], engines=r.engines).clear("root", "host", "HOST", r.clock())
    proto.touch(r)


def _day_loss_limit(r: Rig) -> None:
    """The day's loss latch: it ends with the day by itself, the suspension must not."""
    r.gw.latches.trip("day", r.gw.ny_date().isoformat(), "DAY_LOSS", r.clock())


STOPS: dict[str, Callable[[Rig], None]] = {"fault": _fault, "kill_cleared": _kill_then_clear, "loss": _day_loss_limit}


def stopped(tmp: Path, name: str) -> Rig:
    r = proto.rig(tmp)
    taken_and_confirmed(r)
    proto.later(r, 10)
    STOPS[name](r)
    r.beat()
    r.gw.poll()
    assert not r.gw.armed()
    return r


@pytest.mark.parametrize("name", STOPS)
def test_hole_b_every_disarm_kill_or_loss_limit_leaves_a_durable_suspended_marker(tmp_path: Path, name: str) -> None:
    r = stopped(tmp_path, name)
    assert len(r.disarm_reports) == 1  # an execution-side stop is told to the api, as today
    assert (r.data / SUSPENDED_FILE).exists()


@pytest.mark.parametrize("name", STOPS)
def test_hole_b_the_next_nights_automatic_arming_is_refused_though_the_api_never_heard(
    tmp_path: Path, name: str
) -> None:
    """Execution's own report of the disarm may be lost (the rig's api is not asked here at all): the next night the
    api serves a new, valid automatic arming, and execution alone must refuse it."""
    r = stopped(tmp_path, name)
    next_night(r)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused and proto.arms(r) == 1


@pytest.mark.parametrize("name", STOPS)
def test_hole_b_the_suspension_survives_a_restart(tmp_path: Path, name: str) -> None:
    r = stopped(tmp_path, name)
    next_night(r, restart=True)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused and proto.arms(r) == 1


@pytest.mark.parametrize("damage", ["", "{", "null", None], ids=["empty", "torn", "null", "gone"])
@pytest.mark.parametrize("name", STOPS)
def test_fv2_after_a_disarm_a_damaged_disarm_file_and_a_restart_the_next_automatic_arming_is_refused(
    tmp_path: Path, name: str, damage: str | None
) -> None:
    """The disarm does not live in `disarms.json` alone: the suspended marker keeps the next night off."""
    r = stopped(tmp_path, name)
    if damage is None:
        (r.data / "disarms.json").unlink()
    else:
        (r.data / "disarms.json").write_text(damage, encoding="utf-8")
    next_night(r, restart=True)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused and proto.arms(r) == 1


def test_hole_b_nothing_but_the_owner_clears_it_not_a_new_day_a_restart_or_a_kill_clear(tmp_path: Path) -> None:
    """One class of suspension, `until the owner clears it`: a week of new days, restarts and `clear` change nothing."""
    r = stopped(tmp_path, "fault")
    armed_on: list[str] = []
    for restart in (False, True, False, True, False):  # Wed 2 Dec to Tue 8 Dec, session days only
        days = 3 if r.clock().astimezone(ET).weekday() == 4 else 1
        next_night(r, days=days, restart=restart)
        KillFiles(r.control, r.engines[0], engines=r.engines).clear("root", "host", "HOST", r.clock())
        proto.touch(r, r.clock() - dt.timedelta(hours=1))
        take(r)
        if r.gw.armed():
            armed_on.append(r.gw.ny_date().isoformat())
    assert armed_on == []
    assert (r.data / SUSPENDED_FILE).exists()


def test_hole_b_a_kill_while_no_arming_is_held_suspends_too(tmp_path: Path) -> None:
    """A kill set and cleared on the host during the evening, with nothing armed: execution saw it in a poll."""
    r = proto.rig(tmp_path, now=T.replace(hour=20))
    _kill_then_clear(r)
    r.gw.poll()
    next_night(r)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused


def test_hole_b_a_disarm_of_the_owners_own_arming_suspends_too(tmp_path: Path) -> None:
    """`After a fault, a kill, a disarm or a loss limit it stays off`: whose arming was disarmed does not matter."""
    r = proto.rig(tmp_path)
    r.arm(env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed()
    _fault(r)
    next_night(r)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused


def test_hole_b_a_kill_between_the_take_and_the_confirmation_suspends(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    proto.later(r, 5)
    _kill_then_clear(r)
    r.gw.poll()
    assert not r.gw.armed()
    next_night(r)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused and (r.data / SUSPENDED_FILE).exists()


def test_hole_b_a_reconcile_mismatch_found_after_the_window_suspends_the_next_night(tmp_path: Path) -> None:
    """16:45: the end-of-day job finds a mismatch and writes its block, as today (`eod.write_block` is all of the
    job this test needs). The block already refuses the next arming by its own code, for as long as that file is
    there; what is missing is the suspension, which only the owner's own clearing ends."""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    r.arm_record = None  # 16:00: the api's window ended
    _to(r, 16, 45, step=900)
    eod.write_block(r.data, eod.EodResult(r.gw.ny_date(), mismatches=["X"]))
    r.gw.poll()
    assert (r.data / SUSPENDED_FILE).exists()
    next_night(r)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused


@pytest.mark.parametrize("how", ["the_window_ended", "the_owner_disarmed_at_the_api"])
def test_b_an_arming_the_api_stops_serving_leaves_no_marker_and_the_next_night_arms(tmp_path: Path, how: str) -> None:
    """PASSES today, and must keep passing. The api serves no arming any more (every evening at the close; or the
    owner disarmed there, and the api's own audit row stops the grant): execution only drops the arming. That is not
    a stop of execution's own, so it reports no disarm and writes no marker."""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    if how == "the_window_ended":
        _to(r, 16, 0, 1, step=900)
    else:
        _to(r, 11, 0, step=300)
    r.arm_record = None
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arming is None
    assert r.disarm_reports == [] and not (r.data / SUSPENDED_FILE).exists()
    next_night(r)
    taken_and_confirmed(r)


def _full(*_a: Any, **_k: Any) -> None:
    raise OSError(28, "No space left on device")


def test_hole_b_a_full_disk_and_a_lost_report_at_the_stop_still_refuse_the_next_night(tmp_path: Path) -> None:
    """The worst case: at the moment of the fault nothing can be written (the journal, disarms.json and the marker all
    fail, as `disarm()` and `_persist_disarms` allow today) and the report to the api is lost. The next night, with the
    disk back, the same process must still refuse the take. (After a restart nothing on the disk tells this night from
    one that ended well: whether every restart under an automatic arming suspends is not pinned here.)"""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    proto.later(r, 10)
    with pytest.MonkeyPatch.context() as m:
        for mod in (latch_files, gateway, marker_file, night_file):
            m.setattr(mod, "durable_write", _full)
        r.gw.j.healthy = False
        r.gw.report_disarm = lambda _rec: False
        r.data.chmod(0o555)
        try:
            _fault(r)
            r.beat()
            r.gw.poll()
        finally:
            r.data.chmod(0o755)
    assert not r.gw.armed()
    r.gw.j.healthy = True  # the disk is back
    next_night(r)
    take(r)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused


@pytest.mark.parametrize("how", ["garbage", "no_permission", "a_folder"])
def test_hole_b_a_marker_that_cannot_be_read_refuses_the_take(tmp_path: Path, how: str) -> None:
    """An unreadable latch is a latch: a marker that is there and cannot be read is a suspension."""
    r = proto.rig(tmp_path)
    p = r.data / SUSPENDED_FILE
    if how == "a_folder":
        p.mkdir()
    else:
        p.write_text("{")
        if how == "no_permission":
            p.chmod(0)
    try:
        take(r)
    finally:
        if how == "no_permission":
            p.chmod(0o644)
    assert not r.gw.armed()
    assert SUSPENDED_CODE in r.gw.arm_refused


def test_b_a_data_folder_that_cannot_be_written_refuses_the_take(tmp_path: Path) -> None:
    """PASSES today (the day's own mark cannot be written), and must keep passing once the marker exists: an arming
    whose stop could not be recorded is not taken, and stays refused when the folder is writable again."""
    r = proto.rig(tmp_path)
    assert os.geteuid() != 0  # a read-only folder stops nobody who is root
    r.data.chmod(0o555)
    try:
        take(r)
    finally:
        r.data.chmod(0o755)
    assert not r.gw.armed() and r.gw.arm_refused != [] and proto.arms(r) == 0
    proto.later(r, 5)
    r.beat()
    r.gw.poll()
    assert not r.gw.armed() and proto.arms(r) == 0


# ---- hole C1 (P6) ----------------------------------------------------------------------------------------------------
def test_hole_c1_an_entry_before_the_confirmation_is_refused(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    assert r.gw.arm_refused == []  # the arming itself was not refused
    _doc, res = enter(r, "ABC")
    assert res.status == "refused", res.codes
    assert UNCONFIRMED_CODE in res.codes


def test_hole_c1_with_the_confirmation_in_time_an_entry_passes_the_normal_guards(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    _d1, before = enter(r, "ABC")
    proto.later(r, 20)
    confirm(r)
    _d2, after = enter(r, "XYZ")  # another intent: a refused one is answered with its refusal again on a re-post
    assert after.status == "accepted", after.codes
    assert r.gw.armed()
    assert before.status == "refused" and UNCONFIRMED_CODE in before.codes, (before.status, before.codes)


def _to(r: Rig, hh: int, mm: int, ss: int = 0, step: float = 20.0) -> None:
    """Walk the clock to hh:mm:ss New York, the engines beating and the gateway polling on the way."""
    end = r.clock().astimezone(ET).replace(hour=hh, minute=mm, second=ss, microsecond=0)
    while r.clock() < end:
        proto.later(r, min(step, (end - r.clock()).total_seconds()))
        r.beat()
        r.gw.poll()


def test_hole_c1_no_confirmation_by_the_deadline_drops_the_arming_and_does_not_suspend(tmp_path: Path) -> None:
    """A missing or late confirmation, by itself: the night did not arm. It is not a fault: no disarm is reported
    (the api would stop the grant on one), no suspended marker is written, and the next session day arms."""
    r = proto.rig(tmp_path)
    take(r)
    assert r.gw.arm_refused == []
    _doc, early = enter(r, "ABC")
    _to(r, CONFIRM_BY.hour, CONFIRM_BY.minute, 1)
    assert not r.gw.armed()
    assert early.status == "refused" and UNCONFIRMED_CODE in early.codes  # nothing was accepted before the deadline
    confirm(r)  # a confirmation that comes late changes nothing that night
    _to(r, 10, 0)
    assert not r.gw.armed()
    _doc, res = enter(r, "XYZ")
    assert res.status == "refused"
    assert r.disarm_reports == [] and not (r.data / SUSPENDED_FILE).exists()
    next_night(r)
    taken_and_confirmed(r)


def test_c1_the_owners_own_arming_is_not_held_for_a_confirmation(tmp_path: Path) -> None:
    """PASSES today, and must keep passing: P6 belongs to the automatic arming only. The limit of one entry a day holds
    for both armings, so it is lifted here: this test is about the confirmation alone."""
    r = proto.rig(tmp_path)
    r.arm(lift_one_entry=True, env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed() and r.gw.arming is not None and r.gw.arming.actor == "owner"
    _doc, res = enter(r, "ABC")
    assert res.status == "accepted", res.codes
    _to(r, CONFIRM_BY.hour, CONFIRM_BY.minute, 30)
    assert r.gw.armed() and r.disarm_reports == []
    _doc, res = enter(r, "XYZ")
    assert res.status == "accepted", res.codes


# ---- hole F ----------------------------------------------------------------------------------------------------------
# No field of the arming says `first night`. These tests take the only reading open to a test: on a disk that holds no
# record of a clean automatic night, the automatic arming is the first night's.
def test_hole_f_first_night_a_second_entry_is_refused_after_the_first_filled(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    first, t = r.entered()
    assert t.held > 0 and any(x.side == "sell" for x in r.b.working("ABC"))  # the stop rests at the broker
    _second, res = enter(r, "XYZ")
    # the one trade keeps its stop through the refusal, and its exit still goes out
    assert r.trade(first).held == t.held and any(x.side == "sell" for x in r.b.working("ABC"))
    out = r.submit(r.intent("exit", qty=10, limit=19.9, stop=None, reason="OUT"))
    assert out.status == "accepted", out.codes
    assert res.status == "refused", res.codes
    assert ONE_ENTRY_CODE in res.codes


def test_hole_f_first_night_a_second_entry_is_refused_when_the_first_never_filled(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    first, _t = r.entered(fill=False)
    _second, res = enter(r, "XYZ")
    assert res.status == "refused", res.codes
    assert ONE_ENTRY_CODE in res.codes
    cancel = r.submit(r.intent("cancel", target=first["intent_id"]))  # the first is withdrawn: still the night's one
    assert cancel.status == "accepted", cancel.codes
    _third, res3 = enter(r, "XYZ", reason="THIRD")
    assert res3.status == "refused" and ONE_ENTRY_CODE in res3.codes


def test_hole_f_first_night_the_one_entry_is_remembered_across_a_restart(tmp_path: Path) -> None:
    """Today a restart ends the automatic arming, so the entry is refused anyway (as disarmed). What is missing is
    the memory: the refusal must say the night's one entry was used, from the disk, whatever a restart restores."""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    first, t = r.entered()
    r.restart()
    r.beat()
    r.gw.poll()
    r.gw.poll()
    assert r.trade(first).held == t.held > 0 and any(x.side == "sell" for x in r.b.working("ABC"))
    _second, res = enter(r, "XYZ")
    assert res.status == "refused"
    assert ONE_ENTRY_CODE in res.codes, res.codes


# ---- hole C2, execution's side: today's behaviour, pinned -------------------------------------------------------------
def test_c2_the_api_unreachable_at_the_deadline_gives_no_entry(tmp_path: Path) -> None:
    """PASSES today. An arming source that cannot be read arms nothing: entries are off while it lasts."""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    _to(r, 9, 58, 30)
    r.arm_down = True
    _to(r, 10, 0)
    _doc, res = enter(r, "ABC")
    assert res.status == "refused" and "DISARMED_ARM_SOURCE_UNREACHABLE" in res.codes, res.codes


def test_hole_c1_a_confirmation_from_before_the_arming_opens_no_entry(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    confirm(r)  # there before the arming was issued
    proto.later(r, 5)
    take(r)
    _doc, res = enter(r, "ABC")
    assert r.gw.armed() and res.status == "refused" and UNCONFIRMED_CODE in res.codes
    confirm(r)
    assert enter(r, "DEF")[1].status == "accepted"


# ---- a kill between two polls ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("how", ["set_and_cleared", "folder_unreadable"])
def test_hole_b_an_entry_looks_at_the_kill_folder_itself_and_not_only_the_last_poll(tmp_path: Path, how: str) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    proto.later(r, 1)
    if how == "set_and_cleared":
        r.kill(1)
        KillFiles(r.control, r.engines[0], engines=r.engines).clear("root", "host", "HOST", r.clock())
        proto.touch(r)
    else:
        (r.control / "stop").write_text("x")
    _doc, res = enter(r, "ABC")
    assert res.status == "refused" and "KILL_SINCE_LAST_POLL" in res.codes
    r.gw.poll()
    assert not r.gw.armed() and (r.data / SUSPENDED_FILE).exists()  # the look at the entry took nothing from the poll


def test_hole_b_the_owners_own_arming_is_not_held_by_that_look(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    r.arm(env="paper", issued_at=r.clock().isoformat())
    proto.touch(r)
    assert enter(r, "ABC")[1].status == "accepted"


# ---- the first automatic night, from the take to the end of the day ---------------------------------------------------
@pytest.mark.parametrize("by_hand", [False, True])
def test_hole_f_the_nights_own_trade_passes_the_first_night_and_the_owners_does_not(
    tmp_path: Path, by_hand: bool
) -> None:
    """Every row is the real gateway's own: the arming in the journal and the night's record name the same arming."""
    r = proto.rig(tmp_path, now=T - dt.timedelta(days=1))  # a new journal starts with a disarm row of its own day
    r.clock.t = T
    r.verify_pager()
    for _ in range(2):
        r.beat()
        r.gw.poll()
    taken_and_confirmed(r)
    if by_hand:  # withdrawn at the api, then the owner's own arming
        r.arm_record = None
        r.gw.poll()
        r.arm(env="paper", issued_at=r.clock().isoformat())
        assert r.gw.arming is not None and r.gw.arming.actor != "auto.standing"
    doc, answer = enter(r, "ABC")
    assert answer.status == "accepted", answer.codes
    trade = r.trade(doc)
    r.b.fill(trade.entry_cid, "20.00")
    r.gw.poll()
    r.fill_sells_when_sleeping("ABC")
    answer = r.submit(r.intent("exit", symbol="ABC", qty=trade.qty, limit=19.99))
    assert answer.status == "accepted", answer.codes
    for _ in range(3):
        proto.later(r, 5)
        r.beat()
        r.gw.poll()
    assert r.b.held_qty("ABC") == 0
    r.quotes.set("DEF", "19.99", "20.01")
    jobs.eod_reconcile(r.gw, r.b, r.data)  # by hand, in the session: nothing is judged
    assert first_night.state(r.data) == "pending" and not marker_file.read(r.data).present
    if not by_hand:
        assert ONE_ENTRY_CODE in enter(r, "DEF")[1].codes
    r.clock.t = T.replace(hour=16, minute=0)
    r.gw.poll()  # the gateway sees the night end
    r.clock.t = T.replace(hour=16, minute=45)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK, r.pages
    assert not marker_file.read(r.data).present, marker_file.read(r.data).code
    assert first_night.state(r.data) == ("pending" if by_hand else "passed")


# ---- an old yes never clears a newer stop, whatever the clocks say ----------------------------------------------------
def _polls(r: Rig, n: int, s: float = 2) -> None:
    for _ in range(n):
        proto.later(r, s)
        r.beat()
        r.gw.poll()


def _next_night(r: Rig) -> None:
    r.arm_record = None
    r.gw.poll()
    r.clock.t = (r.clock.t + dt.timedelta(days=1)).astimezone(ET).replace(hour=9, minute=48, second=0, microsecond=0)
    r.verify_pager()
    _polls(r, 2)
    take(r)


BEHIND = [dt.timedelta(minutes=5), dt.timedelta(hours=15), dt.timedelta(days=1), dt.timedelta(days=3)]


@pytest.mark.parametrize("memory", ["kept", "gone", "unreadable"])
@pytest.mark.parametrize("starts", [1, 2])
@pytest.mark.parametrize("renewed", [None, "seen", "never_seen"])
@pytest.mark.parametrize("behind", BEHIND, ids=str)
def test_hole_b_a_restart_on_a_slow_clock_is_not_ended_by_the_yes_from_before_it(
    tmp_path: Path, behind: dt.timedelta, renewed: str | None, starts: int, memory: str
) -> None:
    """The host restarts under the automatic arming with its clock behind, for some polls or for one more restart,
    and then it is right again. The yes was given before all of that (also when it was renewed after the take)."""
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    taken_and_confirmed(r)
    r.clock.t = r.clock.t.astimezone(ET).replace(hour=10, minute=0)
    if renewed:
        r.auto = {**r.auto, "granted_at": r.clock().isoformat()}
    if renewed == "seen":
        _polls(r, 1)
    if memory == "gone":
        (r.data / marker_file.YES_FILE).unlink()
    elif memory == "unreadable":
        (r.data / marker_file.YES_FILE).write_text("{")
    good = r.clock.t
    r.clock.t = good - behind
    for _ in range(starts):
        r.restart()
        _polls(r, 3)
    assert marker_file.read(r.data).present
    r.clock.t = good + dt.timedelta(seconds=60)
    _polls(r, 40)
    assert marker_file.read(r.data).present and not r.gw.armed()
    _next_night(r)
    assert not r.gw.armed() and SUSPENDED_CODE in r.gw.arm_refused
    r.auto = {**r.auto, "granted_at": r.clock().isoformat()}  # and a yes given now does end it
    _polls(r, 20)
    assert not marker_file.read(r.data).present


def test_hole_b_a_yes_read_in_the_poll_of_the_stop_itself_is_not_after_it(tmp_path: Path) -> None:
    """The api's state of a poll was read before a stop found later in that poll: the next poll's counts."""
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    taken_and_confirmed(r)
    r.clock.t -= dt.timedelta(minutes=5)
    r.gw.latches.trip("day", r.gw.ny_date().isoformat(), "DAY_LOSS", r.clock())
    r.auto = {**r.auto, "granted_at": (r.clock() - dt.timedelta(minutes=1)).isoformat()}
    r.gw.poll()
    m = marker_file.read(r.data)
    assert m.present and marker_file.known(r.data).seen is None
    r.auto = {**r.auto, "granted_at": (r.clock() + dt.timedelta(minutes=3)).isoformat()}  # before the stop, truly
    _polls(r, 1)
    late = marker_file.read(r.data)
    assert marker_file.known(r.data).seen == late.ts and late.ts is not None and m.ts is not None and late.ts > m.ts


def test_hole_b_a_yes_read_before_a_disarm_of_the_same_poll_is_not_after_it(tmp_path: Path) -> None:
    """As above for a stop that the gateway finds between its read of the api and the chain's step."""
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    taken_and_confirmed(r)
    r.contracts_ok = False
    proto.later(r, 2)
    r.beat()
    r.gw.poll()
    m = marker_file.read(r.data)
    assert m.code == "CONTRACT_MISMATCH" and marker_file.known(r.data).seen is None
    r.contracts_ok = True
    _polls(r, 1)
    assert marker_file.known(r.data).seen == marker_file.read(r.data).ts


def test_hole_c1_a_refusal_is_final_for_the_night_also_when_the_clock_was_a_day_ahead_in_between(
    tmp_path: Path,
) -> None:
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    r.auto["granted"] = False
    take(r)
    assert not r.gw.armed()
    good = r.clock.t
    r.auto["granted"] = True
    r.clock.t = good + dt.timedelta(days=1)
    r.restart()
    _polls(r, 2)
    r.clock.t = good + dt.timedelta(seconds=30)
    r.restart()
    _polls(r, 3)
    assert not r.gw.armed() and proto.arms(r) == 0


# ---- a confirmation first seen at or after 09:59 is none --------------------------------------------------------------
def _lands(r: Rig, ts: dt.datetime) -> None:
    assert isinstance(r, proto.AutoRig)
    day = r.gw.ny_date().isoformat()
    doc = {"schema": "quantdesk-infra/arm-confirm@1", "ny_date": day, "ts": ts.isoformat(), "figures_sha256": proto.SHA}
    (r.decisions / f"{day}.confirm.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("first", ["poll", "entry"])
def test_hole_c1_a_confirmation_that_lands_after_0959_is_not_taken_by_a_late_poll(tmp_path: Path, first: str) -> None:
    """The service stalls over the deadline. The file lands at 09:59:40, stamped 09:56:19."""
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    take(r)
    assert r.gw.armed()
    r.clock.t = T.replace(hour=9, minute=59, second=40)
    _lands(r, T.replace(hour=9, minute=56, second=19))
    r.clock.t = T.replace(hour=9, minute=59, second=42)
    if first == "entry":
        assert enter(r, "ABC")[1].status == "refused"
        assert r.chain.entry_codes(r.gw.arming) == [UNCONFIRMED_CODE]
    r.beat()
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arming is None
    n = night_file.read(r.data)
    assert n.status == night_file.DROPPED and n.codes == (UNCONFIRMED_CODE,) and not n.confirmed
    assert enter(r, "DEF")[1].status == "refused" and not marker_file.read(r.data).present


def test_hole_c1_a_confirmation_read_over_the_deadline_is_not_taken(tmp_path: Path, monkeypatch: Any) -> None:
    """The poll begins before 09:59 and has the file's answer after it."""
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    take(r)
    r.clock.t = T.replace(hour=9, minute=58, second=59)
    _lands(r, T.replace(hour=9, minute=56, second=19))
    real = confirm_file.valid

    def slow(*a: Any) -> bool:
        r.clock.t = T.replace(hour=9, minute=59, second=1)
        return real(*a)

    monkeypatch.setattr(confirm_file, "valid", slow)
    r.gw.poll()
    r.gw.poll()
    assert not r.gw.armed() and night_file.read(r.data).status == night_file.DROPPED


def test_hole_c1_a_confirmation_seen_before_0959_stands_for_the_night(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    r.clock.t = T.replace(hour=9, minute=58, second=58)
    confirm(r)
    r.clock.t = T.replace(hour=10, minute=30)
    r.beat()
    r.gw.poll()
    assert r.gw.armed() and enter(r, "ABC")[1].status == "accepted"


# ---- what the end-of-day job must still know ---------------------------------------------------------------------------
def _first_night(tmp_path: Path) -> Any:
    r = proto.rig(tmp_path, now=T - dt.timedelta(days=1))  # a journal begins with a disarm row of its own day
    r.clock.t = T
    r.verify_pager()
    _polls(r, 2)
    r.pages.clear()
    return r


def _stopped_out(r: Any) -> None:
    doc, res = enter(r, "ABC")
    assert res.status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "20.00")
    _polls(r, 2)
    r.b.fill(r.b.resting_stops("ABC")[0].id, "18.99")
    _polls(r, 3)


def _end_of_day(r: Any) -> dict[str, Any]:
    for h, m, s in ((15, 40, 0), (16, 0, 2), (16, 0, 8)):
        r.clock.t = max(r.clock.t, T.replace(hour=h, minute=m, second=s))
        r.beat()
        r.gw.poll()
    r.clock.t = T.replace(hour=16, minute=45)
    r.build(job=True)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    rows = [f for e, f in r.logs if e == "auto_night"]
    return rows[-1] if rows else {}


@pytest.mark.parametrize("what", ["nothing", "restart", "disarm", "kill"])
def test_hole_f_a_stop_of_the_night_is_not_hidden_from_the_verdict_by_a_new_yes(tmp_path: Path, what: str) -> None:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    r.clock.t = T.replace(hour=12, minute=0)
    if what == "restart":
        r.restart()
    elif what == "disarm":
        r.gw.disarm("OWNER")
    elif what == "kill":
        r.kill(1)
        proto.touch(r)
        _polls(r, 2)
        for p in r.control.iterdir():
            p.unlink()
        proto.touch(r)
    _polls(r, 3)
    r.arm_record = None if what != "nothing" else r.arm_record
    r.clock.t = T.replace(hour=14, minute=0)
    r.auto = {**r.auto, "granted_at": r.clock().isoformat()}
    _polls(r, 40)
    assert not marker_file.read(r.data).present
    got = _end_of_day(r)
    assert got["judged"] and got["traded"] and got["clean"] is (what == "nothing"), got
    assert first_night.pending(r.data) is (what != "nothing") and marker_file.read(r.data).present is (
        what != "nothing"
    )


def test_hole_c2_an_arming_the_api_withdraws_with_no_answer_to_its_take_ends_as_dropped(tmp_path: Path) -> None:
    """The api answers no report and, from 09:59, serves the arming no more; its state is readable all the time."""
    r = _first_night(tmp_path)
    r.take_answer = (None, ())
    take(r)
    confirm(r)
    r.clock.t = T.replace(minute=59)
    r.arm_record = None
    _polls(r, 1)
    n = night_file.read(r.data)
    assert not r.gw.armed() and n.status == night_file.DROPPED and n.codes == ("AUTO_TAKE_UNREPORTED",)
    r.take_answer = (200, ())
    _polls(r, 30)
    assert [(x["taken"], x["codes"]) for x in r.take_reports][-1] == (False, ["AUTO_TAKE_UNREPORTED"])
    assert _end_of_day(r) == {} and first_night.pending(r.data) and not marker_file.read(r.data).present


# ---- the page of a refused night ---------------------------------------------------------------------------------------
def test_hole_h_the_same_refusal_on_a_second_night_is_paged_again(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    r.auto["grant_figures_sha256"] = None
    take(r)
    _polls(r, 3)
    assert r.gw.arm_refused == ["AUTO_STATE_UNREADABLE"] and r.pages.count("ARM_REFUSED") == 1
    r.arm_record = None
    _polls(r, 1)
    r.clock.t = T + dt.timedelta(days=1) - dt.timedelta(minutes=8)
    r.verify_pager()
    _polls(r, 2)
    r.clock.t = T + dt.timedelta(days=1)
    _polls(r, 1)
    r.pages.clear()
    take(r)
    _polls(r, 3)
    assert r.gw.arm_refused == ["AUTO_STATE_UNREADABLE"] and r.pages.count("ARM_REFUSED") == 1


def test_hole_h_the_owners_arming_refused_at_every_poll_is_paged_once(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    r.arm_record = r.arm_doc(env="live", actor="owner", issued_at=r.clock().isoformat())
    _polls(r, 5)
    assert not r.gw.armed() and r.gw.arm_refused and r.pages.count("ARM_REFUSED") == 1


def test_hole_h_an_arming_the_journal_does_not_take_is_no_arming_and_the_api_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = proto.rig(tmp_path)
    real = r.gw.j.append

    def append(doc: Any) -> Any:
        if doc.get("type") == "arm":
            raise JournalError("full")
        return real(doc)

    monkeypatch.setattr(r.gw.j, "append", append)
    take(r)
    _polls(r, 2)
    n = night_file.read(r.data)
    assert not r.gw.armed() and n.status == night_file.REFUSED and n.codes == ("JOURNAL_FAILURE",)
    assert [(x["taken"], x["codes"]) for x in r.take_reports] == [(False, ["JOURNAL_FAILURE"])]
