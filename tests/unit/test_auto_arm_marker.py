"""The suspended marker (`auto_arm/marker.py`): written at every stop, read as suspended whenever it is there or
cannot be read, and removed only by a standing yes the api shows as given after the marker's own time."""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from quantdesk_execution.auto_arm import marker
from quantdesk_execution.risk.latches import durable_remove, durable_write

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
    marker.note(tmp_path, grant(T - dt.timedelta(days=1)), after=True)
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
    marker.note(tmp_path, grant(T - dt.timedelta(days=1)), after=True)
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
    marker.note(tmp_path, grant(T - dt.timedelta(days=1)), after=True)
    tmp_path.chmod(0o555)
    try:
        assert marker.clear_if_granted(tmp_path, grant(T + dt.timedelta(hours=1))) is False
    finally:
        tmp_path.chmod(0o755)
    assert marker.read(tmp_path).present


def test_marker_absent_clears_nothing(tmp_path: Path) -> None:
    assert marker.clear_if_granted(tmp_path, grant(T)) is False


# ---- a yes given before a stop never clears it, whatever any clock says -----------------------------------------------
DAY = dt.timedelta(days=1)
NO_YES = {"granted": False, "granted_at": None}


def test_marker_the_first_yes_read_after_a_stop_may_be_from_before_it(tmp_path: Path) -> None:
    """The stop's clock was three days behind. The yes the api shows at the first read after it was there already."""
    marker.write(tmp_path, "AUTO_RESTART", T - 3 * DAY)
    assert marker.clear_if_granted(tmp_path, grant(T)) is False  # nothing was read since the stop
    marker.note(tmp_path, grant(T), after=True)
    m = marker.read(tmp_path)
    assert m.code == "AUTO_RESTART" and m.ts == T
    assert marker.clear_if_granted(tmp_path, grant(T)) is False
    assert marker.clear_if_granted(tmp_path, grant(T + dt.timedelta(seconds=1))) is True


def test_marker_a_state_read_before_the_stop_settles_nothing(tmp_path: Path) -> None:
    marker.write(tmp_path, "KILL", T - DAY)
    marker.note(tmp_path, grant(T - 2 * DAY), after=False)
    assert marker.read(tmp_path).ts == T - DAY
    assert marker.clear_if_granted(tmp_path, grant(T)) is False


def test_marker_every_stop_is_dated_after_the_newest_yes_ever_seen(tmp_path: Path) -> None:
    marker.note(tmp_path, grant(T), after=True)
    marker.note(tmp_path, grant(T - DAY), after=True)  # an api that shows an older one takes nothing back
    marker.write(tmp_path, "KILL", T - 3 * DAY)
    assert marker.read(tmp_path).ts == T


@pytest.mark.parametrize("content", [None, "", "{", "[]", '{"granted_at": 5}', "\x00"])
def test_marker_with_no_readable_memory_of_a_yes_the_next_one_read_is_taken_as_older(
    tmp_path: Path, content: str | None
) -> None:
    marker.write(tmp_path, "KILL", T - DAY)
    marker.note(tmp_path, grant(T - 2 * DAY), after=True)
    p = tmp_path / marker.YES_FILE
    p.unlink() if content is None else p.write_text(content)
    assert marker.clear_if_granted(tmp_path, grant(T)) is False
    marker.note(tmp_path, grant(T), after=True)
    assert marker.clear_if_granted(tmp_path, grant(T)) is False and marker.read(tmp_path).ts == T
    assert marker.clear_if_granted(tmp_path, grant(T + DAY)) is True


def test_marker_a_stop_on_a_clock_set_back_after_a_read_asks_for_a_new_read(tmp_path: Path) -> None:
    """Stop, read, a new yes nobody read yet, then a second stop whose clock is behind the first one's: the marker's
    time does not move, and the yes from between the two still clears nothing."""
    marker.write(tmp_path, "KILL", T)
    marker.note(tmp_path, grant(T - DAY), after=True)
    between = grant(T + dt.timedelta(minutes=5))
    marker.write(tmp_path, "LATCH", T - dt.timedelta(hours=2))
    assert marker.clear_if_granted(tmp_path, between) is False
    marker.note(tmp_path, between, after=True)
    assert marker.clear_if_granted(tmp_path, between) is False


def test_marker_a_stop_after_the_owner_removed_the_file_asks_for_a_new_read_too(tmp_path: Path) -> None:
    marker.note(tmp_path, grant(T + DAY), after=True)  # an api clock that was ahead
    marker.write(tmp_path, "KILL", T)
    marker.note(tmp_path, grant(T + DAY), after=True)
    (tmp_path / marker.FILE).unlink()
    marker.write(tmp_path, "KILL", T)  # the same time as the one that was read
    assert marker.clear_if_granted(tmp_path, grant(T + 2 * DAY)) is False


def test_marker_with_no_yes_at_all_after_the_stop_the_next_one_clears_it(tmp_path: Path) -> None:
    marker.write(tmp_path, "KILL", T)
    marker.note(tmp_path, NO_YES, after=True)
    assert marker.clear_if_granted(tmp_path, NO_YES) is False
    assert marker.clear_if_granted(tmp_path, grant(T + dt.timedelta(minutes=1))) is True


