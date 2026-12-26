"""The take of an automatic arming (`auto_arm.Chain.judge` and `settle`): once a night, for the one account it
exists for, with no kill since its issue, never while suspended, final at the first refusal, never again after a
restart; a restart under one writes the suspended marker; the api is told of the take and of a refused take."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from quantdesk_execution import auto_arm
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.auto_arm import marker, night, take
from unit.auto_arm_world import AUTO_ENV, OTHER_ENV, SHA, T, World


def test_take_green_is_taken_and_recorded(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    assert w.night().status == night.JUDGING  # on the disk before anything was judged
    w.settle([])
    n = w.night()
    assert n.status == night.TAKEN and n.ny_date == "2026-12-01" and n.figures_sha256 == SHA and not n.confirmed
    assert not w.marker().present and w.pages == []


def test_take_is_judged_once_in_a_process(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    calls: list[int] = []

    def pre() -> list[str]:
        calls.append(1)
        return []

    assert w.chain.judge(raw, rec, AUTO_ENV, pre, armed=False) == []
    w.settle([])
    for _ in range(3):
        w.later(2)
        assert w.chain.judge(raw, rec, AUTO_ENV, pre, armed=False) is None  # nothing more to do: it stands
    assert calls == [1] and len(w.reports) == 1


def test_take_only_in_the_one_environment_it_exists_in(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert "AUTO_ENV_NOT_ALLOWED" in w.judge(raw, rec, env=OTHER_ENV)  # the owner's policy is for the other one


def test_take_a_record_for_the_other_environment_is_refused(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record(env=OTHER_ENV.value)
    assert "AUTO_ENV_NOT_ALLOWED" in w.judge(raw, rec)
    w2 = World(tmp_path / "b")
    raw, rec = w2.record(env=OTHER_ENV.value)
    assert "AUTO_ENV_NOT_ALLOWED" in w2.judge(raw, rec, env=OTHER_ENV)  # nor with both on the other one


def test_take_an_unknown_automatic_actor_is_refused(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record(actor="auto.other")
    assert auto_arm.is_auto(rec) and "AUTO_ACTOR_UNKNOWN" in w.judge(raw, rec)


def test_take_is_auto_tells_the_owners_arming_from_the_automatic_one(tmp_path: Path) -> None:
    w = World(tmp_path)
    assert auto_arm.is_auto(w.record()[1]) and not auto_arm.is_auto(w.owner_record()) and not auto_arm.is_auto(None)


# ---- kill ------------------------------------------------------------------------------------------------------------
def _stray(w: World) -> None:
    (w.control / "stop").write_text("x")
    w.touch(T - dt.timedelta(days=1))


def _engine_kill(w: World) -> None:
    w.kill(1, "options_clone")
    w.touch(T - dt.timedelta(days=1))


def _root_kill(w: World) -> None:
    w.kill(1)
    w.touch(T - dt.timedelta(days=1))


def _no_folder(w: World) -> None:
    w.control.rename(w.tmp / "gone")


@pytest.mark.parametrize("make", [_root_kill, _engine_kill, _stray, _no_folder])
def test_take_a_kill_in_force_refuses(tmp_path: Path, make: Any) -> None:
    w = World(tmp_path)
    make(w)
    raw, rec = w.record()
    assert "KILL_IN_FORCE" in w.judge(raw, rec)


def test_take_a_kill_set_and_cleared_since_the_issue_refuses(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.later(0.5)
    w.kill(1)
    w.kill_clear()  # no file is left: only the folder's own time of last change
    w.later(1)
    assert w.judge(raw, rec) == ["KILL_SINCE_ISSUE"]


def test_take_a_kill_set_and_cleared_before_the_issue_and_after_the_last_look_refuses(tmp_path: Path) -> None:
    """The poll that takes it would find the folder changed a moment later, disarm and suspend: refused instead."""
    w = World(tmp_path)
    w.chain.started()
    w.chain.step(None)
    w.kill(1)
    w.kill_clear()
    w.later(2)
    raw, rec = w.record()
    assert take.kill_codes(rec, take.kill_view(w.chain.kill_root, w.chain.engines)) == []  # older than the arming
    codes = w.judge(raw, rec)
    assert codes == ["KILL_SINCE_ISSUE"]
    w.settle(codes)
    w.chain.step(None)
    assert w.night().status == night.REFUSED and marker.read(w.data).code == "KILL"


# ---- the suspended marker ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("how", ["written", "empty", "garbage", "a_folder", "no_permission"])
def test_take_refused_while_the_marker_is_there_or_cannot_be_read(tmp_path: Path, how: str) -> None:
    w = World(tmp_path)
    p = w.data / marker.FILE
    if how == "written":
        marker.write(w.data, "LATCH", w.t - dt.timedelta(hours=1))  # after the standing yes of the evening before
    elif how == "a_folder":
        p.mkdir()
    else:
        p.write_text("" if how == "empty" else "{")
        if how == "no_permission":
            p.chmod(0)
    raw, rec = w.record()
    try:
        codes = w.judge(raw, rec)
    finally:
        if how == "no_permission":
            p.chmod(0o644)
    assert codes == ["AUTO_SUSPENDED"]
    w.settle(codes)
    assert w.night().status == night.REFUSED and w.marker().present


def test_take_a_marker_older_than_the_standing_yes_is_cleared_and_the_arming_taken(tmp_path: Path) -> None:
    """The owner switched it on again after the stop: the api shows a yes granted after the marker's own time."""
    w = World(tmp_path)
    marker.write(w.data, "LATCH", w.t - dt.timedelta(days=2))
    older = {**w.auto, "granted_at": (w.t - dt.timedelta(days=3)).isoformat()}
    marker.note(w.data, older, after=True)  # the api was read since the stop, and the yes came after that
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    assert not w.marker().present
    assert ("auto_arm_marker_cleared", {"code": "LATCH"}) in w.logs


