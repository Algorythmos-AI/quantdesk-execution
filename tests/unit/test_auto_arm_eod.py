"""The end-of-day reconcile job and automatic arming (`jobs.eod_reconcile`): a mismatch at 16:45 writes the
suspended marker, with or without an arming; and the job judges the first automatic night from its own broker read,
its own result and the journal. The source for "no lost page" is not settled: as built the job passes "not known",
which is not clean, so these tests set it where they test the rest."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json, client_order_id, intent_id

from doubles.rig import Rig
from quantdesk_execution import jobs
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
    night.write(r.data, night.Night(status, DAY.isoformat(), "2026-12-01T09:48:00-05:00", "ab" * 32, True), r.clock())


def journal_a_trade(r: Rig, *, stop: bool = True) -> None:
    def put(event: str, leg: str, at: dt.datetime, qty: int | None = None) -> None:
        cid = client_order_id(TID, leg, 0)
        r.journal.append(
            order_event(event, seq=r.journal.seq, intent_id=TID, engine="gap_hunter", account_ref="live-main",
                        client_order_id=cid, now=at, qty_filled=qty, avg_price=1.5 if qty else None)
        )  # fmt: skip

    t = EOD_AT.replace(hour=10, minute=5)
    put("sent", "entry", t)
    put("fill", "entry", t + dt.timedelta(seconds=1), 1)
    if stop:
        put("protected", "protect", t + dt.timedelta(seconds=2))
    put("sent", "exit", t + dt.timedelta(minutes=30))
    put("fill", "exit", t + dt.timedelta(minutes=30, seconds=1), 1)


def a_mismatch(r: Rig) -> None:
    r.b.fill_log.append(Fill("b-99999", "ABC", "buy", 1, Decimal(20), r.clock(), "x"))


@pytest.fixture
def settled(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lost-page source, set to "none lost" for the tests of everything else."""
    monkeypatch.setattr(jobs, "_lost_page", lambda _data, _day: False)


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
def test_eod_as_built_no_automatic_night_is_judged_clean_while_the_lost_page_source_is_not_settled(
    tmp_path: Path,
) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    assert jobs._lost_page(r.data, DAY) is None
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    m = marker.read(r.data)
    assert m.present and m.code == clean.NOT_CLEAN and first_night.pending(r.data)
    assert (
        "auto_night",
        {"judged": True, "clean": False, "traded": True, "reasons": ["PAGE_LOSS_NOT_KNOWN"]},
    ) in r.logs


@pytest.mark.usefixtures("settled")
def test_eod_a_clean_automatic_night_with_a_trade_passes_the_first_night(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert first_night.state(r.data) == "passed" and not marker.read(r.data).present


@pytest.mark.usefixtures("settled")
def test_eod_a_clean_automatic_night_with_no_trade_stays_pending(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert first_night.pending(r.data) and not marker.read(r.data).present


@pytest.mark.usefixtures("settled")
def test_eod_an_exit_with_no_stop_seen_before_it_is_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r, stop=False)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert marker.read(r.data).code == clean.NOT_CLEAN and first_night.pending(r.data)


@pytest.mark.usefixtures("settled")
def test_eod_a_position_still_held_is_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    r.b.pos["ABC"] = [1, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).code == clean.NOT_CLEAN


@pytest.mark.usefixtures("settled")
def test_eod_positions_that_cannot_be_read_are_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)

    def down() -> list[Any]:
        raise TransportError("down")

    r.b.positions = down  # type: ignore[method-assign]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).code == clean.NOT_CLEAN and first_night.pending(r.data)


@pytest.mark.usefixtures("settled")
def test_eod_a_mismatch_on_an_automatic_night_keeps_the_mismatch_as_the_markers_code(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)
    a_mismatch(r)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert marker.read(r.data).code == "RECONCILE_MISMATCH" and first_night.pending(r.data)


@pytest.mark.usefixtures("settled")
def test_eod_a_broker_that_cannot_be_read_is_not_clean(tmp_path: Path) -> None:
    r = rig(tmp_path)
    automatic_night(r)

    def fills(_d: dt.date) -> list[Any]:
        raise TransportError("down")

    r.b.fills = fills  # type: ignore[method-assign,assignment]
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.FAILED
    assert marker.read(r.data).code == clean.NOT_CLEAN


@pytest.mark.usefixtures("settled")
def test_eod_a_disarm_today_is_not_clean(tmp_path: Path) -> None:
    from quantdesk_core.safety import DisarmReason

    r = rig(tmp_path, EOD_AT.replace(hour=11))
    automatic_night(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    r.clock.t = EOD_AT
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).present and first_night.pending(r.data)


@pytest.mark.usefixtures("settled")
def test_eod_a_journal_started_today_is_not_a_clean_night(tmp_path: Path) -> None:
    """A journal begins with a disarm row of its own day: the night of the day it was made is never clean."""
    r = Rig(tmp_path, now=EOD_AT)
    automatic_night(r)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert marker.read(r.data).code == clean.NOT_CLEAN


@pytest.mark.usefixtures("settled")
def test_eod_the_owners_night_is_not_judged(tmp_path: Path) -> None:
    r = rig(tmp_path)
    journal_a_trade(r, stop=False)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert not marker.read(r.data).present and not (r.data / first_night.FILE).exists()


@pytest.mark.usefixtures("settled")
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
