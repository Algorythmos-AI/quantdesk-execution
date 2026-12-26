"""Automatic arming: single lines that no other test would miss. Each test here fails when its one line is changed."""

from __future__ import annotations

import datetime as dt
import json
import os
import runpy
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import Rig
from quantdesk_execution import auto_arm
from quantdesk_execution.auto_arm import clean, confirm, first_night, marker, night, requester, take
from quantdesk_execution.risk.latches import durable_remove, durable_write
from quantdesk_execution.types import AssetClass
from unit.auto_arm_world import AUTO_ENV, ENGINES, OTHER_ENV, SHA, T, World
from unit.test_auto_arm_flat_view import Desk

TODAY = T.date()


def _full(*_a: Any, **_k: Any) -> None:
    raise OSError(28, "full")


def _anything() -> Any:
    return None


def _readable(monkeypatch: pytest.MonkeyPatch, write: Any) -> None:
    monkeypatch.setattr(marker, "durable_write", write)


# ---- the chain -------------------------------------------------------------------------------------------------------
def test_edge_a_second_stop_that_cannot_be_written_is_paged_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, real = World(tmp_path), durable_write
    for n in (1, 2):
        _readable(monkeypatch, _full)
        w.chain.suspend(f"FAULT_{n}")
        assert w.pages.count("AUTO_SUSPEND_UNWRITTEN") == n
        _readable(monkeypatch, real)
        w.later(2)
        w.chain.step(None)
        assert w.marker().present
        w.later(60)


