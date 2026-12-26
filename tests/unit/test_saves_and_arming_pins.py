"""FF-7 and FF-9: edits of the fixes for the full disk (F4) and for the loss limits with no arming held (F8) that a
reviewer made and the suite did not notice. Each test here fails on one of them.

All dollar figures are test figures.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.safety import DisarmReason

from doubles.rig import Rig
from quantdesk_execution.gateway import PAGER_CHECK_FILE
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.journal import JournalError
from quantdesk_execution.types import AssetClass
from unit.test_exits_under_faults import Disk, always
from unit.test_loss_latch_day_arming import PER_DAY, _disarm_rows, _polls


# ---- FF-7: two trades behind their files at once ----------------------------------------------------------------------
def _two_unsaved(tmp: Path, mp: pytest.MonkeyPatch) -> tuple[Rig, Trade, Trade, Disk]:
    r = Rig(tmp)
    r.arm()
    _, a = r.entered()
    _, b = r.entered(symbol="XYZ")
    disk = Disk(mp, r)
    disk.full = always
    r.oms.note(a, "BEHIND")
    r.oms.note(b, "BEHIND")
    assert not _written(r, a) and not _written(r, b)
    return r, a, b, disk


def _written(r: Rig, t: Trade) -> bool:
    doc = json.loads(r.oms.store.path(t.trade_id).read_text(encoding="utf-8"))
    return "BEHIND" in [n[1] for n in doc["notes"]]


def test_ff7_both_files_are_written_again_by_one_poll_with_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, a, b, disk = _two_unsaved(tmp_path, monkeypatch)
    disk.full = None
    r.oms.save_again()  # what every poll calls
    assert _written(r, a) and _written(r, b)


@pytest.mark.parametrize("first", [0, 1])
def test_ff7_one_trade_saved_does_not_forget_the_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: int
) -> None:
    r, a, b, disk = _two_unsaved(tmp_path, monkeypatch)
    saved, other = (a, b) if first == 0 else (b, a)
    disk.full = lambda was, now: now["trade_id"] == other.trade_id  # room for the one only
    r.oms.save_again()
    assert _written(r, saved) and not _written(r, other)
    disk.full = None
    r.oms.save_again()
    assert _written(r, other)


# ---- FF-9: the page, and what is not the disk's -----------------------------------------------------------------------
def test_ff9_two_trades_unsaved_in_one_episode_are_one_page_under_its_own_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name is what the owner's runbook and the pager's own list know the page by."""
    r, _, _, _ = _two_unsaved(tmp_path, monkeypatch)
    assert r.pages.count("TRADE_FILE_UNWRITABLE") == 1


def test_ff9_a_value_error_of_a_save_is_raised_and_not_taken_for_a_full_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """json answers a value it cannot write with a ValueError as well as a TypeError: a defect of ours either way."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()

    def save(t: Trade) -> None:
        raise ValueError("Circular reference detected")

    monkeypatch.setattr(r.oms.store, "save", save)
    with pytest.raises(ValueError, match="Circular"):
        r.oms.save(t)
    assert "TRADE_FILE_UNWRITABLE" not in r.pages


# ---- FF-9: the LATCH disarm already recorded --------------------------------------------------------------------------
def _tripped_unarmed(tmp: Path, *, journal: bool) -> Rig:
    """The day's limit reached with no arming held and a trade of ours open; `journal`: it could take the row."""
    r = Rig(tmp)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    r.entered()
    r.arm_record = None
    _polls(r, 1)
    assert r.gw.arming is None
    real: Callable[..., Any] = r.journal.append

    def append(rec: Any, *a: Any, **k: Any) -> Any:
        if rec.get("type") == "disarm" and not journal:
            raise JournalError("JOURNAL_FAILURE")
        return real(rec, *a, **k)

    r.journal.append = append  # type: ignore[method-assign, assignment]
    r.b.equity = r.b.last_equity - PER_DAY
    _polls(r, 2)
    assert r.pages.count("DISARMED_LATCH") == 1 and _disarm_rows(r).count("LATCH") == int(journal)
    return r


