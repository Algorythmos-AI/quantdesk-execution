"""The end-of-day judgement of a clean automatic night (`auto_arm/clean.py`). Each clause has one durable source,
and a source that cannot be read gives "not clean":

    flat               the job's own read of the broker's positions
    reconcile clean    the job's own result
    stop before exit   the day's journal rows: a `protected` row before the first exit or flatten `sent`, per trade
    no disarm          the day's journal rows (control `disarm`)
    no kill, no stop   the suspended marker (a kill is not a journal row; every stop writes the marker)
    no lost page       this service's own page files (`own_pages_lost`): none known lost; "not known" is not clean
"""

from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json, client_order_id, intent_id

from quantdesk_execution.auto_arm import clean, first_night, marker, night
from quantdesk_execution.risk.latches import durable_write
from quantdesk_execution.types import AssetClass, Position

DAY = dt.date(2026, 12, 1)
T = dt.datetime(2026, 12, 1, 10, 5, tzinfo=ET)
TID = intent_id("gap_hunter", DAY, canonical_json({"n": 1}))
TID2 = intent_id("options_clone", DAY, canonical_json({"n": 2}))


def row(event: str, tid: str = TID, kind: str | None = "entry", at: dt.datetime = T, **over: Any) -> dict[str, Any]:
    cid = client_order_id(tid, kind, 0) if kind else None
    doc = {"schema": "quantdesk/order_event@1", "event": event, "intent_id": tid, "engine": tid.split("-")[1],
           "client_order_id": cid, "qty_filled": None, "ts": at.astimezone(dt.UTC).isoformat()}  # fmt: skip
    return {**doc, **over}


def disarm(at: dt.datetime = T, code: str = "LATCH") -> dict[str, Any]:
    return {"schema": "quantdesk/control@1", "type": "disarm", "reason_code": code, "ts": at.isoformat()}


def arm(at: dt.datetime = T, actor: str = "auto.standing") -> dict[str, Any]:
    """The journal's row of an accepted arming: the record as it was served."""
    return {"schema": "quantdesk/control@1", "type": "arm", "actor": actor, "issued_at": at.isoformat()}


def under_the_automatic(records: Any) -> Any:
    return None if records is None else [arm(), *records]


def a_trade(tid: str = TID, at: dt.datetime = T) -> list[dict[str, Any]]:
    """Entry sent and filled, the stop seen resting, then the exit sent and filled."""
    s = dt.timedelta(seconds=1)
    return [
        row("sent", tid, "entry", at),
        row("fill", tid, "entry", at + s, qty_filled=1),
        row("protected", tid, "protect", at + 2 * s),
        row("sent", tid, "exit", at + 600 * s),
        row("fill", tid, "exit", at + 601 * s, qty_filled=1),
    ]


TAKEN = night.Night(night.ENDED, DAY.isoformat(), T.isoformat(), "ab" * 32, True, seen_out=True)


def judge(**over: Any) -> clean.Verdict:
    kw: dict[str, Any] = {
        "positions": [], "reconcile_ok": True, "journal_ok": True, "records": a_trade(),
        "suspended": False, "lost_page": False, "issued_at": T.isoformat(), "seen_out": True,
        "owner_disarmed": False,
    }  # fmt: skip
    kw.update(over)
    return clean.judge(DAY, **{**kw, "records": under_the_automatic(kw["records"])})


def pos(qty: int) -> Position:
    return Position("SPY261201C00600000", qty, qty, Decimal("1.00"), AssetClass.OPTION)


# ---- the verdict -----------------------------------------------------------------------------------------------------
def test_clean_a_night_with_everything_in_order_is_clean_and_traded() -> None:
    v = judge()
    assert v.clean and v.traded and v.reasons == ()


def test_clean_a_night_with_no_trade_is_clean_and_not_traded() -> None:
    v = judge(records=[])
    assert v.clean and not v.traded


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"positions": [pos(1)]}, "NOT_FLAT"),
        ({"positions": [pos(-1)]}, "NOT_FLAT"),
        ({"positions": None}, "POSITIONS_UNREADABLE"),
        ({"reconcile_ok": False}, "RECONCILE_NOT_CLEAN"),
        ({"reconcile_ok": None}, "RECONCILE_NOT_CLEAN"),
        ({"journal_ok": False}, "JOURNAL_UNREADABLE"),
        ({"records": None}, "JOURNAL_UNREADABLE"),
        ({"records": [*a_trade(), disarm()]}, "DISARMED"),
        ({"suspended": True}, "SUSPENDED"),
        ({"lost_page": True}, "PAGE_LOST"),
        ({"lost_page": None}, "PAGE_LOSS_NOT_KNOWN"),
    ],
)
def test_clean_each_clause_alone_makes_the_night_not_clean(over: dict[str, Any], reason: str) -> None:
    v = judge(**over)
    assert not v.clean and reason in v.reasons