def test_edge_a_start_under_a_kill_beside_a_stray_file_is_a_kill(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.kill()
    (w.control / "stray").mkdir()
    w.touch()
    w.start()
    assert w.marker().code == "KILL"


def test_edge_a_used_night_still_names_what_else_is_wrong_with_the_record(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.take()
    w.later(5)
    raw, rec = w.record()
    codes = w.judge(raw, rec, env=OTHER_ENV)
    assert codes == ["AUTO_ENV_NOT_ALLOWED", "AUTO_SECOND_TODAY"]


def test_edge_a_stop_still_owed_is_written_by_the_judgement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w, real = World(tmp_path), durable_write
    _readable(monkeypatch, _full)
    w.chain.suspend("FAULT")
    _readable(monkeypatch, real)
    raw, rec = w.record()
    assert "AUTO_SUSPENDED" in w.judge(raw, rec) and w.marker().code == "FAULT"


def test_edge_nothing_waits_while_a_stop_is_owed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = World(tmp_path)
    _readable(monkeypatch, _full)
    w.chain.suspend("FAULT")
    w.pre_arm = ["RECONCILE_UNCLEAN"]
    raw, rec = w.record()
    codes = w.judge(raw, rec, reconciled=False)
    assert codes is not None and "AUTO_SUSPENDED" in codes


def test_edge_the_record_of_a_refusal_holds_the_close_and_that_it_is_untold(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.held = []  # the api has not answered
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle(["JOURNAL_FAILURE"])
    n = w.night()
    assert n.untold and n.until == rec.expires_at.astimezone(T.tzinfo).isoformat() and not n.confirmed


def test_edge_two_reports_owed_take_turns(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 99
    for other in ("2026-12-01T09:48:00-05:00", "2026-12-01T09:48:01-05:00"):
        w.chain._owe("2026-12-01", other, ("X",), "2026-12-01T16:00:00-05:00", w.t)
    for _ in range(4):
        w.chain.step(None)
        w.later(60)
    told = [d["issued_at"][17:19] for d in w.reports]
    assert told == ["00", "01", "00", "01"]


def test_edge_the_answer_about_one_arming_does_not_settle_another(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(200, ()), (None, ())]
    w.chain._owe("2026-12-01", "2026-12-01T09:47:00-05:00", ("X",), "2026-12-01T16:00:00-05:00", w.t)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle(["JOURNAL_FAILURE"])
    w.chain.step(None)
    w.later(1)
    w.chain.step(None)
    assert len(w.reports) == 2 and w.night().untold  # the first was the other arming's


def test_edge_the_api_refusing_to_hear_of_a_refusal_drops_nothing_later(tmp_path: Path) -> None:
    """Its 4xx to an older refusal is not its refusal of the arming that is in force."""
    w = World(tmp_path)
    w.report_answers = [(422, ("INVALID",))]
    w.chain._owe("2026-12-01", "2026-12-01T09:47:00-05:00", ("X",), "2026-12-01T16:00:00-05:00", w.t)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    for _ in range(4):
        assert w.chain.step(rec) is None
        w.later(1)
    assert w.night().status == night.TAKEN


@pytest.mark.parametrize(("at", "told"), [((9, 58, 59), 1), ((9, 59, 0), 0)])
def test_edge_a_take_still_owed_at_the_deadline_is_not_told(tmp_path: Path, at: Any, told: int) -> None:
    w = World(tmp_path)
    w.at(*at)
    w.chain._owe("2026-12-01", "2026-12-01T09:47:00-05:00", (), "2026-12-01T16:00:00-05:00", w.t)
    w.chain.step(None)
    assert [r["taken"] for r in w.reports] == [True] * told


def test_edge_a_long_list_of_codes_is_logged_short(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(422, tuple(f"C{i}" for i in range(40)))]
    w.take()
    (row,) = [f for e, f in w.logs if e == "auto_arm_take_report_refused"]
    assert len(row["codes"]) == 16


def test_edge_the_same_disarm_found_again_after_quiet_polls_is_a_new_stop(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.chain.suspend("CLOCK_SKEW")
    first = w.marker().ts
    for _ in range(3):
        w.later(1)
        w.chain.step(None)
    w.chain.suspend("CLOCK_SKEW")
    assert w.marker().ts > first


def test_edge_a_disarm_said_again_at_every_poll_is_one_stop(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.chain.step(None)
    w.chain.suspend("CLOCK_SKEW")
    first = w.marker().ts
    for _ in range(5):
        w.later(1)
        w.chain.step(None)
        w.chain.suspend("CLOCK_SKEW")
    assert w.marker().ts == first


def test_edge_a_latch_that_lasts_is_one_stop(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.latches.trip("day", TODAY.isoformat(), "DAY_LOSS", w.t)
    w.chain.step(None)
    first = w.marker().ts
    for _ in range(3):
        w.later(60)
        w.chain.step(None)
    assert w.marker().ts == first


@pytest.mark.parametrize(
    ("day", "status", "want"),
    [("2026-12-01", night.JUDGING, ["AUTO_FIRST_NIGHT_ONE_ENTRY"]), ("2026-11-30", night.ENDED, [])],
)
def test_edge_the_one_entry_that_was_used_is_named_for_the_night_of_today_only(
    tmp_path: Path, day: str, status: str, want: list[str]
) -> None:
    w = World(tmp_path)
    night.write(w.data, night.Night(status, day, f"{day}T09:48:00-05:00"), w.t)
    w.trade_file()
    assert w.chain.entry_codes(None) == want


# ---- the take ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status", [408, 425, 429])
def test_edge_a_4xx_that_says_later_is_not_the_apis_refusal(status: int) -> None:
    assert take.answer((status, ())) == take.NOT_KNOWN


@pytest.mark.parametrize(("ahead", "want"), [(60, []), (61, ["AUTO_NOT_TODAY"])])
def test_edge_an_arming_more_than_60_s_ahead_is_not_tonights(tmp_path: Path, ahead: int, want: list[str]) -> None:
    w = World(tmp_path)
    _, rec = w.record(issued_at=(T + dt.timedelta(seconds=ahead)).isoformat())
    assert take.record_codes(rec, AUTO_ENV, T) == want


def test_edge_a_kill_folder_changed_in_the_second_of_the_issue_is_a_kill_since(tmp_path: Path) -> None:
    w = World(tmp_path)
    _, rec = w.record()
    w.touch(T)
    assert take.kill_codes(rec, take.kill_view(w.control, ENGINES)) == ["KILL_SINCE_ISSUE"]


@pytest.mark.parametrize(
    ("end", "want"), [((13, 0), (13, 0)), ((9, 47), (16, 0)), ((16, 15), (16, 0))], ids=["half", "past", "late"]
)
def test_edge_the_api_is_told_up_to_the_armings_own_end(tmp_path: Path, end: Any, want: Any) -> None:
    _, rec = World(tmp_path).record(
        issued_at=(T - dt.timedelta(minutes=5)).isoformat(),
        expires_at=T.replace(hour=end[0], minute=end[1]).isoformat(),
    )
    assert take.close_of(rec, T) == T.replace(hour=want[0], minute=want[1])


# ---- the files -----------------------------------------------------------------------------------------------------------
def test_edge_a_night_not_clean_whose_file_is_gone_again_was_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    night.write(tmp_path, night.Night(night.ENDED, "2026-12-01", T.isoformat()), T)
    monkeypatch.setattr(marker, "write", lambda *_a: None)
    out = clean.settle_night(
        tmp_path, TODAY, T.replace(hour=16, minute=45), positions=None, reconcile_ok=True, journal_ok=True, records=[],
        lost_page=False, close=T.replace(hour=16, minute=0),
    )  # fmt: skip
    assert out.judged and not out.written


@pytest.mark.parametrize("over", [{"ny_date": "1 December"}, {"ny_date": "2026-12-1"}, {"until": 5}, {"until": ["x"]}])
def test_edge_a_night_record_with_a_damaged_field_is_unreadable(tmp_path: Path, over: dict[str, Any]) -> None:
    night.write(tmp_path, night.Night(night.TAKEN, "2026-12-01", T.isoformat(), until=T.isoformat()), T)
    p = tmp_path / night.FILE
    assert night.read(tmp_path).status == night.TAKEN
    p.write_text(json.dumps({**json.loads(p.read_text()), **over}))
    assert night.read(tmp_path).status == night.UNREADABLE


def test_edge_a_marker_that_is_there_again_was_not_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker.write(tmp_path, "KILL", T)
    seen = {"granted": True, "granted_at": (T - dt.timedelta(hours=1)).isoformat()}
    marker.note(tmp_path, seen, after=True)
    yes = {"granted": True, "granted_at": (T + dt.timedelta(hours=1)).isoformat()}

    def back(p: Path) -> None:
        text = p.read_text()
        durable_remove(p)
        p.write_text(text)

    monkeypatch.setattr(marker, "durable_remove", back)
    assert marker.clear_if_granted(tmp_path, yes) is False


def test_edge_a_confirmation_that_is_valid_up_to_the_limit_and_goes_on_is_none(tmp_path: Path) -> None:
    now = T + dt.timedelta(minutes=2)
    doc = {"schema": "quantdesk-infra/arm-confirm@1", "ny_date": "2026-12-01", "ts": now.isoformat()}
    body = json.dumps({**doc, "figures_sha256": SHA})
    f = tmp_path / "2026-12-01.confirm.json"
    f.write_text(body)
    assert confirm.valid(tmp_path, now, SHA, T.isoformat())
    f.write_text(body + " " * (confirm.MAX_BYTES + 1 - len(body)))  # white space: still one JSON document
    assert not confirm.valid(tmp_path, now, SHA, T.isoformat())


def test_edge_a_file_that_is_no_trade_file_is_no_entry(tmp_path: Path) -> None:
    w = World(tmp_path)
    p = w.trade_file()
    p.rename(p.with_suffix(".json.tmp"))
    assert first_night.entries_today(w.trades, TODAY, ENGINES) == 0


def test_edge_flat_view_a_second_failure_is_logged_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = Desk(tmp_path)
    d.poll()
    for n in (1, 2):
        with monkeypatch.context() as m:
            m.setattr(os, "fsync", _full)
            d.w._written = None
            d.w.write()
            d.w.write()
        assert [e for e, _ in d.events].count("flat_view_unwritten") == n
        d.w.write()


# ---- the requester ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("result", "code"),
    [("requested", 0), ("refused", 3), ("already_sent", 3), ("outside_window", 3), ("unclear", 1), ("no_decision", 1)],
)
def test_edge_requester_exit_codes(result: str, code: int) -> None:
    assert requester.Result(result, "2026-12-01").exit_code == code


def test_edge_requester_defaults_are_the_containers(monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[Any] = []
    monkeypatch.setattr(requester, "ApiClient", lambda *a: got.append(a[:2]))
    monkeypatch.setattr(requester.RequesterSecrets, "load", lambda: type("S", (), {"qd_auto_arm_key": "k"}))
    requester._client({})
    assert got == [("http://api:8000", "auto-arm")]
    folders: list[Any] = []

    def request(_api: Any, _ref: str, decisions: Path, state: Path, _now: Any) -> requester.Result:
        folders.append((str(decisions), str(state)))
        return requester.Result("requested", "2026-12-01")

    monkeypatch.setattr(requester, "request", request)
    env = {"QD_ACCOUNT_REF": "live-main"}
    assert requester.main(["request"], env, client=lambda _e: _anything(), now=lambda: T, out=lambda _s: None) == 0
    assert folders == [("/decisions", "/state")]


def test_edge_requester_the_modules_exit_code_is_the_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["auto_arm"])
    monkeypatch.setattr(sys, "stderr", open(os.devnull, "w"))  # noqa: SIM115
    with pytest.raises(SystemExit) as e:
        runpy.run_module("quantdesk_execution.auto_arm", run_name="__main__")
    assert e.value.code == requester.FAILED and auto_arm.__name__ == "quantdesk_execution.auto_arm"


# ---- the owner's arming ----------------------------------------------------------------------------------------------------
def test_edge_an_arming_refused_like_the_restored_one_of_the_same_day_is_not_paged_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.latches.trip("day", r.gw.ny_date().isoformat(), "DAY_LOSS", r.clock())
    r.restart()
    r.gw.poll()
    r.gw.poll()
    assert r.gw.arm_refused == ["LATCHED"]
    told = r.pages.count("ARM_REFUSED")
    r.clock.t += dt.timedelta(seconds=30)
    r.arm_record = r.arm_doc(issued_at=r.clock().isoformat())
    r.gw.poll()
    assert r.gw.arm_refused == ["LATCHED"] and r.pages.count("ARM_REFUSED") == told


def test_edge_a_restore_that_waited_unpaged_never_hides_the_refusal_of_the_next_arming(tmp_path: Path) -> None:
    """The restore waits for the first reconcile and is not paged; an arming refused after it, alike, is, once."""
    r = Rig(tmp_path)
    r.arm()
    r.b.pos["ZZZ"] = [5, Decimal(1), AssetClass.STOCK]  # a position no trade of the gateway explains
    r.restart()
    r.beat()
    r.gw.poll()
    assert r.gw.arm_refused == ["RECONCILE_UNCLEAN"] and "ARM_REFUSED" not in r.pages
    r.clock.t += dt.timedelta(seconds=2)
    r.arm_record = r.arm_doc(issued_at=r.clock().isoformat())
    for _ in range(3):
        r.beat()
        r.gw.poll()
        assert r.gw.arm_refused == ["RECONCILE_UNCLEAN"] and r.pages.count("ARM_REFUSED") == 1
        r.clock.t += dt.timedelta(seconds=2)


# ---- a kill while the service was down ------------------------------------------------------------------------------
def _yes_read(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.chain.step(None)
    assert marker.known(w.data).granted_at is not None and not w.marker().present
    return w


@pytest.mark.parametrize("down_s", [1, 60, 86400])
def test_edge_a_kill_set_and_cleared_while_the_service_was_down_suspends_at_the_start(
    tmp_path: Path, down_s: float
) -> None:
    w = _yes_read(tmp_path)
    w.later(5)
    w.touch()  # set and cleared: only the folder's time shows it
    w.later(down_s)
    w.start()
    assert w.marker().code == "KILL" and w.marker().ts == w.t
    w.chain.step(None)
    assert w.marker().present  # the old yes does not end it


def test_edge_a_yes_given_while_the_service_was_down_does_not_end_the_kill_found_at_the_start(tmp_path: Path) -> None:
    """The stop counts from the start, as one between two polls counts from its poll. A yes after it ends it."""
    w = _yes_read(tmp_path)
    w.later(5)
    w.touch()
    w.later(5)
    w.auto = {**w.auto, "granted": True, "granted_at": w.t.isoformat()}
    w.later(5)
    w.start()
    w.chain.step(None)
    assert w.marker().code == "KILL"
    w.later(5)
    w.auto = {**w.auto, "granted_at": w.t.isoformat()}
    w.later(60)  # past the wait between two looks at the marker
    w.chain.step(None)
    assert not w.marker().present


def test_edge_a_kill_folder_that_changed_before_the_yes_or_with_it_says_nothing_at_a_start(tmp_path: Path) -> None:
    w = _yes_read(tmp_path)
    given = marker.known(w.data).granted_at
    assert given is not None
    for before in (0, 1, 3600):
        w.touch(given - dt.timedelta(seconds=before))
        w.start()
        assert not w.marker().present
    w.touch(given + dt.timedelta(milliseconds=1))
    w.start()
    assert w.marker().code == "KILL"


def test_edge_a_start_with_no_yes_on_file_knows_no_kill_since_it(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.touch()
    w.later(60)
    w.start()
    assert marker.known(w.data).granted_at is None and not w.marker().present


def test_edge_a_kill_already_in_the_marker_is_not_a_new_stop_at_every_start(tmp_path: Path) -> None:
    w = _yes_read(tmp_path)
    w.later(5)
    w.touch()
    w.later(1)
    w.chain.step(None)
    at = w.marker().ts
    assert at is not None
    w.later(600)
    w.start()
    assert w.marker().ts == at
    (w.data / marker.FILE).unlink()  # by hand, with the old yes: the api refuses that night too
    w.start()
    assert w.marker().ts == w.t


def test_edge_a_kill_while_the_service_was_down_refuses_the_nights_arming(tmp_path: Path) -> None:
    w = _yes_read(tmp_path)
    w.touch()
    w.start()
    w.later(5)
    raw, rec = w.record()
    assert "AUTO_SUSPENDED" in w.judge(raw, rec)
