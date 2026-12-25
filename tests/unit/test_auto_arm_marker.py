"""The suspended marker (`auto_arm/marker.py`): written at every stop, read as suspended whenever it is there or
cannot be read, and removed only by a standing yes the api shows as given after the marker's own time."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from quantdesk_execution.auto_arm import marker

T = dt.datetime(2026, 12, 1, 11, 0, tzinfo=ET)


def grant(at: dt.datetime | str | None, granted: Any = True) -> dict[str, Any]:
    """The api's `auto` object, as far as the marker reads it."""
    return {"granted": granted, "granted_at": at.isoformat() if isinstance(at, dt.datetime) else at}


def test_marker_absent_is_not_suspended(tmp_path: Path) -> None:
    m = marker.read(tmp_path)
    assert not m.present and m.ts is None and m.code is None


def test_marker_write_then_read_gives_the_code_and_the_time(tmp_path: Path) -> None:
    marker.write(tmp_path, "LATCH", T)
    m = marker.read(tmp_path)
    assert m.present and m.code == "LATCH" and m.ts == T
    doc = json.loads((tmp_path / marker.FILE).read_text())
    assert set(doc) == {"code", "ts"} and doc["ts"].endswith("+00:00")  # stored in UTC, with its offset


def test_marker_file_name_is_the_one_the_host_reads(tmp_path: Path) -> None:
    marker.write(tmp_path, "KILL", T)
    assert marker.FILE == "auto-arm-suspended" and (tmp_path / "auto-arm-suspended").is_file()


@pytest.mark.parametrize(
    "content", ["", "{", "[]", "null", '{"code": "X"}', '{"code": "X", "ts": "nonsense"}',
                '{"code": "X", "ts": "2026-12-01T11:00:00"}', '{"code": "X", "ts": 5}', "\x00\xff"],
)  # fmt: skip
def test_marker_unreadable_is_suspended_and_has_no_time(tmp_path: Path, content: str) -> None:
    (tmp_path / marker.FILE).write_bytes(content.encode("latin-1"))
    m = marker.read(tmp_path)
    assert m.present and m.ts is None


def test_marker_a_folder_in_its_place_is_suspended(tmp_path: Path) -> None:
    (tmp_path / marker.FILE).mkdir()
    assert marker.read(tmp_path).present


