"""The dollar loss latches' files and boundaries (risk/latches.py).

What a tripped latch writes (its file name and exact JSON), which latch files `active` believes and for which key,
the unreadable cases, the closed-days record (its file, its 14-day keep, its sorted keys), the week's P&L across an
ISO-week and a year boundary, and every `check` threshold at its exact edge."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, NoReturn

import pytest

from quantdesk_execution.risk.latches import Latches, durable_write

DAY = dt.date(2026, 12, 2)  # a Wednesday, ISO week 2026-W49
NOW = dt.datetime(2026, 12, 2, 15, 0, tzinfo=dt.UTC)


def write(root: Path, name: str, doc: object) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(json.dumps(doc), encoding="utf-8")


def test_a_tripped_latch_is_one_exact_json_file_in_a_new_nested_folder(tmp_path: Path) -> None:
    root = tmp_path / "a" / "b"
    Latches(root).trip("engine:gh", "2026-12-02", "ENGINE_LOSS", NOW)
    assert sorted(p.name for p in root.iterdir()) == ["engine_gh"]
    assert json.loads((root / "engine_gh").read_text(encoding="utf-8")) == {
        "key": "2026-12-02",
        "code": "ENGINE_LOSS",
        "at": NOW.isoformat(),
    }
    durable_write(tmp_path / "c" / "d" / "x", "text")
    assert (tmp_path / "c" / "d" / "x").read_text(encoding="utf-8") == "text"
    assert sorted(p.name for p in (tmp_path / "c" / "d").iterdir()) == ["x"]


@pytest.mark.parametrize(
    ("kind", "key", "live"),
    [
        ("week", "2026-W49", True),
        ("week", "2026-12-02", False),
        ("day", "2026-12-02", True),
        ("day", "2026-W49", False),
    ],
)
def test_key_live_compares_a_week_latch_to_the_iso_week_and_any_other_to_the_date(
    tmp_path: Path, kind: str, key: str, live: bool
) -> None:
    assert Latches(tmp_path)._key_live(kind, key, DAY) is live


@pytest.mark.parametrize(
    ("files", "engine", "expected"),
    [
        ({}, None, []),
        ({"day": {"key": "2026-12-02"}}, None, ["day"]),  # no week file: the day latch is still read
        ({"day": {"key": "2026-12-01"}}, None, []),  # yesterday's day latch has ended
        ({"week": {"key": "2026-W49"}, "correlated": {"key": "2026-12-02"}}, None, ["week", "correlated"]),
        ({"week": {"key": "2026-12-02"}}, None, []),  # a week latch keyed by a date is not this week's
        ({"engine_gh": {"key": "2026-12-02"}}, "gh", ["engine:gh"]),
        ({"engine_gh": {"key": "2026-12-02"}, "engine_None": {"key": "2026-12-02"}}, None, []),  # no engine asked
        ({"day": "not json"}, None, ["day:unreadable"]),
        ({"day": {"KEY": "2026-12-02"}}, None, ["day:unreadable"]),
        # an unreadable latch does not stop the ones after it from being read
        ({"week": "not json", "day": {"key": "2026-12-02"}}, None, ["week:unreadable", "day"]),
    ],
)
def test_active_lists_the_latches_in_force_today(
    tmp_path: Path, files: dict[str, Any], engine: str | None, expected: list[str]
) -> None:
    root = tmp_path / "latches"
    root.mkdir()
    for name, doc in files.items():
        if isinstance(doc, str):
            (root / name).write_text(doc, encoding="utf-8")
        else:
            write(root, name, doc)
    assert Latches(root).active(DAY, engine) == expected


def test_an_unlistable_latch_folder_is_a_latch_in_force(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(self: Path) -> NoReturn:
        raise PermissionError("no read")

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert Latches(tmp_path).active(DAY) == ["folder:unreadable"]


def test_closed_days_reads_every_key_and_value_as_text(tmp_path: Path) -> None:
    write(tmp_path, "days.json", {"2026-12-01": -10, "2026-11-30": "5.5"})
    assert Latches(tmp_path).closed_days() == {"2026-12-01": "-10", "2026-11-30": "5.5"}


def test_record_day_keeps_13_days_back_drops_14_and_writes_sorted_keys(tmp_path: Path) -> None:
    write(tmp_path, "days.json", {"2026-12-03": "-3", "2026-12-02": "-2", "2026-12-01": "-1"})
    Latches(tmp_path).record_day(dt.date(2026, 12, 15), Decimal("-7.50"))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["days.json"]
    text = (tmp_path / "days.json").read_text(encoding="utf-8")
    assert text == '{"2026-12-02": "-2", "2026-12-03": "-3", "2026-12-15": "-7.50"}'
    fresh = tmp_path / "fresh"
    Latches(fresh).record_day(dt.date(2026, 12, 15), Decimal(1))
    assert [p.name for p in fresh.iterdir()] == ["days.json"]


@pytest.mark.parametrize(
    ("days", "day", "today", "expected"),
    [
        # Mon and Tue of W49 count; Sunday is W48; today's own recorded row is replaced by today's figure
        (
            {"2026-11-29": "-1000", "2026-11-30": "-100", "2026-12-01": "-50", "2026-12-02": "-999"},
            DAY,
            Decimal(-7),
            Decimal(-157),
        ),
        ({}, DAY, Decimal(-7), Decimal(-7)),
        # Friday 2027-01-01 is in ISO week 2026-W53, with Monday 2026-12-28; Sunday 2026-12-27 is W52
        ({"2026-12-27": "-1000", "2026-12-28": "-30"}, dt.date(2027, 1, 1), Decimal(5), Decimal(-25)),
    ],
)
def test_week_pnl_sums_the_iso_weeks_closed_days_plus_today(
    tmp_path: Path, days: dict[str, str], day: dt.date, today: Decimal, expected: Decimal
) -> None:
    write(tmp_path, "days.json", days)
    assert Latches(tmp_path).week_pnl(day, today) == expected


def run_check(root: Path, **over: Any) -> list[str]:
    args: dict[str, Any] = {
        "equity": Decimal(100000),
        "last_equity": Decimal(100000),
        "per_day": Decimal(500),
        "per_week": Decimal(1000),
        "per_trade": Decimal(100),
        "engine_realised": {},
        "correlated_usd": Decimal(50),
    }
    args.update(over)
    return Latches(root).check(DAY, NOW, **args)


def latch_file(root: Path, name: str) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((root / name).read_text(encoding="utf-8"))
    return out


@pytest.mark.parametrize(
    ("over", "expected", "files"),
    [
        ({}, [], {}),
        # the day's loss exactly at the limit trips the day latch (and not the week's)
        ({"equity": Decimal(99500)}, ["day"], {"day": ("2026-12-02", "DAY_LOSS")}),
        ({"equity": Decimal("99500.01")}, [], {}),
        # the week's loss exactly at its limit trips the week latch, keyed by the ISO week
        (
            {"equity": Decimal(99600), "per_week": Decimal(400)},
            ["week"],
            {"week": ("2026-W49", "WEEK_LOSS")},
        ),
        # two engines each down more than correlated_usd: every engine stops
        (
            {"engine_realised": {"a": Decimal("-50.01"), "b": Decimal("-50.01"), "c": Decimal(0)}},
            ["correlated"],
            {"correlated": ("2026-12-02", "CORRELATED_LOSS")},
        ),
        ({"engine_realised": {"a": Decimal(-50), "b": Decimal(-50)}}, [], {}),
        ({"engine_realised": {"a": Decimal("-50.01"), "b": Decimal(0)}}, [], {}),
        # an engine down exactly 2 x per-trade stops that engine (not returned: it is not account-wide)
        (
            {"engine_realised": {"a": Decimal(-200)}, "correlated_usd": Decimal(1000)},
            [],
            {"engine_a": ("2026-12-02", "ENGINE_LOSS")},
        ),
        ({"engine_realised": {"a": Decimal("-199.99")}, "correlated_usd": Decimal(1000)}, [], {}),
        ({"engine_realised": {"a": Decimal(-1)}, "correlated_usd": Decimal(1000)}, [], {}),
    ],
)
def test_check_trips_each_latch_at_its_exact_edge(
    tmp_path: Path, over: dict[str, Any], expected: list[str], files: dict[str, tuple[str, str]]
) -> None:
    root = tmp_path / "latches"
    assert run_check(root, **over) == expected
    names = sorted(p.name for p in root.iterdir()) if root.exists() else []
    assert names == sorted(files)
    for name, (key, code) in files.items():
        assert latch_file(root, name) == {"key": key, "code": code, "at": NOW.isoformat()}