def test_clean_a_flat_position_row_is_flat() -> None:
    assert judge(positions=[pos(0)]).clean


def test_clean_only_exactly_true_or_false_is_an_answer() -> None:
    assert not judge(reconcile_ok=1).clean and not judge(lost_page=0).clean and not judge(suspended=0).clean


def test_clean_every_failed_clause_is_named() -> None:
    v = judge(positions=None, reconcile_ok=False, suspended=True, lost_page=None)
    assert set(v.reasons) == {"POSITIONS_UNREADABLE", "RECONCILE_NOT_CLEAN", "SUSPENDED", "PAGE_LOSS_NOT_KNOWN"}


# ---- a stop was resting before any exit ------------------------------------------------------------------------------
def test_clean_an_exit_sent_with_no_stop_seen_before_it_is_not_clean() -> None:
    rows = [r for r in a_trade() if r["event"] != "protected"]
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=rows).reasons


def test_clean_a_stop_seen_only_after_the_exit_was_sent_is_not_clean() -> None:
    rows = a_trade()
    rows.append(rows.pop(2))  # the `protected` row now comes after the exit's rows in the journal
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=rows).reasons


def test_clean_a_stop_row_whose_time_is_after_the_exits_send_is_not_clean() -> None:
    rows = a_trade()
    rows[2] = row("protected", TID, "protect", T + dt.timedelta(hours=2))  # earlier in the file, later on the clock
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=rows).reasons


def test_clean_a_flatten_is_an_exit_too() -> None:
    rows = [row("sent"), row("fill", qty_filled=1), row("sent", TID, "flatten", T + dt.timedelta(minutes=5))]
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=rows).reasons


def test_clean_every_trade_is_judged_not_only_the_first() -> None:
    second = [r for r in a_trade(TID2, T + dt.timedelta(hours=1)) if r["event"] != "protected"]
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=[*a_trade(), *second]).reasons
    assert judge(records=[*a_trade(), *a_trade(TID2, T + dt.timedelta(hours=1))]).clean


def test_clean_one_trades_stop_does_not_cover_another_trades_exit() -> None:
    other = [r for r in a_trade(TID2) if r["event"] != "protected"]
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=[row("protected", TID, "protect", T), *other]).reasons


def test_clean_a_stop_rested_again_before_the_exit_counts() -> None:
    rows = a_trade()
    rows[2] = row("rerested", TID, "protect", T + dt.timedelta(seconds=2))
    assert judge(records=rows).clean


def test_clean_a_stop_row_without_a_client_order_id_is_still_the_trades_stop() -> None:
    """A stop the broker made as the entry's child carries the broker's own order id, not ours."""
    rows = a_trade()
    rows[2] = row("protected", TID, None, T + dt.timedelta(seconds=2))
    assert judge(records=rows).clean


def test_clean_an_exit_today_of_a_trade_opened_another_day_needs_its_stop_too() -> None:
    old = intent_id("gap_hunter", DAY - dt.timedelta(days=1), canonical_json({"n": 9}))
    assert "STOP_NOT_BEFORE_EXIT" in judge(records=[row("sent", old, "exit", T)]).reasons
    before = row("protected", old, "protect", T - dt.timedelta(days=1))
    assert judge(records=[before, row("sent", old, "exit", T)]).clean


def test_clean_an_exit_sent_another_day_is_not_todays_business() -> None:
    old = intent_id("gap_hunter", DAY - dt.timedelta(days=1), canonical_json({"n": 9}))
    assert judge(records=[row("sent", old, "exit", T - dt.timedelta(days=1))]).clean


