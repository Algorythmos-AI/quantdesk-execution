"""Root's dated confirmation file, as the order service reads it (`auto_arm/confirm.py`): valid only with the known
schema, today's New York date, a time today, before 09:59 New York and not in the future, and the arming's own
figures hash. Anything else, and anything that cannot be read, is no confirmation."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from quantdesk_execution.auto_arm import confirm

T = dt.datetime(2026, 12, 1, 9, 50, tzinfo=ET)  # the arming is taken; root confirms
SHA = "ab" * 32
ISSUED = (T - dt.timedelta(minutes=2)).isoformat()


def doc(**over: Any) -> dict[str, Any]:
    d = {"schema": "quantdesk-infra/arm-confirm@1", "ny_date": "2026-12-01", "ts": T.isoformat(), "figures_sha256": SHA}
    return {**d, **over}


def put(folder: Path, body: Any, name: str = "2026-12-01.confirm.json") -> None:
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(body if isinstance(body, str) else json.dumps(body))


def test_confirm_a_valid_file_confirms(tmp_path: Path) -> None:
    put(tmp_path, doc())
    assert confirm.valid(tmp_path, T + dt.timedelta(seconds=20), SHA, ISSUED) is True


def test_confirm_the_file_is_the_dated_one_in_the_decisions_folder(tmp_path: Path) -> None:
    assert confirm.path(tmp_path, dt.date(2026, 12, 1)) == tmp_path / "2026-12-01.confirm.json"
    put(tmp_path, doc(), name="2026-11-30.confirm.json")  # yesterday's file under yesterday's name: not today's
    assert confirm.valid(tmp_path, T, SHA, ISSUED) is False


def test_confirm_no_folder_configured_or_no_file_is_no_confirmation(tmp_path: Path) -> None:
    assert confirm.valid(None, T, SHA, ISSUED) is False
    assert confirm.valid(tmp_path / "gone", T, SHA, ISSUED) is False
    assert confirm.valid(tmp_path, T, SHA, ISSUED) is False


@pytest.mark.parametrize(
    "body",
    [
        "",
        "{",
        "[]",
        "null",
        doc(schema="quantdesk-infra/arm-confirm@2"),
        doc(schema="quantdesk-infra/arm-decision@1"),
        doc(ny_date="2026-11-30"),
        doc(ny_date="2026-12-02"),
        doc(ny_date=20261201),
        doc(ts="2026-12-01T09:50:00"),  # no offset
        doc(ts="soon"),
        doc(ts=None),
        doc(ts=(T - dt.timedelta(days=1)).isoformat()),  # yesterday's time under today's date
        doc(ts=T.replace(hour=9, minute=59).isoformat()),  # 09:59:00 is not before 09:59
        doc(ts=T.replace(hour=10, minute=5).isoformat()),
        doc(ts=(T + dt.timedelta(minutes=5)).isoformat()),  # ahead of this clock
        doc(figures_sha256="cd" * 32),
        doc(figures_sha256=SHA.upper()),
        doc(figures_sha256=SHA[:-1]),
        doc(figures_sha256=None),
        doc(figures_sha256=5),
        {k: v for k, v in doc().items() if k != "schema"},
        {k: v for k, v in doc().items() if k != "ny_date"},
        {k: v for k, v in doc().items() if k != "ts"},
        {k: v for k, v in doc().items() if k != "figures_sha256"},
    ],
)
def test_confirm_anything_else_is_no_confirmation(tmp_path: Path, body: Any) -> None:
    put(tmp_path, body)
    assert confirm.valid(tmp_path, T + dt.timedelta(seconds=30), SHA, ISSUED) is False


@pytest.mark.parametrize("known", [None, "", "zz" * 32, SHA[:-2], 7])
def test_confirm_without_the_armings_own_hash_nothing_confirms(tmp_path: Path, known: Any) -> None:
    put(tmp_path, doc(figures_sha256=known if isinstance(known, str) else SHA))
    assert confirm.valid(tmp_path, T, known, ISSUED) is False


def test_confirm_a_time_one_second_before_the_deadline_is_in_time_even_when_read_after_it(tmp_path: Path) -> None:
    """The confirmation was written by 09:59; a poll that reads it a moment later still finds it valid."""
    put(tmp_path, doc(ts=T.replace(hour=9, minute=58, second=59).isoformat()))
    assert confirm.valid(tmp_path, T.replace(hour=9, minute=59, second=2), SHA, ISSUED) is True


def test_confirm_a_time_at_or_after_the_deadline_is_too_late_whenever_it_is_read(tmp_path: Path) -> None:
    for late in (T.replace(minute=59, second=0), T.replace(minute=59, second=30), T.replace(hour=10, minute=0)):
        put(tmp_path, doc(ts=late.isoformat()))
        assert confirm.valid(tmp_path, late, SHA, ISSUED) is False  # read in the very second it was written
        assert confirm.valid(tmp_path, T.replace(hour=10, minute=5), SHA, ISSUED) is False


def test_confirm_todays_file_read_tomorrow_is_not_valid(tmp_path: Path) -> None:
    put(tmp_path, doc())
    put(tmp_path, doc(), name="2026-12-02.confirm.json")  # a copy under tomorrow's name still says 1 December inside
    assert confirm.valid(tmp_path, T + dt.timedelta(days=1), SHA, ISSUED) is False


def test_confirm_a_time_given_in_another_zone_is_judged_in_new_york(tmp_path: Path) -> None:
    put(tmp_path, doc(ts=T.astimezone(dt.UTC).isoformat()))  # 14:50 UTC is 09:50 New York
    assert confirm.valid(tmp_path, T + dt.timedelta(seconds=5), SHA, ISSUED) is True
    put(tmp_path, doc(ts="2026-12-01T09:50:00+00:00"))  # 04:50 New York: today, before the deadline, in the past
    assert confirm.valid(tmp_path, T, SHA, "2026-12-01T00:01:00-05:00") is True
    put(tmp_path, doc(ts="2026-12-01T03:00:00+00:00"))  # 22:00 on 30 November in New York: not today
    assert confirm.valid(tmp_path, T, SHA, ISSUED) is False


def test_confirm_an_unreadable_file_or_a_folder_is_no_confirmation(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    put(tmp_path, doc())
    p = tmp_path / "2026-12-01.confirm.json"
    p.chmod(0)
    try:
        assert confirm.valid(tmp_path, T, SHA, ISSUED) is False
    finally:
        p.chmod(0o644)
    p.unlink()
    p.mkdir()
    assert confirm.valid(tmp_path, T, SHA, ISSUED) is False


def test_confirm_a_file_too_large_to_be_one_is_not_read(tmp_path: Path) -> None:
    put(tmp_path, json.dumps({**doc(), "pad": "x" * 70000}))
    assert confirm.valid(tmp_path, T, SHA, ISSUED) is False


@pytest.mark.parametrize(
    ("hms", "past"),
    [((9, 58, 59), False), ((9, 59, 0), True), ((9, 59, 1), True), ((16, 0, 0), True), ((0, 0, 1), False)],
)
def test_confirm_deadline_is_0959_new_york(hms: tuple[int, int, int], past: bool) -> None:
    now = T.replace(hour=hms[0], minute=hms[1], second=hms[2])
    assert confirm.past_deadline(now, dt.date(2026, 12, 1)) is past


def test_confirm_deadline_has_passed_on_any_later_day_and_never_on_an_earlier_one() -> None:
    assert confirm.past_deadline(T.replace(hour=0, minute=0) + dt.timedelta(days=1), dt.date(2026, 12, 1)) is True
    assert confirm.past_deadline(T.replace(hour=23) - dt.timedelta(days=1), dt.date(2026, 12, 1)) is False


def test_confirm_deadline_is_read_in_new_york_whatever_zone_the_clock_gives() -> None:
    utc = dt.datetime(2026, 12, 1, 14, 59, 0, tzinfo=dt.UTC)  # 09:59:00 New York
    assert confirm.past_deadline(utc, dt.date(2026, 12, 1)) is True
    assert confirm.past_deadline(utc - dt.timedelta(seconds=1), dt.date(2026, 12, 1)) is False


@pytest.mark.parametrize(
    ("before_s", "ok"), [(-1, True), (0, True), (0.001, False), (60, False), (9 * 3600, False)]
)  # fmt: skip
def test_confirm_one_written_before_the_arming_was_issued_does_not_count(
    tmp_path: Path, before_s: float, ok: bool
) -> None:
    put(tmp_path, doc(ts=(dt.datetime.fromisoformat(ISSUED) - dt.timedelta(seconds=before_s)).isoformat()))
    assert confirm.valid(tmp_path, T, SHA, ISSUED) is ok


@pytest.mark.parametrize("issued", [None, "", "soon", "2026-12-01T09:48:00", 5])
def test_confirm_nothing_confirms_an_arming_whose_own_time_cannot_be_read(tmp_path: Path, issued: Any) -> None:
    put(tmp_path, doc())
    assert confirm.valid(tmp_path, T, SHA, issued) is False