def test_take_a_marker_nobody_read_the_api_since_is_not_cleared_by_the_yes_found_there(tmp_path: Path) -> None:
    """The stop's own time is older than the yes, but that is two clocks: the yes may be from before it."""
    w = World(tmp_path)
    marker.write(w.data, "LATCH", w.t - dt.timedelta(days=2))
    w.start()
    raw, rec = w.record()
    assert w.judge(raw, rec) == ["AUTO_SUSPENDED"] and w.marker().present


@pytest.mark.parametrize("status", night.STATUSES)
@pytest.mark.parametrize("ahead", [1, 3, 400])
def test_take_a_record_of_a_later_day_is_a_used_try_too(tmp_path: Path, ahead: int, status: str) -> None:
    """The clock was ahead when that record was written. It took the place of today's, so today's may have been used."""
    w = World(tmp_path)
    day = (w.t.date() + dt.timedelta(days=ahead)).isoformat()
    night.write(w.data, night.Night(status, day, w.t.isoformat()), w.t)
    before = (w.data / night.FILE).read_bytes()
    raw, rec = w.record()
    w.pre_arm = ["RECONCILE_UNCLEAN"]  # nor does it wait for this process's start
    assert w.judge(raw, rec, reconciled=False) == ["AUTO_SECOND_TODAY"]
    w.settle(["AUTO_SECOND_TODAY"])
    assert (w.data / night.FILE).read_bytes() == before


@pytest.mark.parametrize("starting", [False, True])
def test_take_an_arming_issued_before_the_newest_yes_is_refused(tmp_path: Path, starting: bool) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.later(20)
    w.auto = {**w.auto, "granted_at": (w.t - dt.timedelta(seconds=5)).isoformat()}
    w.pre_arm = ["RECONCILE_UNCLEAN"] if starting else []  # it does not wait either
    assert w.judge(raw, rec, reconciled=not starting) == ["AUTO_ISSUED_BEFORE_YES", *w.pre_arm]


