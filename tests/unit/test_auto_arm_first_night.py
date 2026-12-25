"""The first automatic night (`auto_arm/first_night.py`): the state file, pending until a clean night, and the
count of the day's entries from the order service's own trade files, which a restart cannot forget."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json, intent_id

from quantdesk_execution.auto_arm import first_night

DAY = dt.date(2026, 12, 1)
T = dt.datetime(2026, 12, 1, 16, 45, tzinfo=ET)
ENGINES = ("gap_hunter", "options_clone")


def trade_file(folder: Path, engine: str, day: dt.date, salt: str = "a") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{intent_id(engine, day, canonical_json({'n': salt}))}.json"
    p.write_text("{}")  # the count never opens a trade file: its name says whose it is and of which day
    return p


# ---- the state file ------------------------------------------------------------------------------------------------
def test_first_night_no_file_is_pending(tmp_path: Path) -> None:
    assert first_night.FILE == "auto-arm-first-night"
    assert first_night.state(tmp_path) == "pending" and first_night.pending(tmp_path)


def test_first_night_passed_is_read_back_and_nothing_else_is_passed(tmp_path: Path) -> None:
    first_night.write(tmp_path, "passed", T)
    assert first_night.state(tmp_path) == "passed" and not first_night.pending(tmp_path)
    doc = json.loads((tmp_path / first_night.FILE).read_text())
    assert doc["state"] == "passed" and doc["ts"].endswith("+00:00")
    first_night.write(tmp_path, "pending", T)
    assert first_night.pending(tmp_path)


@pytest.mark.parametrize(
    "content", ["", "{", "passed", '"passed"', '["passed"]', '{"state": "PASSED"}', '{"state": true}', '{"state": 1}',
                '{"State": "passed"}', '{"state": "passed "}', "null"],
)  # fmt: skip
def test_first_night_an_unreadable_or_odd_file_is_pending(tmp_path: Path, content: str) -> None:
    (tmp_path / first_night.FILE).write_text(content)
    assert first_night.pending(tmp_path)


def test_first_night_a_file_that_cannot_be_opened_is_pending(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    first_night.write(tmp_path, "passed", T)
    (tmp_path / first_night.FILE).chmod(0)
    try:
        assert first_night.pending(tmp_path)
    finally:
        (tmp_path / first_night.FILE).chmod(0o644)


def test_first_night_only_the_two_states_can_be_written(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        first_night.write(tmp_path, "clean", T)


def test_first_night_a_write_that_fails_raises(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(OSError):
            first_night.write(tmp_path, "passed", T)
    finally:
        tmp_path.chmod(0o755)
    assert first_night.pending(tmp_path)


# ---- the day's entries, from the trade files -----------------------------------------------------------------------
def test_first_night_no_trades_folder_is_no_entry(tmp_path: Path) -> None:
    assert first_night.entries_today(tmp_path / "trades", DAY, ENGINES) == 0
    assert first_night.one_entry_used(tmp_path / "trades", DAY, ENGINES) is False


def test_first_night_counts_todays_trade_files_of_the_engines(tmp_path: Path) -> None:
    tr = tmp_path / "trades"
    trade_file(tr, "gap_hunter", DAY)
    assert first_night.entries_today(tr, DAY, ENGINES) == 1 and first_night.one_entry_used(tr, DAY, ENGINES)
    trade_file(tr, "options_clone", DAY, "b")
    assert first_night.entries_today(tr, DAY, ENGINES) == 2


def test_first_night_other_days_and_the_gateways_own_delivery_trades_do_not_count(tmp_path: Path) -> None:
    tr = tmp_path / "trades"
    trade_file(tr, "gap_hunter", DAY - dt.timedelta(days=1))
    trade_file(tr, "gap_hunter", DAY + dt.timedelta(days=1), "b")
    trade_file(tr, "execution", DAY, "c")  # a delivery the gateway protects: not an engine's entry
    assert first_night.entries_today(tr, DAY, ENGINES) == 0
    assert first_night.one_entry_used(tr, DAY, ENGINES) is False


def test_first_night_a_trade_file_being_written_is_not_counted_twice(tmp_path: Path) -> None:
    tr = tmp_path / "trades"
    p = trade_file(tr, "gap_hunter", DAY)
    p.with_name(f".{p.name}.tmp").write_text("{")  # the store's own temporary name
    assert first_night.entries_today(tr, DAY, ENGINES) == 1


def test_first_night_a_trade_file_whose_name_cannot_be_read_counts_as_todays(tmp_path: Path) -> None:
    tr = tmp_path / "trades"
    tr.mkdir()
    (tr / "qd-what-is-this.json").write_text("{}")
    assert first_night.entries_today(tr, DAY, ENGINES) == 1


def test_first_night_a_trades_folder_that_cannot_be_listed_is_the_limit_reached(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    tr = tmp_path / "trades"
    tr.mkdir()
    tr.chmod(0)
    try:
        assert first_night.entries_today(tr, DAY, ENGINES) is None
        assert first_night.one_entry_used(tr, DAY, ENGINES) is True
    finally:
        tr.chmod(0o755)


def test_first_night_a_file_where_the_trades_folder_should_be_is_the_limit_reached(tmp_path: Path) -> None:
    (tmp_path / "trades").write_text("x")
    assert first_night.one_entry_used(tmp_path / "trades", DAY, ENGINES) is True


def test_first_night_quantity_is_one_at_most() -> None:
    assert first_night.MAX_QTY == 1
    assert [first_night.cap(q) for q in (0, 1, 2, 10)] == [0, 1, 1, 1]
