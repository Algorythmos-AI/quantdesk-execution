"""The gateway's hooks into the automatic-arming chain, through the real gateway on doubles."""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.safety import AccountPolicy, ArmingRecord

from doubles.rig import Rig, calendar
from quantdesk_execution.auto_arm import marker, night, suspended
from quantdesk_execution.broker.base import TransportError
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _to, confirm, enter, take, taken_and_confirmed
from unit.test_d032_env import LAB, PAPER_NUMBER


def disarm_rows(r: Rig) -> list[str]:
    return [x["reason_code"] for x in r.journal.records()[1:] if x.get("type") == "disarm"]  # [0]: the journal's start


def test_hook_a_gateway_with_no_chain_wired_refuses_an_automatic_arming(tmp_path: Path) -> None:
    """Whoever builds a gateway without the chain gets one that never takes an automatic record as the owner's."""
    r = Rig(tmp_path, now=proto.T)
    r.b.account_number = PAPER_NUMBER
    r.policy = AccountPolicy(
        env=Environment("paper"), account_ref="live-main", account_number=PAPER_NUMBER, deny=frozenset({LAB})
    )
    r.build()
    r.verify_pager()
    r.beat()
    r.gw.poll()
    r.gw.poll()
    proto.issue(r)
    for _ in range(3):
        proto.later(r, 2)
        r.gw.poll()
    assert not r.gw.armed() and r.gw.arming is None and proto.arms(r) == 0
    assert r.gw.arm_refused == ["AUTO_NOT_WIRED"]
    r.arm(env="paper", issued_at=r.clock().isoformat())  # the owner's own arming is taken as before
    assert r.gw.armed()


def test_hook_the_other_environment_refuses_the_automatic_arming(tmp_path: Path) -> None:
    r = proto.AutoRig(tmp_path, now=proto.T)  # the rig's own policy: the other environment
    r.verify_pager()
    proto.touch(r, proto.T - dt.timedelta(days=1))
    r.chain.started()
    r.beat()
    r.gw.poll()
    r.gw.poll()
    proto.issue(r, env=r.policy.env.value)
    r.gw.poll()
    assert not r.gw.armed() and "AUTO_ENV_NOT_ALLOWED" in r.gw.arm_refused and proto.arms(r) == 0
    assert r.take_reports[-1]["taken"] is False