@pytest.mark.parametrize(
    "bad",
    [
        {"ts": "nonsense"},
        {"ts": None},
        {"ts": "2026-12-01T10:05:00"},
        {"intent_id": None},
        {"client_order_id": "not-ours"},
        {"event": None},
    ],
)
def test_clean_an_order_row_that_cannot_be_read_is_not_clean(bad: dict[str, Any]) -> None:
    rows = a_trade()
    rows[3] = {**rows[3], **bad}
    v = judge(records=rows)
    assert not v.clean and "JOURNAL_UNREADABLE" in v.reasons


def test_clean_a_record_that_is_not_an_object_is_not_clean() -> None:
    assert "JOURNAL_UNREADABLE" in judge(records=[*a_trade(), "x"]).reasons


# ---- a trade ---------------------------------------------------------------------------------------------------------
def test_clean_a_trade_is_an_engines_entry_that_filled_today() -> None:
    assert not judge(records=[row("sent")]).traded  # sent, never filled
    assert not judge(records=[row("sent"), row("rejected")]).traded
    assert judge(records=[row("sent"), row("partial_fill", qty_filled=1), row("protected", kind="protect")]).traded
    assert not judge(records=[row("fill", qty_filled=0)]).traded
    yesterday = intent_id("gap_hunter", DAY - dt.timedelta(days=1), canonical_json({"n": 9}))
    assert not judge(records=[row("fill", yesterday, "entry", T - dt.timedelta(days=1), qty_filled=1)]).traded
    own = intent_id("execution", DAY, canonical_json({"n": 3}))
    assert not judge(records=[row("fill", own, "protect", qty_filled=1)]).traded  # the gateway's own delivery trade


# ---- no disarm -------------------------------------------------------------------------------------------------------
def test_clean_a_disarm_of_another_day_is_not_todays() -> None:
    assert judge(records=[disarm(T - dt.timedelta(days=1)), *a_trade()]).clean


def test_clean_a_disarm_row_whose_time_cannot_be_read_counts() -> None:
    assert "DISARMED" in judge(records=[{**disarm(), "ts": "?"}]).reasons


def test_clean_a_disarm_late_in_the_new_york_day_is_todays() -> None:
    late = dt.datetime(2026, 12, 2, 2, 30, tzinfo=dt.UTC)  # 21:30 New York on 1 December
    assert "DISARMED" in judge(records=[disarm(late)]).reasons