def test_marker_no_permission_is_suspended(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    marker.write(tmp_path, "KILL", T)
    (tmp_path / marker.FILE).chmod(0)
    try:
        m = marker.read(tmp_path)
    finally:
        (tmp_path / marker.FILE).chmod(0o644)
    assert m.present and m.ts is None


def test_marker_a_data_folder_that_is_missing_or_cannot_be_searched_is_suspended(tmp_path: Path) -> None:
    assert marker.read(tmp_path / "gone").present
    assert os.geteuid() != 0
    d = tmp_path / "d"
    d.mkdir()
    d.chmod(0)
    try:
        assert marker.read(d).present
    finally:
        d.chmod(0o755)


def test_marker_a_dangling_link_is_suspended(tmp_path: Path) -> None:
    (tmp_path / marker.FILE).symlink_to(tmp_path / "nowhere")
    assert marker.read(tmp_path).present


def test_marker_a_write_that_fails_raises_to_the_caller(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(OSError):
            marker.write(tmp_path, "LATCH", T)
    finally:
        tmp_path.chmod(0o755)
    assert not marker.read(tmp_path).present


def test_marker_a_later_stop_moves_the_time_and_keeps_the_first_code(tmp_path: Path) -> None:
    marker.write(tmp_path, "LATCH", T)
    marker.write(tmp_path, "KILL", T + dt.timedelta(hours=3))
    m = marker.read(tmp_path)
    assert m.code == "LATCH" and m.ts == T + dt.timedelta(hours=3)


@pytest.mark.parametrize("back_s", [0, 1, 3600])
def test_marker_the_time_never_goes_back(tmp_path: Path, back_s: int) -> None:
    marker.write(tmp_path, "LATCH", T)
    was = (tmp_path / marker.FILE).stat()
    marker.write(tmp_path, "KILL", T - dt.timedelta(seconds=back_s))
    m = marker.read(tmp_path)
    assert m.code == "LATCH" and m.ts == T
    assert (tmp_path / marker.FILE).stat().st_ino == was.st_ino  # nothing was written


def test_marker_a_later_stop_that_cannot_be_written_raises_and_leaves_the_old_file(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    marker.write(tmp_path, "LATCH", T)
    was = (tmp_path / marker.FILE).read_bytes()
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(OSError):
            marker.write(tmp_path, "KILL", T + dt.timedelta(hours=3))
    finally:
        tmp_path.chmod(0o755)
    assert (tmp_path / marker.FILE).read_bytes() == was


@pytest.mark.parametrize("content", ["{", '{"code": "X"}', '{"code": "X", "ts": "2026-12-01T11:00:00"}', "[]"])
def test_marker_with_no_readable_time_stays_exactly_as_it_is_at_a_later_stop(tmp_path: Path, content: str) -> None:
    (tmp_path / marker.FILE).write_text(content)
    marker.write(tmp_path, "KILL", T)
    assert (tmp_path / marker.FILE).read_text() == content


def test_marker_an_unreadable_one_is_never_written_over(tmp_path: Path) -> None:
    """A marker with no readable time is the owner's to remove on the host: a later stop must not turn it into one
    that a new standing yes clears."""
    (tmp_path / marker.FILE).write_text("")
    marker.write(tmp_path, "KILL", T)
    assert (tmp_path / marker.FILE).read_text() == ""


# ---- cleared only by a standing yes given after the marker's time ----------------------------------------------------
def test_marker_cleared_by_a_standing_yes_granted_later(tmp_path: Path) -> None:
    marker.write(tmp_path, "LATCH", T)
    assert marker.clear_if_granted(tmp_path, grant(T + dt.timedelta(seconds=1))) is True
    assert not marker.read(tmp_path).present and not (tmp_path / marker.FILE).exists()


@pytest.mark.parametrize(
    "auto",
    [
        None,
        "granted",
        [],
        {},
        grant(T),  # the same instant is not later
        grant(T - dt.timedelta(days=1)),  # the yes that stood when the stop happened
        grant(T + dt.timedelta(hours=1), granted=False),
        grant(T + dt.timedelta(hours=1), granted="true"),
        grant(T + dt.timedelta(hours=1), granted=1),
        grant(None),
        grant("2026-12-02T11:00:00"),  # no offset: not a time
        grant("soon"),
        {"granted": True},
        {"granted_at": (T + dt.timedelta(hours=1)).isoformat()},
    ],
)
def test_marker_not_cleared_without_a_later_standing_yes(tmp_path: Path, auto: Any) -> None:
    marker.write(tmp_path, "LATCH", T)
    assert marker.clear_if_granted(tmp_path, auto) is False
    assert marker.read(tmp_path).present


@pytest.mark.parametrize("content", ["", "{", '{"code": "X"}', '{"code": "X", "ts": "2026-12-01T11:00:00"}'])
def test_marker_empty_or_unreadable_is_never_cleared_by_a_grant(tmp_path: Path, content: str) -> None:
    (tmp_path / marker.FILE).write_text(content)
    assert marker.clear_if_granted(tmp_path, grant(T + dt.timedelta(days=30))) is False
    assert marker.read(tmp_path).present and (tmp_path / marker.FILE).read_text() == content


def test_marker_a_removal_that_fails_leaves_it_suspended(tmp_path: Path) -> None:
    assert os.geteuid() != 0
    marker.write(tmp_path, "LATCH", T)
    tmp_path.chmod(0o555)
    try:
        assert marker.clear_if_granted(tmp_path, grant(T + dt.timedelta(hours=1))) is False
    finally:
        tmp_path.chmod(0o755)
    assert marker.read(tmp_path).present


def test_marker_absent_clears_nothing(tmp_path: Path) -> None:
    assert marker.clear_if_granted(tmp_path, grant(T)) is False