@pytest.mark.parametrize("known_to", ["journal", "file"])
def test_ff9_a_latch_disarm_only_one_of_its_two_records_has_is_not_made_again_by_a_restart(
    tmp_path: Path, known_to: str
) -> None:
    r = _tripped_unarmed(tmp_path, journal=known_to == "journal")
    if known_to == "journal":
        (r.data / "disarms.json").unlink()
    rows = _disarm_rows(r).count("LATCH")
    for _ in range(2):
        r.restart()
        _polls(r, 2)
        assert r.gw.arming is None and "LATCH" in r.gw.disarmed
    assert r.pages.count("DISARMED_LATCH") == 1 and _disarm_rows(r).count("LATCH") == rows


def test_ff9_the_time_of_a_latch_disarm_is_the_file_s_when_both_have_one_as_a_restore_reads_it(tmp_path: Path) -> None:
    r = _tripped_unarmed(tmp_path, journal=True)
    p = r.data / "disarms.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["codes"]["LATCH"] = "2026-12-01T15:00:00+00:00"
    p.write_text(json.dumps(doc), encoding="utf-8")
    r.restart()
    _polls(r, 2)
    assert r.gw.disarmed["LATCH"] == "2026-12-01T15:00:00+00:00"


# ---- FF-9: which day an arming is of, and which arming is judged ------------------------------------------------------
def _loses_the_limit(r: Rig) -> bool:
    r.b.equity = r.b.last_equity - PER_DAY
    _polls(r, 2)
    return "day" in r.gw.latches.active(r.gw.ny_date())


def test_ff9_an_arming_stamped_in_another_zone_is_of_its_new_york_day(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    issued = (r.clock() - dt.timedelta(minutes=5)).astimezone(ZoneInfo("Australia/Sydney"))
    assert issued.date() != r.clock().astimezone(ET).date()
    r.arm(per_day_max_loss_usd=float(PER_DAY), issued_at=issued.isoformat())
    r.entered()
    r.arm_record = None
    _polls(r, 1)
    assert r.gw.arming is None and _loses_the_limit(r)


def test_ff9_the_evening_is_still_the_arming_s_day_when_the_utc_day_is_over(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    r.entered()
    r.clock.t = dt.datetime(2026, 12, 1, 21, 0, tzinfo=ET)
    assert r.clock.t.astimezone(dt.UTC).date() == dt.date(2026, 12, 2)
    _polls(r, 1)
    assert r.gw.arming is None and _loses_the_limit(r)


@pytest.mark.parametrize("foreign", [False, True], ids=["flat", "lots_not_ours"])
def test_ff9_an_arming_held_but_disarmed_is_still_the_one_judged(tmp_path: Path, foreign: bool) -> None:
    """Disarmed for another reason, with no trade of ours open: the arming is still held, and its limits stand for the
    whole account, as before. The latch is what refuses the next arming of the day."""
    r = Rig(tmp_path)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    if foreign:
        r.b.pos["XYZ"] = [5, Decimal("10.00"), AssetClass.STOCK]
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    assert r.gw.arming is not None and not r.gw.armed()
    assert _loses_the_limit(r)


def test_ff9_a_trade_of_ours_is_judged_when_the_view_does_not_show_its_lots(tmp_path: Path) -> None:
    """A positions answer that leaves the lots out is no proof they are gone: our own book is what counts here."""
    r = Rig(tmp_path)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    r.entered()
    (r.data / PAGER_CHECK_FILE).unlink()
    r.restart()
    r.b.positions = lambda: []  # type: ignore[method-assign]
    _polls(r, 1)
    assert r.gw.arming is None and [t.held for t in r.oms.active()] == [10] and not r.gw.positions
    assert _loses_the_limit(r)