# ---- "no lost page": what the order service itself can see ------------------------------------------------------
def ledger(data: Path, *lines: dict[str, Any]) -> None:
    (data / "pages.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))


def page(event: str = "page", at: dt.datetime = T) -> dict[str, Any]:
    return {"ts": at.isoformat(), "proc": "serve", "event": event, "code": "X", "priority": 5, "outcome": "queued"}


def test_clean_own_pages_none_lost(tmp_path: Path) -> None:
    assert clean.own_pages_lost(tmp_path, DAY) is False  # no page at all
    ledger(tmp_path, page(), page("resolve"), page("lost", T - dt.timedelta(days=1)))
    assert clean.own_pages_lost(tmp_path, DAY) is False


def test_clean_own_pages_a_lost_line_of_today(tmp_path: Path) -> None:
    ledger(tmp_path, page(), page("lost"))
    assert clean.own_pages_lost(tmp_path, DAY) is True


def test_clean_own_pages_the_held_loss_file(tmp_path: Path) -> None:
    (tmp_path / "page-lost.json").write_text(json.dumps({"code": "PAGE_LOST", "ny_date": "2026-12-01"}))
    assert clean.own_pages_lost(tmp_path, DAY) is True
    (tmp_path / "page-lost.json").write_text(json.dumps({"code": "PAGE_LOST", "ny_date": "2026-11-30"}))
    assert clean.own_pages_lost(tmp_path, DAY) is False


@pytest.mark.parametrize("root", ["alerts", "alerts-jobs"])
def test_clean_own_pages_a_priority_five_page_still_spooled(tmp_path: Path, root: str) -> None:
    d = tmp_path / root / "spool" / ".p5"
    d.mkdir(parents=True)
    (d / "abc.json").write_text(json.dumps({"raised": T.timestamp(), "owner": "serve"}))
    assert clean.own_pages_lost(tmp_path, DAY) is True
    (d / "abc.json").write_text(json.dumps({"raised": (T - dt.timedelta(days=1)).timestamp()}))
    assert clean.own_pages_lost(tmp_path, DAY) is False  # another day's page says nothing about this one


@pytest.mark.parametrize("text", ["{}", "{", "[]", '{"raised": "x"}', '{"raised": true}', '{"raised": NaN}',
                                  '{"raised": 1e300}', '{"raised": -Infinity}'])  # fmt: skip
def test_clean_own_pages_a_spooled_page_with_no_readable_time_is_not_known(tmp_path: Path, text: str) -> None:
    d = tmp_path / "alerts" / "spool" / ".p5"
    d.mkdir(parents=True)
    (d / "abc.json").write_text(text)
    assert clean.own_pages_lost(tmp_path, DAY) is None


OLD = T - dt.timedelta(days=1)


@pytest.mark.parametrize(
    ("lines", "want"),
    [
        (["{torn", page(at=OLD), page()], False),  # written before a line of an earlier day: not tonight's
        ([page(at=OLD), "{torn", page()], None),
        (["{torn"], None),
        ([page(at=OLD), "", page(at=OLD), page()], False),
        ([{"ts": OLD.isoformat()}, page()], False),  # dated an earlier day: whatever it is, it is not tonight's
        (["{torn", page("lost", OLD)], False),
        (["{torn", page(at=OLD), page("lost")], True),
        (["{torn", page(at=OLD), "\x00\x00"], None),
        (["{torn", {**page(), "ts": "?"}, page()], None),
    ],
)
def test_clean_own_pages_a_torn_line_of_an_earlier_day_says_nothing_about_tonight(
    tmp_path: Path, lines: list[Any], want: bool | None
) -> None:
    (tmp_path / "pages.jsonl").write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
    assert clean.own_pages_lost(tmp_path, DAY) is want


def test_clean_own_pages_a_torn_line_that_is_not_text_is_dated_the_same_way(tmp_path: Path) -> None:
    ok = json.dumps(page(at=OLD)).encode()
    (tmp_path / "pages.jsonl").write_bytes(b"\xff\xfe{\n" + ok + b"\n")
    assert clean.own_pages_lost(tmp_path, DAY) is False


@pytest.mark.parametrize(
    "how",
    ["ledger_line", "ledger_folder", "loss_file", "ts", "loss_date", "loss_not_object", "row_not_object", "deep",
     "not_text", "no_event"],
)  # fmt: skip
def test_clean_own_pages_that_cannot_be_read_are_not_known(tmp_path: Path, how: str) -> None:
    if how == "loss_date":
        (tmp_path / "page-lost.json").write_text(json.dumps({"code": "PAGE_LOST", "ny_date": 20261201}))
    elif how == "loss_not_object":
        (tmp_path / "page-lost.json").write_text("[]")
    elif how == "row_not_object":
        (tmp_path / "pages.jsonl").write_text(json.dumps(page()) + "\n[]\n")
    elif how == "deep":
        (tmp_path / "pages.jsonl").write_text("[" * 100_000 + "]" * 100_000 + "\n")
    elif how == "not_text":
        (tmp_path / "pages.jsonl").write_bytes(b"\xff\xfe\x00\n")
    elif how == "no_event":
        (tmp_path / "pages.jsonl").write_text(json.dumps({"ts": T.isoformat()}) + "\n")
    elif how == "ledger_line":
        (tmp_path / "pages.jsonl").write_text(json.dumps(page()) + "\n{torn")
    elif how == "ledger_folder":
        (tmp_path / "pages.jsonl").mkdir()
    elif how == "loss_file":
        (tmp_path / "page-lost.json").write_text("{")
    else:
        ledger(tmp_path, {**page("lost"), "ts": "?"})
    assert clean.own_pages_lost(tmp_path, DAY) is None


# ---- what the job does with the verdict ------------------------------------------------------------------------------
def settle(tmp_path: Path, n: night.Night | None = TAKEN, **over: Any) -> clean.Outcome:
    if n is not None:
        night.write(tmp_path, n, T)
    kw: dict[str, Any] = {
        "positions": [],
        "reconcile_ok": True,
        "journal_ok": True,
        "records": a_trade(),
        "lost_page": False,
        "close": T.replace(hour=16, minute=0),
    }
    kw.update(over)
    at = kw.pop("at", T.replace(hour=16, minute=45))
    kw["records"] = under_the_automatic(kw["records"])
    return clean.settle_night(tmp_path, DAY, at, **kw)


def test_clean_settle_a_clean_night_with_a_trade_passes_the_first_night(tmp_path: Path) -> None:
    out = settle(tmp_path)
    assert out.judged and out.verdict is not None and out.verdict.clean and out.written
    assert first_night.state(tmp_path) == "passed" and not marker.read(tmp_path).present


def test_clean_settle_a_clean_night_with_no_trade_stays_pending(tmp_path: Path) -> None:
    out = settle(tmp_path, records=[])
    assert out.judged and out.written and first_night.pending(tmp_path) and not marker.read(tmp_path).present
    assert not (tmp_path / first_night.FILE).exists()


def test_clean_settle_a_night_that_is_not_clean_writes_the_marker_and_stays_pending(tmp_path: Path) -> None:
    out = settle(tmp_path, positions=[pos(1)])
    m = marker.read(tmp_path)
    assert out.judged and out.written and m.present and m.code == "AUTO_NIGHT_NOT_CLEAN"
    assert first_night.pending(tmp_path)


def test_clean_settle_a_lost_page_answer_that_is_not_known_is_not_clean(tmp_path: Path) -> None:
    out = settle(tmp_path, lost_page=None)
    assert out.verdict is not None and out.verdict.reasons == ("PAGE_LOSS_NOT_KNOWN",)
    assert marker.read(tmp_path).present and first_night.pending(tmp_path)


def test_clean_settle_a_marker_already_there_is_not_clean_and_keeps_its_first_code(tmp_path: Path) -> None:
    marker.write(tmp_path, "KILL", T)
    out = settle(tmp_path)
    assert out.verdict is not None and "SUSPENDED" in out.verdict.reasons
    assert marker.read(tmp_path).code == "KILL" and first_night.pending(tmp_path)


@pytest.mark.parametrize(
    "n",
    [None, TAKEN.to(night.REFUSED), TAKEN.to(night.DROPPED), TAKEN.to(night.ENDED, ny_date="2026-11-30")],
)
def test_clean_settle_judges_nothing_when_no_automatic_arming_was_in_force_today(
    tmp_path: Path, n: night.Night | None
) -> None:
    out = settle(tmp_path, n, positions=[pos(1)])
    assert not out.judged and out.verdict is None and out.written
    assert not marker.read(tmp_path).present and not (tmp_path / first_night.FILE).exists()


@pytest.mark.parametrize("status", [night.TAKEN, night.JUDGING, night.ENDED])
def test_clean_settle_judges_a_night_that_was_in_force(tmp_path: Path, status: str) -> None:
    assert settle(tmp_path, TAKEN.to(status)).judged


def test_clean_settle_a_night_record_that_cannot_be_read_is_not_clean(tmp_path: Path) -> None:
    (tmp_path / night.FILE).write_text("{")
    out = settle(tmp_path, None)
    assert out.judged and out.verdict is not None and "NIGHT_UNREADABLE" in out.verdict.reasons
    assert marker.read(tmp_path).present


def test_clean_settle_judges_nothing_once_the_first_night_has_passed(tmp_path: Path) -> None:
    first_night.write(tmp_path, "passed", T)
    out = settle(tmp_path, positions=[pos(1)])
    assert not out.judged and not marker.read(tmp_path).present


def test_clean_settle_a_marker_that_cannot_be_written_is_told_to_the_caller(tmp_path: Path) -> None:
    night.write(tmp_path, TAKEN, T)
    tmp_path.chmod(0o555)
    try:
        out = settle(tmp_path, None, positions=[pos(1)])
    finally:
        tmp_path.chmod(0o755)
    assert out.judged and not out.written and not marker.read(tmp_path).present


def test_clean_settle_a_passed_state_that_cannot_be_written_is_told_and_stays_pending(tmp_path: Path) -> None:
    night.write(tmp_path, TAKEN, T)
    tmp_path.chmod(0o555)
    try:
        out = settle(tmp_path, None)
    finally:
        tmp_path.chmod(0o755)
    assert out.judged and not out.written and first_night.pending(tmp_path)


@pytest.mark.parametrize("what", ["data", "alerts/spool/.p5", "alerts-jobs/spool/.p5", "alerts", "alerts-jobs/spool"])
def test_clean_own_pages_a_folder_that_cannot_be_searched_is_not_known(tmp_path: Path, what: str) -> None:
    """No file found in a folder that cannot be looked into proves nothing."""
    assert os.geteuid() != 0  # a folder with no permissions stops nobody who is root
    data = tmp_path / "data"
    target = data if what == "data" else data / what
    target.mkdir(parents=True)
    target.chmod(0o000)
    try:
        assert clean.own_pages_lost(data, DAY) is None
    finally:
        target.chmod(0o755)


def test_clean_own_pages_no_data_folder_at_all_is_not_known(tmp_path: Path) -> None:
    assert clean.own_pages_lost(tmp_path / "gone", DAY) is None


def test_clean_own_pages_an_empty_ledger_line_is_not_a_page(tmp_path: Path) -> None:
    (tmp_path / "pages.jsonl").write_text(json.dumps(page()) + "\n\n" + json.dumps(page()) + "\n")
    assert clean.own_pages_lost(tmp_path, DAY) is None  # a blank line is not one the writer makes: not read around


# ---- the first night is passed by the automatic arming's own trade ---------------------------------------------------
def _verdict(records: list[Any], issued_at: object = T.isoformat()) -> clean.Verdict:
    return clean.judge(
        DAY, positions=[], reconcile_ok=True, journal_ok=True, records=records, suspended=False, lost_page=False,
        issued_at=issued_at, seen_out=True, owner_disarmed=False,
    )  # fmt: skip


HOUR = dt.timedelta(hours=1)


@pytest.mark.parametrize(
    ("records", "traded"),
    [
        ([arm(), *a_trade()], True),
        ([arm(), arm(T + HOUR, "owner"), *a_trade(at=T + 2 * HOUR)], False),  # withdrawn, then the owner's by hand
        ([arm(), *a_trade(), arm(T + HOUR, "owner")], True),  # the owner's came after it
        ([arm(), a_trade()[0], arm(T + HOUR, "owner"), *a_trade()[1:]], True),  # sent under it, filled later
        ([arm(), arm(T + HOUR, "owner"), a_trade()[0], arm(), *a_trade()[1:]], False),
        ([arm(T, "owner"), *a_trade()], False),
        ([arm(T, "auto.other"), *a_trade()], False),
        ([arm(T - 24 * HOUR), *a_trade()], False),  # another arming than the one this night's record names
        (a_trade(), False),  # no arming in the journal at all
    ],
)
def test_clean_only_a_trade_sent_under_the_nights_own_automatic_arming_counts(records: list[Any], traded: bool) -> None:
    v = _verdict(records)
    assert v.clean and v.traded is traded


@pytest.mark.parametrize("issued_at", [None, "", 5])
def test_clean_a_night_whose_arming_is_not_named_counts_no_trade(issued_at: object) -> None:
    assert not _verdict([arm(), *a_trade()], issued_at).traded


def test_clean_settle_a_night_the_chain_never_took_does_not_pass_the_first_night(tmp_path: Path) -> None:
    out = settle(tmp_path, TAKEN.to(night.JUDGING))
    assert out.judged and out.verdict is not None and not out.verdict.traded and first_night.pending(tmp_path)


# ---- a night is judged when it is over -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("close", "at", "judged"),
    [
        ((16, 0), (10, 30), False),
        ((16, 0), (15, 59), False),
        ((16, 0), (16, 0), True),
        ((13, 0), (12, 59), False),  # a half day
        ((13, 0), (13, 0), True),
        (None, (13, 30), False),  # no calendar: a full day's close
        (None, (15, 59), False),
        (None, (16, 0), True),
    ],
)
@pytest.mark.parametrize("over", [{}, {"positions": [pos(1)]}])
def test_clean_settle_judges_and_writes_nothing_before_the_days_close(
    tmp_path: Path, close: tuple[int, int] | None, at: tuple[int, int], judged: bool, over: dict[str, Any]
) -> None:
    def t(hm: tuple[int, int]) -> dt.datetime:
        return T.replace(hour=hm[0], minute=hm[1])

    out = settle(tmp_path, close=None if close is None else t(close), at=t(at), **over)
    assert out.judged is judged
    if not judged:
        assert out.verdict is None and out.written
        assert not marker.read(tmp_path).present and not (tmp_path / first_night.FILE).exists()