def test_hook_the_take_and_a_refused_take_are_reported_to_the_api(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    assert r.gw.armed()
    assert [(x["taken"], x["codes"], x["ny_date"]) for x in r.take_reports] == [(True, [], "2026-12-01")]
    assert r.take_reports[0]["issued_at"] == r.arm_record["issued_at"]  # type: ignore[index]
    r2 = proto.rig(tmp_path / "second")
    r2.kill(1)
    take(r2)
    assert not r2.gw.armed()
    assert [x["taken"] for x in r2.take_reports] == [False] and "KILL_IN_FORCE" in r2.take_reports[0]["codes"]


def test_hook_a_restart_under_an_automatic_arming_suspends_and_never_restores_it(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    proto.later(r, 30)
    r.restart()
    r.beat()
    for _ in range(3):
        proto.later(r, 2)
        r.gw.poll()
    assert not r.gw.armed() and r.gw.arming is None and proto.arms(r) == 1
    m = marker.read(r.data)
    assert m.present and m.code == "AUTO_RESTART"
    assert not (r.data / "armed").exists()  # nothing is "waiting to be restored": the deploy marker goes
    assert night.read(r.data).status == night.ENDED


def test_hook_an_automatic_arming_first_read_long_after_a_restart_is_not_restored(tmp_path: Path) -> None:
    """The api is down for the first polls after the restart, so when it serves the arming again the view is
    reconciled and nothing of the gateway's own refuses it: the owner's arming would be restored here."""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    r.arm_down = True
    r.restart()
    for _ in range(3):
        proto.later(r, 2)
        r.beat()
        r.gw.poll()
    assert r.gw.reconcile_clean
    r.arm_down = False
    for _ in range(3):
        proto.later(r, 2)
        r.beat()
        r.gw.poll()
        assert r.gw.arming is None and not r.gw.armed()
    assert "AUTO_RESTART" in r.gw.arm_refused and not (r.data / "armed").exists()


def test_hook_a_dropped_arming_writes_no_disarm_row_and_removes_the_armed_marker(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    take(r)
    assert (r.data / "armed").exists()
    _to(r, 9, 59, 1)
    assert r.gw.arming is None and not r.gw.armed()
    assert disarm_rows(r) == [] and r.disarm_reports == [] and not marker.read(r.data).present
    assert not (r.data / "armed").exists()
    assert night.read(r.data).status == night.DROPPED
    confirm(r)
    _to(r, 10, 5)
    assert r.gw.arming is None  # the record the api still serves is never taken again


def test_hook_first_night_an_entry_for_ten_is_one_contract(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    doc, t = r.entered(qty=10)
    assert t.qty == 1 and r.trade(doc).held == 1


def test_hook_a_kill_under_the_owners_arming_writes_the_marker_and_changes_nothing_else(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    r.arm(env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed()
    proto.later(r, 5)
    r.kill(1)
    proto.touch(r)
    r.gw.poll()
    assert marker.read(r.data).code == "KILL"
    assert r.gw.arming is not None and disarm_rows(r) == [] and r.disarm_reports == []  # as before the chain


def _reported(r: Rig) -> list[str]:
    return [x["reason_code"] for x in r.disarm_reports]


@pytest.mark.parametrize("cleared", [False, True], ids=["in_force", "set_and_cleared_between_two_polls"])
def test_hook_a_real_kill_under_the_automatic_arming_is_the_owners_disarm(tmp_path: Path, cleared: bool) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    r.kill(1)
    if cleared:
        (r.control / "ROOT").unlink()
    proto.touch(r)
    r.gw.poll()
    assert not r.gw.armed() and disarm_rows(r) == _reported(r) == ["OWNER"]
    assert marker.read(r.data).code == "KILL"


def test_hook_a_kill_folder_that_cannot_be_read_under_the_automatic_arming_is_a_fault_never_the_owners_act(
    tmp_path: Path,
) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    r.control.rename(tmp_path / "gone")
    for _ in range(2):
        proto.later(r, 2)
        r.gw.poll()
    assert not r.gw.armed() and disarm_rows(r) == _reported(r) == ["CONTRACT_MISMATCH"]
    assert marker.read(r.data).code == "KILL_UNREADABLE"


def test_hook_an_unreadable_kill_folder_and_then_a_real_kill_are_journalled_as_what_each_was(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    (r.control / "stop").write_text("x")
    proto.touch(r)
    r.gw.poll()
    first = marker.read(r.data)
    proto.later(r, 2)
    r.kill(1)
    r.gw.poll()
    assert not r.gw.armed() and disarm_rows(r) == _reported(r) == ["CONTRACT_MISMATCH", "OWNER"]
    m = marker.read(r.data)
    assert m.code == first.code == "KILL_UNREADABLE"  # the first stop's code
    assert m.ts is not None and first.ts is not None and m.ts > first.ts  # the last one's time


def test_hook_every_disarm_names_its_reason_in_the_marker(tmp_path: Path) -> None:
    from quantdesk_core.safety import DisarmReason

    r = proto.rig(tmp_path, now=proto.T.replace(hour=20))  # nothing armed, in the evening
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    doc = json.loads((r.data / marker.FILE).read_text())
    assert doc["code"] == "CLOCK_SKEW" and dt.datetime.fromisoformat(doc["ts"]) == r.clock()


def test_hook_an_entry_under_the_automatic_arming_is_refused_before_the_confirmation_and_makes_no_trade(
    tmp_path: Path,
) -> None:
    r = proto.rig(tmp_path)
    take(r)
    _doc, res = enter(r, "ABC")
    assert res.status == "refused" and res.codes[0] == "AUTO_UNCONFIRMED"
    assert list((r.data / "trades").glob("qd-*.json")) == []  # so it does not use the first night's one entry
    proto.later(r, 10)
    confirm(r)
    _doc, res = enter(r, "XYZ")
    assert res.status == "accepted", res.codes
    assert r.clock().astimezone(ET).hour == 9


@pytest.mark.parametrize("read", ["account_unreadable", "calendar_stale"])
def test_decision_to_revisit_one_failed_read_at_take_is_final_for_the_night(tmp_path: Path, read: str) -> None:
    """Carried from the prototype's hole tests. One read that failed at the single poll that judged the arming,
    healed two seconds later while the record is still served: the night stays off, in this process and in the
    next. Whether a transient read should cost the whole night is the owner's decision; until he takes it, this is
    the behaviour."""
    r = proto.rig(tmp_path)
    real_account, real_calendar = r.b.account, r.gw.calendar

    def down() -> Any:
        raise TransportError("HTTP 503")

    if read == "account_unreadable":
        r.b.account = down  # type: ignore[method-assign]
    else:
        r.market.cal = None
        r.gw.calendar = None
    proto.issue(r)
    r.gw.poll()
    assert not r.gw.armed() and read.upper() in r.gw.arm_refused, r.gw.arm_refused
    r.b.account = real_account  # type: ignore[method-assign]
    r.gw.calendar = real_calendar
    r.market.cal = calendar()
    proto.later(r, 2)
    r.beat()
    r.gw.poll()
    assert r.arm_record is not None
    rec = ArmingRecord.from_dict(r.arm_record)
    assert r.gw.pre_arm_codes(rec, r.gw._view()) == []  # nothing of the gateway's own refuses it now
    for _ in range(5):
        proto.later(r, 5)
        r.beat()
        r.gw.poll()
        assert not r.gw.armed()
    r.restart()
    r.beat()
    r.gw.poll()
    r.gw.poll()
    assert not r.gw.armed() and proto.arms(r) == 0
    assert r.take_reports and not any(x["taken"] for x in r.take_reports)  # the api is told, each time, that none was


@pytest.mark.parametrize("code", ["NO_SUCH_ARMING", "TAKE_REFUSED", "NOT_TAKEN_BY_DEADLINE"])
def test_hook_the_api_refusing_the_take_report_drops_the_arming_in_the_poll_that_picks_it_up(
    tmp_path: Path, code: str
) -> None:
    """The api does not hold the arming as taken: the next poll lets it go, as it lets an unconfirmed one go (no
    disarm row, no disarm report, no suspended marker), and no entry was possible in between."""
    r = proto.rig(tmp_path)
    r.take_answer = (409, (code,))
    proto.issue(r)
    r.gw.poll()
    assert r.gw.armed() and enter(r, "DEF")[1].status == "refused" and r.b.orders == {}
    r.gw.poll()
    assert r.gw.arming is None and not r.gw.armed() and proto.arms(r) == 1
    assert disarm_rows(r) == [] and r.disarm_reports == [] and not marker.read(r.data).present
    assert night.read(r.data).status == night.DROPPED and "ARM_TAKE_REPORT_REFUSED" in r.pages
    confirm(r)
    _doc, res = enter(r, "ABC")
    assert res.status == "refused"
    assert [x["taken"] for x in r.take_reports] == [True, False]  # the take, and in the poll that let it go that it did


@pytest.mark.parametrize("code", ["ARMING_WITHDRAWN", "NOT_TAKEN_BY_DEADLINE"])
def test_hook_the_apis_422_for_a_withdrawn_or_a_late_take_leaves_the_gateway_disarmed(
    tmp_path: Path, code: str
) -> None:
    """What the api answers when it withdrew the night, or heard of the take after the deadline: the gateway is
    not armed after the poll that picks the answer up, with a valid confirmation or without, and no order goes out."""
    r = proto.rig(tmp_path)
    r.take_answer = (422, (code,))
    proto.issue(r)
    confirm(r)
    r.gw.poll()
    assert r.gw.arming is None and not r.gw.armed()
    assert disarm_rows(r) == [] and r.disarm_reports == [] and not marker.read(r.data).present
    assert night.read(r.data).status == night.DROPPED and r.pages.count("ARM_TAKE_REPORT_REFUSED") == 1
    _doc, res = enter(r, "ABC")
    assert res.status == "refused" and r.b.orders == {}
    for _ in range(3):
        r.beat()
        r.gw.poll()
    assert r.gw.arming is None and [x["taken"] for x in r.take_reports] == [True, False] and proto.arms(r) == 1


@pytest.mark.parametrize("answer", [(503, ()), (None, ()), True, None])
def test_hook_a_take_report_with_no_readable_answer_gives_no_entry_and_no_arming_after_the_deadline(
    tmp_path: Path, answer: Any
) -> None:
    r = proto.rig(tmp_path)
    r.take_answer = answer
    take(r)
    confirm(r)  # root confirmed; the api never said it took note
    _doc, res = enter(r, "ABC")
    assert res.status == "refused" and res.codes[0] == "AUTO_TAKE_UNREPORTED"
    _to(r, 9, 58, 59)
    assert r.gw.arming is not None and len(r.take_reports) > 2  # held, sent again and again, still locked
    _to(r, 9, 59, 1)
    assert r.gw.arming is None and not r.gw.armed()
    assert disarm_rows(r) == [] and not marker.read(r.data).present
    assert night.read(r.data).status == night.DROPPED


# ---- what the joined gateway added since the hooks were written ------------------------------------------------------
def test_hook_a_dropped_arming_leaves_no_kept_answer_that_says_armed(tmp_path: Path) -> None:
    """The gateway keeps each engine's last state answer for a read that cannot have the lock, and drops it BEFORE
    the arming ends (G-2). The end of an unconfirmed arming is such an end."""
    r = proto.rig(tmp_path)
    take(r)
    r.gw.poll()
    assert [doc["armed"] for _at, doc, _end in r.gw._kept.values()] == [True, True]
    kept: list[int] = []
    inner = r.gw._marker

    def marker_off(on: bool) -> None:
        kept.append(len(r.gw._kept))
        inner(on)

    r.gw._marker = marker_off  # type: ignore[method-assign]
    r.clock.t = r.clock.t.astimezone(ET).replace(hour=9, minute=59, second=1)
    r.gw.poll()
    assert r.gw.arming is None and kept == [0]
    assert not any(doc["armed"] for _at, doc, _end in r.gw._kept.values())  # what this poll kept instead


def test_hook_an_api_that_hangs_on_the_markers_report_holds_no_poll_and_no_stop(tmp_path: Path) -> None:
    """The report leaves on a thread of its own: while the api holds it, polls end, an entry fills and its stop
    rests at the broker."""
    r = proto.rig(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def hung(_doc: Any) -> Any:
        entered.set()
        release.wait(30)
        return 200, ()

    r.chain.switch = suspended.Reporter("live-main", hung, r.clock, r._log)
    try:
        taken_and_confirmed(r)
        assert entered.wait(5)
        doc, t = r.entered(qty=10)
        assert r.trade(doc).held == 1 and r.gw._stop_working(t)
        assert not release.is_set() and r.gw.armed()
        assert not marker.read(r.data).present and "auto_suspended_report_failed" not in [e for e, _ in r.logs]
    finally:
        release.set()