@pytest.mark.parametrize(
    "auto", [None, "x", {}, {"granted": True}, grant(None), grant("soon"), {"granted": 1, "granted_at": None},
             {"granted": False, "granted_at": "soon"}, {"granted_at": T.isoformat()}],
)  # fmt: skip
def test_marker_a_state_that_does_not_say_is_no_read(tmp_path: Path, auto: Any) -> None:
    marker.write(tmp_path, "KILL", T - DAY)
    marker.note(tmp_path, auto, after=True)
    assert marker.clear_if_granted(tmp_path, grant(T)) is False


@pytest.mark.parametrize("fails", ["auto-arm-suspended", "auto-arm-yes"])
def test_marker_a_crash_between_the_marker_and_the_memory_is_done_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    marker.write(tmp_path, "AUTO_RESTART", T - DAY)
    real = durable_write

    def crash(p: Path, text: str) -> None:
        if p.name == fails:
            raise OSError(5, "io")
        real(p, text)

    monkeypatch.setattr(marker, "durable_write", crash)
    with pytest.raises(OSError):
        marker.note(tmp_path, grant(T), after=True)
    monkeypatch.setattr(marker, "durable_write", real)
    assert marker.clear_if_granted(tmp_path, grant(T)) is False
    marker.note(tmp_path, grant(T), after=True)
    assert marker.clear_if_granted(tmp_path, grant(T)) is False and marker.read(tmp_path).ts == T


def test_marker_a_stop_whose_memory_cannot_be_written_raises_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = durable_write

    def full(p: Path, text: str) -> None:
        if p.name == marker.YES_FILE:
            raise OSError(28, "full")
        real(p, text)

    monkeypatch.setattr(marker, "durable_write", full)
    with pytest.raises(OSError):
        marker.write(tmp_path, "KILL", T)
    assert marker.read(tmp_path).present  # the marker itself is there: the caller says it again


def test_marker_a_time_that_cannot_be_read_is_not_given_one_by_a_look_at_the_api(tmp_path: Path) -> None:
    (tmp_path / marker.FILE).write_text("{")
    marker.note(tmp_path, grant(T), after=True)
    assert (tmp_path / marker.FILE).read_text() == "{"


# ---- the job writes while the gateway clears --------------------------------------------------------------------------
YES = grant(T + dt.timedelta(minutes=30))


def _answered(tmp_path: Path) -> None:
    marker.write(tmp_path, "LATCH", T)
    marker.note(tmp_path, grant(T - DAY), after=True)


def test_marker_a_stop_written_while_the_old_one_is_removed_is_kept(tmp_path: Path) -> None:
    """The end-of-day job is another process: its stop falls between the gateway's look at the old marker and the
    removal of it."""
    _answered(tmp_path)
    inside, go = threading.Event(), threading.Event()

    def slow(p: Path) -> None:
        inside.set()
        go.wait(5)
        durable_remove(p)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("quantdesk_execution.auto_arm.marker.durable_remove", slow)
        t = threading.Thread(target=marker.clear_if_granted, args=(tmp_path, YES))
        t.start()
        assert inside.wait(5)
        job = threading.Thread(target=marker.write, args=(tmp_path, "AUTO_NIGHT_NOT_CLEAN", T + dt.timedelta(hours=5)))
        job.start()
        time.sleep(0.05)
        go.set()
        job.join(5)
        t.join(5)
    m = marker.read(tmp_path)
    assert m.present and m.code == "AUTO_NIGHT_NOT_CLEAN" and m.ts == T + dt.timedelta(hours=5)


def _held(tmp_path: Path) -> int:
    fd = os.open(tmp_path / marker.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def test_marker_not_locked_is_not_cleared_and_not_looked_at(tmp_path: Path) -> None:
    _answered(tmp_path)
    fd = _held(tmp_path)
    try:
        began = time.monotonic()
        assert marker.clear_if_granted(tmp_path, YES) is False
        with pytest.raises(OSError):
            marker.note(tmp_path, grant(T + 9 * DAY), after=True)
        assert time.monotonic() - began < 4 * marker.LOCK_WAIT_S
    finally:
        os.close(fd)
    assert marker.read(tmp_path).ts == T
    assert marker.clear_if_granted(tmp_path, YES) is True


def test_marker_a_stop_that_gets_no_lock_is_written_all_the_same_and_told_as_not_kept(tmp_path: Path) -> None:
    """Whoever holds the lock may be about to remove the file: the caller must say the stop again."""
    fd = _held(tmp_path)
    try:
        with pytest.raises(OSError):
            marker.write(tmp_path, "KILL", T)
    finally:
        os.close(fd)
    assert marker.read(tmp_path).code == "KILL"
    marker.write(tmp_path, "KILL", T)


def test_marker_the_lock_is_let_go_and_its_file_says_nothing(tmp_path: Path) -> None:
    for i in range(3):
        marker.write(tmp_path, "KILL", T + i * DAY)
    assert (tmp_path / marker.LOCK_FILE).read_bytes() == b""
    os.close(_held(tmp_path))  # free: this would wait for ever


def test_marker_the_last_stops_time_outlives_the_marker(tmp_path: Path) -> None:
    _answered(tmp_path)
    assert marker.clear_if_granted(tmp_path, YES)
    assert marker.known(tmp_path).stop == T