def test_take_an_arming_issued_before_a_yes_the_api_shows_no_more_is_refused(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    marker.note(w.data, {**w.auto, "granted_at": (w.t + dt.timedelta(seconds=5)).isoformat()}, after=True)
    w.start()
    w.later(20)
    assert w.judge(raw, rec) == ["AUTO_ISSUED_BEFORE_YES"]


def test_take_an_arming_issued_before_the_last_stop_is_refused_also_once_the_marker_is_gone(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.later(20)
    marker.write(w.data, "CLOCK_SKEW", w.t)
    (w.data / marker.FILE).unlink()  # the owner removed it on the host
    w.later(20)
    assert w.judge(raw, rec) == ["AUTO_ISSUED_BEFORE_STOP"]


def test_take_an_arming_issued_in_the_second_of_the_yes_is_not_before_it(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    raw, rec = w.record()
    assert w.judge(raw, rec) == []


def test_take_refused_when_the_night_cannot_be_recorded(tmp_path: Path) -> None:
    """The folder cannot be written: nothing on the disk would say that this night was used, or keep a stop."""
    assert os.geteuid() != 0
    w = World(tmp_path)
    raw, rec = w.record()
    w.data.chmod(0o555)
    try:
        codes = w.judge(raw, rec)
    finally:
        w.data.chmod(0o755)
    assert codes == ["AUTO_MARK_UNWRITABLE"]
    w.later(5)
    assert w.judge(raw, rec) is None  # and it stays refused when the folder is writable again


@pytest.mark.parametrize("content", ["", "{", "[]", '{"ny_date": "2026-12-01"}', '{"status": "taken"}'])
def test_take_refused_when_the_nights_record_cannot_be_read(tmp_path: Path, content: str) -> None:
    w = World(tmp_path)
    (w.data / night.FILE).write_text(content)
    w.start()
    raw, rec = w.record()
    assert w.judge(raw, rec) == ["AUTO_MARK_UNREADABLE"]
    assert (w.data / night.FILE).read_text() == content  # kept as it is, for the owner


# ---- final at the first refusal --------------------------------------------------------------------------------------
def test_take_a_refusal_is_final_also_after_one_failed_read(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.pre_arm = ["ACCOUNT_UNREADABLE"]  # one read that failed at the poll that judged it
    codes = w.judge(raw, rec)
    assert codes == ["ACCOUNT_UNREADABLE"]
    w.settle(codes)
    w.pre_arm = []
    for _ in range(4):
        w.later(2)
        assert w.judge(raw, rec) is None
    assert w.night().status == night.REFUSED and w.night().codes == ("ACCOUNT_UNREADABLE",)
    w.start()  # nor does a new process judge it again
    assert w.judge(raw, rec) == ["AUTO_RESTART"]
    assert not w.marker().present  # a refused night was never in force: a restart suspends nothing


def test_take_an_arming_already_in_force_is_not_replaced(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec, armed=True) == ["ALREADY_ARMED"]


@pytest.mark.parametrize(
    "auto", [None, {}, {"granted": True}, {"grant_figures_sha256": "zz"}, "x", {"grant_figures_sha256": 5}]
)
def test_take_refused_when_the_apis_state_gives_no_figures_hash(tmp_path: Path, auto: Any) -> None:
    """Without the grant's own hash no confirmation could ever be checked against this arming."""
    w = World(tmp_path)
    w.auto = auto
    raw, rec = w.record()
    codes = w.judge(raw, rec)
    assert codes and codes[0] == "AUTO_STATE_UNREADABLE"


def test_take_every_reason_is_listed_and_the_gateways_own_come_last(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.kill(1)
    w.pre_arm = ["RECONCILE_UNCLEAN", "LATCHED"]
    raw, rec = w.record(actor="auto.other")
    codes = w.judge(raw, rec, env=OTHER_ENV, armed=True)
    assert codes[:2] == ["AUTO_ACTOR_UNKNOWN", "AUTO_ENV_NOT_ALLOWED"] and codes[-2:] == [
        "RECONCILE_UNCLEAN",
        "LATCHED",
    ]
    assert "KILL_IN_FORCE" in codes and "ALREADY_ARMED" in codes and len(codes) == len(set(codes))


def test_take_a_second_automatic_record_the_same_day_is_refused(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.take()
    w.later(120)
    raw, rec = w.record()  # another record, issued later the same day
    assert w.judge(raw, rec) == ["AUTO_SECOND_TODAY"]
    assert w.night().status == night.TAKEN  # the first one's record stands


def test_take_the_next_day_is_a_new_night(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    w.at(16, 0, 5)
    assert w.chain.step(None) is None  # the window ended
    w.later(17 * 3600 + 48 * 60)
    w.at(9, 48)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []


# ---- restarts --------------------------------------------------------------------------------------------------------
def test_take_a_restart_under_an_automatic_arming_writes_the_marker_and_never_restores_it(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.settle([])
    w.later(5)
    w.start()
    m = w.marker()
    assert m.present and m.code == "AUTO_RESTART" and m.ts == w.t
    assert w.night().status == night.ENDED
    assert w.judge(raw, rec) == ["AUTO_RESTART"]
    w.start()  # a second restart finds nothing in force and judges nothing anew
    assert w.judge(raw, rec) == ["AUTO_RESTART"]


def test_take_a_crash_between_the_mark_and_the_journal_does_not_arm_and_suspends(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()

    def boom() -> list[str]:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        w.chain.judge(raw, rec, AUTO_ENV, boom, armed=False)
    assert w.night().status == night.JUDGING
    w.start()
    assert w.judge(raw, rec) == ["AUTO_RESTART"]
    assert w.marker().present  # nobody can say how far the take got: it counts as in force


def test_take_a_restart_days_later_still_suspends_for_the_arming_the_process_died_under(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.take()
    w.later(3 * 86400)
    w.start()
    assert w.marker().present and w.marker().code == "AUTO_RESTART"


def test_take_a_restart_with_an_unreadable_night_record_suspends(tmp_path: Path) -> None:
    w = World(tmp_path)
    (w.data / night.FILE).write_text("{")
    w.start()
    assert w.marker().present and w.marker().code == "AUTO_NIGHT_UNREADABLE"


def test_take_a_restart_with_nothing_in_force_suspends_nothing(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.start()
    assert not w.marker().present and w.pages == []


def test_take_a_scheduled_job_beside_the_gateway_never_suspends_at_its_start(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.take()
    w.start(serving=False)  # the 16:45 job builds its own objects on the same disk
    assert not w.marker().present and w.night().status == night.TAKEN


# ---- the take report -------------------------------------------------------------------------------------------------
def test_take_report_on_the_take(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == [] and w.reports == []  # nothing is told before the arming is in the journal
    w.settle([])
    assert w.reports == [
        {"schema": "quantdesk/arm_taken@1", "account_ref": "live-main", "ny_date": "2026-12-01",
         "issued_at": T.isoformat(), "taken": True, "codes": [], "ts": T.astimezone(dt.UTC).isoformat()}
    ]  # fmt: skip


def test_take_report_on_a_refused_take_with_its_codes(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.pre_arm = ["PAGER_UNVERIFIED", "LATCHED"]
    raw, rec = w.record()
    codes = w.judge(raw, rec)
    w.settle(codes)
    assert len(w.reports) == 1
    assert w.reports[0]["taken"] is False and w.reports[0]["codes"] == ["PAGER_UNVERIFIED", "LATCHED"]


def test_take_report_when_the_journal_refused_the_arming_after_a_green_judgement(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.settle(["JOURNAL_FAILURE"])
    assert w.night().status == night.REFUSED and w.reports[0]["taken"] is False
    assert w.chain.entry_codes(None) == []


def test_take_report_a_refusal_by_a_restart_is_reported_too(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.settle([])
    w.start()
    w.reports.clear()
    codes = w.judge(raw, rec)
    w.settle(codes)
    assert [(r["taken"], r["codes"]) for r in w.reports] == [(False, ["AUTO_RESTART"])]
    assert w.night().status == night.ENDED  # the record of the night that was taken is not written over


def test_take_report_that_the_api_did_not_take_is_sent_again_until_the_deadline(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(503, ()), (None, ())]  # a fault at the api, then no answer at all
    rec = w.take()
    assert len(w.reports) == 1
    w.later(2)
    w.chain.step(rec)
    assert len(w.reports) == 1  # not at every poll
    w.later(4)
    w.chain.step(rec)
    assert len(w.reports) == 2
    w.later(10)
    w.chain.step(rec)
    assert len(w.reports) == 3 and w.reports[0] == w.reports[2]
    w.later(60)
    w.chain.step(rec)
    assert len(w.reports) == 3  # taken by the api: nothing more is sent


def test_take_report_of_a_take_is_given_up_at_the_deadline(tmp_path: Path) -> None:
    """From then on the api hears only that the arming was let go (`test_auto_arm_told.py`)."""
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 50
    rec = w.take()
    w.at(9, 58, 58)
    w.chain.step(rec)
    n = len(w.reports)
    w.at(9, 59, 5)
    w.chain.step(rec)
    w.later(30)
    w.chain.step(None)
    assert len(w.reports) > n and not any(r["taken"] for r in w.reports[n:])


def test_take_report_of_a_take_is_given_up_at_the_deadline_also_when_the_arming_is_gone(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 50
    w.take()
    w.later(10)
    w.chain.step(None)  # the api serves it no more and never answered: the take is over, and that is told instead
    assert w.night().status == night.DROPPED
    w.at(9, 58, 59)
    w.chain.step(None)
    w.at(9, 59, 0)
    w.chain.step(None)
    assert [r["taken"] for r in w.reports[:2]] == [True, False] and not any(r["taken"] for r in w.reports[1:])


def test_take_report_that_raises_never_stops_the_take(tmp_path: Path) -> None:
    w = World(tmp_path)

    def boom(_doc: Any) -> Any:
        raise ConnectionError("api unreachable")

    w.chain._report_take = boom
    w.take()
    assert w.night().status == night.TAKEN


# ---- nothing wired ---------------------------------------------------------------------------------------------------
def test_take_a_gateway_with_no_chain_wired_refuses_every_automatic_arming(tmp_path: Path) -> None:
    w = World(tmp_path)
    c = auto_arm.Chain.unwired(w.data, w.now)
    raw, rec = w.record()
    assert c.judge(raw, rec, AUTO_ENV, list, armed=False) == ["AUTO_NOT_WIRED"]
    c.settle(["AUTO_NOT_WIRED"])
    assert c.judge(raw, rec, AUTO_ENV, list, armed=False) is None
    c.started()
    c.suspend("LATCH")
    assert c.step(rec) is None and c.entry_codes(rec) == ["AUTO_UNCONFIRMED"] and c.cap_qty(rec, 10) == 10
    assert c.entry_codes(w.owner_record()) == [] and c.entry_codes(None) == []
    assert list(w.data.iterdir()) == [w.data / "latches"] or list(w.data.iterdir()) == []  # it writes nothing


def test_take_report_document_is_the_apis_arm_taken_schema_and_nothing_else() -> None:
    doc = take.report_doc("live-main", "2026-12-01", T.isoformat(), False, ("KILL_IN_FORCE",), T)
    assert doc["schema"] == "quantdesk/arm_taken@1"
    assert sorted(doc) == ["account_ref", "codes", "issued_at", "ny_date", "schema", "taken", "ts"]
    assert doc["issued_at"] == T.isoformat()  # exactly as it was served: with the account it names the arming


# ---- what the api answered ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("answer", "want"),
    [
        ((200, ()), "noted"),
        ((200, []), "noted"),
        ((200, ("TAKE_REFUSED",)), "not_known"),  # a 200 that carries a code is not the api taking note
        ((200, ("NOT_TAKEN_BY_DEADLINE",)), "not_known"),
        ((200, None), "not_known"),
        ((200, "stored"), "not_known"),
        ((409, ("NO_SUCH_ARMING",)), "refused"),
        ((409, ("TAKE_REFUSED",)), "refused"),
        ((409, ("NOT_TAKEN_BY_DEADLINE",)), "refused"),
        ((422, ()), "refused"),
        ((422, ("ARMING_WITHDRAWN",)), "refused"),  # the api withdrew the night before it heard of the take
        ((422, ("NOT_TAKEN_BY_DEADLINE",)), "refused"),  # the api heard of the take too late
        ((422, ("NO_SUCH_ARMING",)), "refused"),
        ((400, ()), "refused"),
        ((401, ()), "refused"),
        ((403, ()), "refused"),
        ((404, ()), "refused"),
        ((408, ()), "not_known"),
        ((429, ()), "not_known"),
        ((500, ()), "not_known"),
        ((503, ("TAKE_REFUSED",)), "not_known"),
        ((None, ()), "not_known"),
        ((201, ()), "not_known"),
        ((204, ()), "not_known"),
        ((302, ()), "not_known"),
        (True, "not_known"),
        (False, "not_known"),
        (None, "not_known"),
        ("200", "not_known"),
        ((True, ()), "not_known"),
        (("200", ()), "not_known"),
        ((200,), "not_known"),
        ({}, "not_known"),
    ],
)
def test_take_answer_only_a_200_is_noted_a_4xx_is_the_apis_refusal_and_all_else_is_not_known(
    answer: Any, want: str
) -> None:
    assert getattr(take, "answer")(answer) == want  # noqa: B009


def test_take_no_entry_until_the_api_has_noted_the_take_even_with_a_valid_confirmation(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(503, ()), (None, ()), ("garbage", ())]
    rec = w.take()
    w.confirm()
    assert w.chain.step(rec) is None
    assert w.chain.entry_codes(rec) == ["AUTO_TAKE_UNREPORTED"]
    for wait in (5, 10, 30):
        w.later(wait)
        assert w.chain.step(rec) is None
        assert w.chain.entry_codes(rec) == ["AUTO_TAKE_UNREPORTED"]
    w.later(2)
    assert w.chain.step(rec) is None  # the answer of the fourth send: the api took note
    assert w.chain.entry_codes(rec) == []
    assert len(w.reports) == 4 and w.pages == []  # noted 47 s after the take


def test_take_never_noted_by_the_deadline_is_dropped_though_root_confirmed(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 500
    rec = w.take()
    w.confirm()
    w.at(9, 58, 59)
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) == ["AUTO_TAKE_UNREPORTED"]
    w.at(9, 59, 0)
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.night().status == night.DROPPED and not w.marker().present
    assert w.chain.entry_codes(rec) != []
    w.report_answers = []
    w.later(30)
    assert w.chain.step(rec) == auto_arm.DROP  # and an answer after the deadline changes nothing
    assert w.chain.entry_codes(rec) != []


@pytest.mark.parametrize(
    "answer",
    [(409, ("NO_SUCH_ARMING",)), (409, ("TAKE_REFUSED",)), (409, ("NOT_TAKEN_BY_DEADLINE",)), (422, ()), (403, ())],
    ids=["no_such_arming", "take_refused", "not_taken_by_deadline", "422", "403"],
)
def test_take_the_api_refusing_the_report_of_a_take_drops_the_arming_at_once(tmp_path: Path, answer: Any) -> None:
    """The api does not hold this arming as taken: nothing stays armed here on its own. Dropped with no disarm and
    no marker (the api's own record says why), paged once, and the take is never reported again."""
    w = World(tmp_path)
    w.report_answers = [answer]
    rec = w.take()
    w.confirm()
    assert w.chain.entry_codes(rec) != []  # between the answer and the poll that drops it: no entry
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.night().status == night.DROPPED and not w.marker().present
    assert w.pages.count("ARM_TAKE_REPORT_REFUSED") == 1
    assert ("auto_arm_take_report_refused", {"status": answer[0], "codes": list(answer[1])}) in w.logs
    for _ in range(3):
        w.later(10)
        assert w.chain.step(None) is None
    # the take once, and once that it was let go
    assert [(r["taken"], r["codes"]) for r in w.reports] == [(True, []), (False, ["ARM_TAKE_REPORT_REFUSED"])]
    w.start()
    raw, again = w.record()
    assert w.judge(raw, again) not in ([], None)  # and never taken again that day


@pytest.mark.parametrize("code", ["ARMING_WITHDRAWN", "NOT_TAKEN_BY_DEADLINE"])
@pytest.mark.parametrize("shape", ["the_apis_own", "nested", "not_json"])
def test_take_the_apis_422_for_a_withdrawn_or_a_late_take_drops_the_arming(
    tmp_path: Path, code: str, shape: str
) -> None:
    """The api's own answer to a take it withdrew, or heard of after the deadline, through the real client: a 422
    whose body is the api's error body (`error` and `codes`). Nothing stays armed here: dropped in the next step,
    no disarm, no marker, paged once with the api's code in the log line, the take never reported again and the
    arming never taken again that day. The status alone drops it: a body that cannot be read changes only the log."""
    w = World(tmp_path)
    posts: list[tuple[str, bool]] = []

    def api(req: httpx.Request) -> httpx.Response:
        posts.append((req.url.path, json.loads(req.content)["taken"]))
        if shape == "not_json":
            return httpx.Response(422, content=b"<html>")
        return httpx.Response(
            422, json={"error": code, "codes": [code]} if shape == "the_apis_own" else {"error": {"codes": [code]}}
        )

    w.chain._report_take = ApiClient(
        "http://api:8000", "gateway-1", SecretStr("k" * 32), transport=httpx.MockTransport(api)
    ).report_take
    rec = w.take()
    w.confirm()  # root's confirmation is valid: it does not keep an arming the api does not hold
    assert w.chain.entry_codes(rec) != []
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.night().status == night.DROPPED and not w.marker().present
    assert w.pages.count("ARM_TAKE_REPORT_REFUSED") == 1
    seen = [] if shape == "not_json" else [code]
    assert ("auto_arm_take_report_refused", {"status": 422, "codes": seen}) in w.logs
    for _ in range(3):
        w.later(10)
        assert w.chain.step(None) is None
    assert posts == [("/ingest/arm_taken", True), ("/ingest/arm_taken", False)]  # the take, and that it was let go
    raw, again = w.record()
    assert w.judge(raw, again) not in ([], None)


def test_take_the_api_refusing_the_report_of_a_refused_take_ends_the_sending(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.pre_arm = ["LATCHED"]
    w.report_answers = [(409, ("NO_SUCH_ARMING",))]
    raw, rec = w.record()
    w.settle(w.judge(raw, rec))
    for _ in range(3):
        w.later(10)
        assert w.chain.step(None) is None
    assert len(w.reports) == 1 and w.night().status == night.REFUSED


def test_take_a_200_that_comes_back_at_or_after_the_deadline_is_not_the_api_taking_note(tmp_path: Path) -> None:
    """The api answers 200 to a take it hears of too late, and has withdrawn the night by then: an answer that
    comes back at 09:59 or later, by this clock, notes nothing."""
    w = World(tmp_path)
    w.report_answers = [(None, ())]
    rec = w.take()
    w.confirm()
    w.at(9, 58, 59)

    def slow(doc: Any) -> Any:
        w.reports.append(dict(doc))
        w.at(9, 59, 0)  # the answer took until the deadline
        return 200, ()

    w.chain._report_take = slow
    w.chain.step(rec)
    assert w.chain.entry_codes(rec) == ["AUTO_TAKE_UNREPORTED"]
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.chain.entry_codes(rec) != [] and w.night().status == night.DROPPED
    assert [r["taken"] for r in w.reports] == [True, True, False]


def test_take_report_pages_are_paged_again_on_a_later_night(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(409, ("NO_SUCH_ARMING",))]
    rec = w.take()
    assert w.chain.step(rec) == auto_arm.DROP
    w.t = w.t + dt.timedelta(days=1)
    w.chain.step(None)
    w.report_answers = [(409, ("NO_SUCH_ARMING",))]
    rec = w.take()
    assert w.chain.step(rec) == auto_arm.DROP
    w.t = w.t + dt.timedelta(days=1)
    w.chain.step(None)
    for _ in range(2):
        w.report_answers = [(None, ())] * 99
        rec = w.take()
        w.later(60)
        w.chain.step(rec)
        w.t = w.t + dt.timedelta(days=1)
        w.chain.step(None)
        w.report_answers = []
        w.chain.step(None)
    assert w.pages.count("ARM_TAKE_REPORT_REFUSED") == 2 and w.pages.count("ARM_TAKE_REPORT_FAILED") == 2


# ---- nothing of last night counts tonight ------------------------------------------------------------------------------
def _next_night(w: World) -> None:
    w.chain.step(None)
    w.reports.clear()
    w.t = w.t.replace(hour=9, minute=48, second=0) + dt.timedelta(days=1)
    w.chain.step(None)
    w.reports.clear()
    w.pages.clear()


def test_take_last_nights_refusal_by_the_api_does_not_drop_tonights_arming(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(409, ("NO_SUCH_ARMING",))]
    assert w.chain.step(w.take()) == auto_arm.DROP
    _next_night(w)
    rec = w.take()
    w.confirm()
    for _ in range(3):
        assert w.chain.step(rec) is None
        w.later(2)
    assert w.chain.entry_codes(rec) == [] and w.night().status == night.TAKEN


def test_take_last_nights_note_and_confirmation_open_nothing_tonight(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = w.take()
    w.confirm()
    w.chain.step(rec)
    assert w.chain.entry_codes(rec) == []
    _next_night(w)
    w.report_answers = [(None, ())] * 500
    rec = w.take()
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    w.confirm()
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) == ["AUTO_TAKE_UNREPORTED"]
    w.at(9, 59, 0)
    assert w.chain.step(rec) == auto_arm.DROP


# ---- the page about a take the api did not note ------------------------------------------------------------------------
def test_take_not_noted_is_paged_only_60_s_after_the_take_and_once(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 500
    rec = w.take()
    for _ in range(59):
        w.later(1)
        w.chain.step(rec)
    assert len(w.reports) >= 3 and w.pages == []
    w.later(1)
    w.chain.step(rec)
    assert w.pages == ["ARM_TAKE_REPORT_FAILED"]
    for _ in range(100):
        w.later(1)
        w.chain.step(rec)
    assert w.pages == ["ARM_TAKE_REPORT_FAILED"]


def test_take_noted_within_60_s_is_never_paged(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 3
    rec = w.take()
    for _ in range(200):
        w.later(1)
        w.chain.step(rec)
    assert len(w.reports) == 4 and w.pages == []


def test_take_not_noted_is_paged_also_when_it_was_let_go_meanwhile(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(9, 58, 30)
    w.report_answers = [(None, ())] * 500
    rec = w.take()
    w.confirm()
    w.at(9, 59, 0)
    assert w.chain.step(rec) == auto_arm.DROP and w.pages == []
    w.at(9, 59, 30)
    w.chain.step(None)
    assert w.pages == ["ARM_TAKE_REPORT_FAILED"]


def test_take_a_refusal_the_api_does_not_answer_is_not_a_take_that_was_not_noted(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 500
    raw, rec = w.record()
    codes = w.judge(raw, rec, env=OTHER_ENV)
    assert codes
    w.settle(codes)
    for _ in range(120):
        w.later(1)
        w.chain.step(None)
    assert len(w.reports) >= 4 and w.pages == []


def test_take_a_report_names_16_codes_at_most() -> None:
    doc = take.report_doc("live-main", "2026-12-01", T.isoformat(), False, [f"C{i}" for i in range(40)], T)
    assert doc["codes"] == [f"C{i}" for i in range(16)]
