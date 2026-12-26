"""The end-of-day reconcile job and automatic arming (`jobs.eod_reconcile`): a mismatch at 16:45 writes the
suspended marker, with or without an arming; and the job judges the first automatic night from its own broker read,
its own result and the journal. "No lost page" is read from this service's own files (`clean.own_pages_lost`): none
known lost is clean, one lost today is not, and files that cannot be read are not either."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json, client_order_id, intent_id

from doubles.rig import Rig
from quantdesk_execution import jobs, runtime
from quantdesk_execution.auto_arm import clean, first_night, marker, night
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.outbox.journal import order_event
from quantdesk_execution.reconcile import eod
from quantdesk_execution.types import AssetClass, Fill

DAY = dt.date(2026, 12, 1)
EOD_AT = dt.datetime(2026, 12, 1, 16, 45, tzinfo=ET)
TID = intent_id("gap_hunter", DAY, canonical_json({"n": 1}))


def rig(tmp_path: Path, at: dt.datetime = EOD_AT) -> Rig:
    """A gateway whose journal was started the day before (a journal starts with a disarm row of its own day)."""
    r = Rig(tmp_path, now=EOD_AT - dt.timedelta(days=1))
    r.clock.t = at
    return r


def automatic_night(r: Rig, status: str = night.ENDED) -> None:
    """Tonight's record, as the serving process leaves it when the automatic arming's window has ended."""
    issued = "2026-12-01T09:48:00-05:00"
    night.write(r.data, night.Night(status, DAY.isoformat(), issued, "ab" * 32, True, seen_out=True), r.clock())


def journal_a_trade(r: Rig, *, stop: bool = True, armed_by: str | None = "auto.standing") -> None:
    def put(event: str, leg: str, at: dt.datetime, qty: int | None = None) -> None:
        cid = client_order_id(TID, leg, 0)
        r.journal.append(
            order_event(event, seq=r.journal.seq, intent_id=TID, engine="gap_hunter", account_ref="live-main",
                        client_order_id=cid, now=at, qty_filled=qty, avg_price=1.5 if qty else None)
        )  # fmt: skip

    t = EOD_AT.replace(hour=10, minute=5)
    if armed_by is not None:
        r.journal.append(r.arm_doc(env="paper", actor=armed_by, issued_at="2026-12-01T09:48:00-05:00"))
    put("sent", "entry", t)
    put("fill", "entry", t + dt.timedelta(seconds=1), 1)
    if stop:
        put("protected", "protect", t + dt.timedelta(seconds=2))
    put("sent", "exit", t + dt.timedelta(minutes=30))
    put("fill", "exit", t + dt.timedelta(minutes=30, seconds=1), 1)


def a_mismatch(r: Rig) -> None:
    r.b.fill_log.append(Fill("b-99999", "ABC", "buy", 1, Decimal(20), r.clock(), "x"))


# ---- a reconcile mismatch at 16:45 ---------------------------------------------------------------------------------
def test_eod_a_mismatch_writes_the_suspended_marker_with_no_arming_at_all(tmp_path: Path) -> None:
    r = rig(tmp_path)
    a_mismatch(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    m = marker.read(r.data)
    assert m.present and m.code == "RECONCILE_MISMATCH" and m.ts == EOD_AT
    assert (r.data / eod.BLOCK_FILE).exists()


def test_eod_a_clean_reconcile_writes_no_marker(tmp_path: Path) -> None:
    r = rig(tmp_path)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert not marker.read(r.data).present and not (r.data / night.FILE).exists()


def test_eod_a_marker_that_cannot_be_written_on_a_mismatch_is_paged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig(tmp_path)
    a_mismatch(r)

    def full(*_a: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(marker, "write", full)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert "AUTO_SUSPEND_UNWRITTEN" in r.pages and "RECONCILE_MISMATCH" in r.pages


# ---- the first automatic night -------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("day", "hm", "calendar", "judged"),
    [
        (DAY, (10, 30), True, False),
        (DAY, (15, 59), True, False),
        (DAY, (16, 0), True, True),
        (dt.date(2026, 11, 27), (12, 59), True, False),  # the day after Thanksgiving: 13:00
        (dt.date(2026, 11, 27), (13, 0), True, True),
        (dt.date(2026, 11, 27), (13, 30), False, False),  # no calendar: a full day's close
        (DAY, (15, 59), False, False),
        (DAY, (16, 0), False, True),
    ],
)
def test_eod_the_job_run_by_hand_judges_no_night_before_that_days_close(
    tmp_path: Path, day: dt.date, hm: tuple[int, int], calendar: bool, judged: bool
) -> None:
    at = dt.datetime(day.year, day.month, day.day, *hm, tzinfo=ET)
    r = Rig(tmp_path, now=at - dt.timedelta(days=1))
    r.clock.t = at
    r.gw._page_lost()  # not a clean night: before the close that writes no marker either
    if not calendar:
        r.market.cal = None
    r.build(job=True)
    night.write(r.data, night.Night(night.ENDED, day.isoformat(), "2026-12-01T09:48:00-05:00", "ab" * 32, True), at)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).present is judged and not (r.data / first_night.FILE).exists()
    assert next(x for x in r.logs if x[0] == "auto_night")[1]["judged"] is judged


def test_eod_a_trade_under_the_owners_own_arming_does_not_pass_the_first_night(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r, armed_by="owner")
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert first_night.pending(r.data) and not marker.read(r.data).present


def test_eod_a_clean_first_night_with_no_page_known_lost_is_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    assert jobs._lost_page(r.data, DAY) is False  # this service's own files, read for real: none known lost
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert first_night.state(r.data) == "passed" and not marker.read(r.data).present
    assert ("auto_night", {"judged": True, "clean": True, "traded": True, "reasons": []}) in r.logs


@pytest.mark.parametrize("how", ["the_gateways_held_loss", "a_ledger_line", "a_page_still_spooled"])
def test_eod_a_first_night_with_a_page_lost_today_is_not_clean(tmp_path: Path, how: str) -> None:
    """Each trace is left by its real writer: the gateway's `page-lost.json`, the pager's ledger line, the spool."""
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    if how == "the_gateways_held_loss":
        r.gw._page_lost()
    elif how == "a_ledger_line":

        class Pager:
            def fire(self, *_a: object) -> None:
                raise RuntimeError("the pager lost an earlier priority-5 page")

        pages = runtime.Pages(
            Pager(),  # type: ignore[arg-type]
            str.lower,
            lambda *_a, **_k: None,
            r.gw.env,
            ledger=r.data / runtime.PAGE_LEDGER,
            now=r.clock,
        )
        pages.page("ANY")
    else:
        spool = runtime.alerts_root(r.data, job=True) / "spool" / ".p5"
        spool.mkdir(parents=True)
        (spool / "0001.json").write_text(json.dumps({"raised": r.clock().timestamp()}))
    assert jobs._lost_page(r.data, DAY) is True
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    m = marker.read(r.data)
    assert m.present and m.code == clean.NOT_CLEAN and first_night.pending(r.data)
    assert ("auto_night", {"judged": True, "clean": False, "traded": True, "reasons": ["PAGE_LOST"]}) in r.logs


@pytest.mark.parametrize("how", ["a_torn_ledger", "a_ledger_that_is_a_folder", "a_loss_file_that_is_not_json"])
def test_eod_a_first_night_whose_page_files_cannot_be_read_is_not_clean(tmp_path: Path, how: str) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    if how == "a_torn_ledger":
        (r.data / runtime.PAGE_LEDGER).write_text('{"event": "page", "ts": "2026-12-01T10:00:00-05:00"}\n{"event": "lo')
    elif how == "a_ledger_that_is_a_folder":
        (r.data / runtime.PAGE_LEDGER).mkdir()
    else:
        (r.data / "page-lost.json").write_text("{")
    assert jobs._lost_page(r.data, DAY) is None
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    m = marker.read(r.data)
    assert m.present and m.code == clean.NOT_CLEAN and first_night.pending(r.data)
    assert (
        "auto_night",
        {"judged": True, "clean": False, "traded": True, "reasons": ["PAGE_LOSS_NOT_KNOWN"]},
    ) in r.logs


def test_eod_a_clean_automatic_night_with_a_trade_passes_the_first_night(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert first_night.state(r.data) == "passed" and not marker.read(r.data).present


def test_eod_a_clean_automatic_night_with_no_trade_stays_pending(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert first_night.pending(r.data) and not marker.read(r.data).present


def test_eod_an_exit_with_no_stop_seen_before_it_is_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r, stop=False)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert marker.read(r.data).code == clean.NOT_CLEAN and first_night.pending(r.data)


def test_eod_a_position_still_held_is_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    r.b.pos["ABC"] = [1, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).code == clean.NOT_CLEAN


def test_eod_positions_that_cannot_be_read_are_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)

    def down() -> list[Any]:
        raise TransportError("down")

    r.b.positions = down  # type: ignore[method-assign]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).code == clean.NOT_CLEAN and first_night.pending(r.data)


def test_eod_a_mismatch_on_an_automatic_night_keeps_the_mismatch_as_the_markers_code(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    a_mismatch(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert marker.read(r.data).code == "RECONCILE_MISMATCH" and first_night.pending(r.data)


def test_eod_a_broker_that_cannot_be_read_is_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)

    def fills(_d: dt.date) -> list[Any]:
        raise TransportError("down")

    r.b.fills = fills  # type: ignore[method-assign,assignment]
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.FAILED
    assert marker.read(r.data).code == clean.NOT_CLEAN


def test_eod_a_disarm_today_is_not_clean(tmp_path: Path) -> None:
    from quantdesk_core.safety import DisarmReason

    r = rig(tmp_path, EOD_AT.replace(hour=11))
    automatic_night(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    r.clock.t = EOD_AT
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).present and first_night.pending(r.data)


def test_eod_a_journal_started_today_is_not_a_clean_night(tmp_path: Path) -> None:
    """A journal begins with a disarm row of its own day: the night of the day it was made is never clean."""
    r = Rig(tmp_path, now=EOD_AT)
    automatic_night(r)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).code == clean.NOT_CLEAN


def test_eod_the_owners_night_is_not_judged(tmp_path: Path) -> None:
    r = rig(tmp_path)
    journal_a_trade(r, stop=False)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert not marker.read(r.data).present and not (r.data / first_night.FILE).exists()


def test_eod_a_verdict_that_cannot_be_written_fails_the_run_and_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)

    def full(*_a: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(first_night, "write", full)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.FAILED
    assert "AUTO_NIGHT_UNWRITTEN" in r.pages and first_night.pending(r.data)


# ---- what is told, and whose read of the positions it is -----------------------------------------------------------------
def test_eod_a_night_that_is_not_clean_is_paged_as_a_notice_with_its_reasons_in_the_log(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r, stop=False)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert r.pages.count(clean.NOT_CLEAN) == 1
    got = next(f for e, f in r.logs if e == "auto_night")
    assert got["clean"] is False and got["reasons"] == ["STOP_NOT_BEFORE_EXIT"]
    assert runtime.page_priority(clean.NOT_CLEAN) == runtime.page_priority("OVERNIGHT_HOLD") == 4
    # run again that day: the pager sends one page a code and New York day
    assert runtime.page_key(clean.NOT_CLEAN, r.clock()) == "auto_night_not_clean:2026-12-01"


@pytest.mark.parametrize("trade", [True, False])
def test_eod_a_clean_night_is_not_paged(tmp_path: Path, trade: bool) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    if trade:
        journal_a_trade(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert clean.NOT_CLEAN not in r.pages


def test_eod_the_judgement_uses_the_positions_the_run_has_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    real, seen = jobs._eod_run, []

    def run(gw: Any, broker: Any, data_dir: Path, out: dict[str, Any]) -> int:
        code = real(gw, broker, data_dir, out)
        seen.append(out["held"])

        def never() -> list[Any]:
            raise AssertionError("a read of its own")

        r.b.positions = never  # type: ignore[method-assign]
        return code

    monkeypatch.setattr(jobs, "_eod_run", run)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert seen == [[]] and first_night.state(r.data) == "passed"


def test_eod_a_position_the_run_has_read_is_not_a_clean_night(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when the broker says flat a moment later: the judgement is of what the run read."""
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    real = jobs._eod_run

    def run(gw: Any, broker: Any, data_dir: Path, out: dict[str, Any]) -> int:
        code = real(gw, broker, data_dir, out)
        out["held"] = [SimpleNamespace(qty=1)]
        return code

    monkeypatch.setattr(jobs, "_eod_run", run)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert next(f for e, f in r.logs if e == "auto_night")["reasons"] == ["NOT_FLAT"]
    assert first_night.state(r.data) != "passed"


def test_eod_a_run_that_says_nothing_of_the_positions_has_not_read_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    monkeypatch.setattr(jobs, "_eod_run", lambda *_a: jobs.OK)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert next(f for e, f in r.logs if e == "auto_night")["reasons"] == ["POSITIONS_UNREADABLE"]


@pytest.mark.parametrize("how", ["problems", "raises"])
def test_eod_a_journal_that_is_not_whole_is_not_a_clean_night(tmp_path: Path, how: str) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    if how == "problems":
        r.gw.j.problems = ["line 3"]
    else:

        def records() -> list[Any]:
            raise OSError(5, "io")

        r.gw.j.records = records  # type: ignore[method-assign]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    got = next(f for e, f in r.logs if e == "auto_night")
    assert got["clean"] is False and got["reasons"] == ["JOURNAL_UNREADABLE"] and first_night.pending(r.data)