@pytest.mark.parametrize("status", [night.TAKEN, night.JUDGING])
def test_clean_settle_a_night_nobody_saw_end_is_not_clean(tmp_path: Path, status: str) -> None:
    out = settle(tmp_path, TAKEN.to(status))
    assert out.verdict is not None and "NIGHT_NOT_ENDED" in out.verdict.reasons
    assert marker.read(tmp_path).code == clean.NOT_CLEAN and first_night.pending(tmp_path)


# ---- a suspension of the night, whatever ended it later -----------------------------------------------------------
STOPS = ["AUTO_RESTART", "KILL", "LATCH_DAY", "OWNER", "CLOCK_SKEW", "RECONCILE_MISMATCH"]


@pytest.mark.parametrize("ended_by", ["a_new_yes", "the_owners_rm"])
@pytest.mark.parametrize("code", STOPS)
def test_clean_settle_a_suspension_of_the_night_stays_whatever_ends_it(
    tmp_path: Path, code: str, ended_by: str
) -> None:
    night.write(tmp_path, TAKEN.to(night.TAKEN), T)
    marker.write(tmp_path, code, T + dt.timedelta(hours=2))
    if ended_by == "a_new_yes":
        marker.note(tmp_path, {"granted": False, "granted_at": None}, after=True)
        yes = {"granted": True, "granted_at": (T + dt.timedelta(hours=4)).isoformat()}
        assert marker.clear_if_granted(tmp_path, yes)
    else:
        (tmp_path / marker.FILE).unlink()
    night.write(tmp_path, TAKEN, T + dt.timedelta(hours=6))  # the serving process ends it from its own memory
    assert night.read(tmp_path).status == night.ENDED and not marker.read(tmp_path).present
    out = settle(tmp_path)
    assert out.verdict is not None and out.verdict.reasons == ("SUSPENDED",)
    assert first_night.pending(tmp_path) and marker.read(tmp_path).code == clean.NOT_CLEAN


def test_clean_settle_a_night_judged_not_clean_stays_so_after_a_new_yes(tmp_path: Path) -> None:
    night.write(tmp_path, TAKEN, T)
    assert settle(tmp_path, reconcile_ok=False).verdict is not None
    (tmp_path / marker.FILE).unlink()
    out = settle(tmp_path)
    assert out.verdict is not None and not out.verdict.clean and first_night.pending(tmp_path)


def test_clean_settle_a_suspension_ended_before_the_take_is_not_the_nights(tmp_path: Path) -> None:
    night.write(tmp_path, night.Night(night.ENDED, "2026-11-30", "2026-11-30T09:48:00-05:00"), T)
    marker.write(tmp_path, "KILL", T - dt.timedelta(hours=12))
    (tmp_path / marker.FILE).unlink()
    night.write(tmp_path, night.Night(night.JUDGING, DAY.isoformat(), T.isoformat()), T)
    night.write(tmp_path, TAKEN, T)
    out = settle(tmp_path)
    assert out.verdict is not None and out.verdict.clean and not first_night.pending(tmp_path)


def test_clean_a_suspension_that_cannot_be_kept_with_the_night_is_a_marker_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller holds the stop as owed, and the night stays in force on the disk: not clean either way."""
    night.write(tmp_path, TAKEN.to(night.TAKEN), T)
    real = durable_write

    def full(p: Path, text: str) -> None:
        if p.name == night.FILE:
            raise OSError(28, "full")
        real(p, text)

    monkeypatch.setattr("quantdesk_execution.auto_arm.night.durable_write", full)
    with pytest.raises(OSError):
        marker.write(tmp_path, "KILL", T + dt.timedelta(hours=1))
    monkeypatch.setattr("quantdesk_execution.auto_arm.night.durable_write", real)
    marker.write(tmp_path, "KILL", T + dt.timedelta(hours=1))
    assert night.read(tmp_path).suspended


def test_clean_a_night_record_that_was_unreadable_when_it_was_written_over_counts_as_suspended(tmp_path: Path) -> None:
    night.write(tmp_path, TAKEN.to(night.TAKEN), T)
    (tmp_path / night.FILE).write_text("{")
    night.write(tmp_path, TAKEN, T)
    out = settle(tmp_path)
    assert out.verdict is not None and out.verdict.reasons == ("SUSPENDED",)


# ---- a stop that was missing -----------------------------------------------------------------------------------------
def test_clean_a_stop_missing_at_the_broker_that_day_is_not_clean() -> None:
    rows = a_trade()
    rows.insert(3, row("protect_missing", TID, "protect", T + dt.timedelta(seconds=60)))
    v = judge(records=rows)
    assert not v.clean and v.reasons == ("PROTECT_MISSING",)


def test_clean_a_stop_missing_on_another_day_says_nothing_about_tonight() -> None:
    old = row("protect_missing", TID, "protect", T - dt.timedelta(days=1))
    assert judge(records=[old, *a_trade()]).clean


# ---- the owner's own disarm, and an end nobody saw -------------------------------------------------------------------
def test_clean_his_disarm_holds_the_night_and_is_no_fault() -> None:
    v = judge(owner_disarmed=True)
    assert v.clean and v.traded and v.held == ("OWNER_DISARMED",) and v.reasons == ()


@pytest.mark.parametrize("value", [None, 0, 1, "no"])
def test_clean_only_exactly_false_says_that_he_did_not_disarm(value: object) -> None:
    assert judge(owner_disarmed=value).held == ("OWNER_DISARMED",)


@pytest.mark.parametrize("over", [{"actor": "api"}, {"actor": "owner"}, {"actor": None}, {}])
def test_clean_every_disarm_row_of_the_day_is_a_fault(over: dict[str, Any]) -> None:
    """The journal's `disarm` rows are this service's own disarms, whoever a row names."""
    v = judge(records=[*a_trade(), {**disarm(T, "OWNER"), **over}])
    assert not v.clean and v.reasons == ("DISARMED",) and v.held == ()


@pytest.mark.parametrize("seen_out", [False, None, 1])
def test_clean_an_end_that_was_not_seen_holds_the_night_and_is_no_fault(seen_out: object) -> None:
    v = judge(seen_out=seen_out)
    assert v.clean and v.held == ("NOT_SEEN_TO_ITS_END",)


def test_clean_settle_a_held_night_changes_nothing(tmp_path: Path) -> None:
    out = settle(tmp_path, TAKEN.to(night.ENDED, owner_disarmed=True))
    assert out.judged and out.written and out.verdict is not None and out.verdict.held
    assert not marker.read(tmp_path).present and not (tmp_path / first_night.FILE).exists()


def test_clean_settle_a_night_record_that_does_not_say_it_was_seen_out_does_not_pass(tmp_path: Path) -> None:
    out = settle(tmp_path, TAKEN.to(night.ENDED, seen_out=False))
    assert out.verdict is not None and out.verdict.held == ("NOT_SEEN_TO_ITS_END",)
    assert not marker.read(tmp_path).present and first_night.pending(tmp_path)
    p = tmp_path / night.FILE
    doc = json.loads(p.read_text())
    for value in (1, "true", None):
        p.write_text(json.dumps({**doc, "seen_out": value}))
        assert not night.read(tmp_path).seen_out
    p.write_text(json.dumps({k: v for k, v in doc.items() if k != "seen_out"}))
    assert night.read(tmp_path).status == night.ENDED and not night.read(tmp_path).seen_out


def test_clean_a_night_record_never_takes_his_disarm_back(tmp_path: Path) -> None:
    night.write(tmp_path, TAKEN.to(night.TAKEN, owner_disarmed=True), T)
    night.write(tmp_path, TAKEN, T)
    assert night.read(tmp_path).owner_disarmed and night.read(tmp_path).status == night.ENDED
    marker.write(tmp_path, "KILL", T)
    n = night.read(tmp_path)
    assert n.owner_disarmed and n.suspended
    tomorrow = (T + dt.timedelta(days=1)).isoformat()
    night.write(tmp_path, night.Night(night.JUDGING, tomorrow[:10], tomorrow), T)
    assert not night.read(tmp_path).owner_disarmed


def test_clean_a_damaged_word_on_his_disarm_counts_as_one(tmp_path: Path) -> None:
    night.write(tmp_path, TAKEN, T)
    p = tmp_path / night.FILE
    doc = json.loads(p.read_text())
    for value in (None, 0, "no", True):
        p.write_text(json.dumps({**doc, "owner_disarmed": value}))
        assert night.read(tmp_path).owner_disarmed
    p.write_text(json.dumps({k: v for k, v in doc.items() if k != "owner_disarmed"}))  # written before there was one
    assert not night.read(tmp_path).owner_disarmed
