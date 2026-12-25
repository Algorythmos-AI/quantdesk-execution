"""The suspended marker: one file in the data folder that keeps automatic arming off until the owner switches it on
again.

`auto-arm-suspended` holds `{"code": <why>, "ts": <when, UTC>}`. The host reads the same file: there, even empty, is
suspended; unreadable is suspended. So is it here: `read` never raises, and anything but a plain "no such file in a
folder that is there" counts as present.

Written at every stop (`write`). A write that fails raises OSError: the caller must know, because a stop that left
no marker has to be remembered some other way. Every stop counts from its own time: a stop later than the marker that
is there moves its `ts` forward, never back, so a standing yes given between two stops ends nothing. "The first stop
stands" is true of the `code` only (the journal holds the rest). A marker with no readable time stays exactly as it is,
and a write that fails leaves the old file. One stop that lasts is for the caller to know (`chain`): here every call is
a stop. The gateway and the end-of-day job both write it, with no lock between them.

Removed in one case only (`clear_if_granted`): the api's state shows a standing yes (`granted` exactly true) whose
`granted_at` is later than the marker's own `ts`, and the state was read once since the last stop. A marker that is empty, unreadable or has no readable `ts` is
never removed here: it stays until the owner removes the file on the host.

A YES GIVEN BEFORE A STOP NEVER CLEARS IT, WHATEVER ANY CLOCK SAYS. The stop has this host's time and the yes the api's,
so the two are never enough. `auto-arm-yes` remembers, beside the marker, `{"granted_at", "stop", "seen"}`:

    granted_at   the newest yes ever read. It only moves forward, and every stop is dated at or after it
    stop         the last stop's time. It outlives the marker
    seen         the marker's `ts` once the api's state has been read AFTER that stop (`note`); null until then

The yes shown by that first read was there already: the marker is moved up to it, and only a yes later still clears it. In
doubt (the yes was given while the service was down, or could not reach the api) the owner gives it again. A memory that
is missing or cannot be read is a stop nobody has read the api since, so the same happens, however many restarts lie
between: the marker is moved first and the memory written after it.

Two processes write here: the gateway, and the end-of-day job beside it. Every write, look and removal is one step under
one short lock on `auto-arm.lock` (a file of its own, never renamed or removed), so a stop never falls between the look at
an old marker and its removal. Not locked is not cleared and not looked at. A stop is written all the same, and then said
to have failed, so its caller writes it again.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import fcntl
import json
import os
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from quantdesk_core.clock import ClockError, parse_ts, to_utc_iso

from quantdesk_execution.risk.latches import durable_remove, durable_write

FILE: Final = "auto-arm-suspended"
YES_FILE: Final = "auto-arm-yes"
LOCK_FILE: Final = "auto-arm.lock"
LOCK_WAIT_S: Final = 0.5  # what it guards takes milliseconds; a poll never waits longer for it
MAX_BYTES: Final = 4096  # a marker is two short fields: more than this is not one


@dataclass(frozen=True)
class Marker:
    """`present`: suspended. `ts` is None whenever the marker's own time could not be read."""

    present: bool
    code: str | None = None
    ts: dt.datetime | None = None


@dataclass(frozen=True)
class Known:
    """What `auto-arm-yes` remembers; None for what it does not say."""

    granted_at: dt.datetime | None = None
    stop: dt.datetime | None = None
    seen: dt.datetime | None = None


ABSENT: Final = Marker(False)
UNREADABLE: Final = Marker(True)
NOTHING: Final = Known()


@contextlib.contextmanager
def _locked(data_dir: Path) -> Iterator[bool]:
    """The one lock of the marker and its memory. False when it was not to be had in `LOCK_WAIT_S`."""
    try:
        fd = os.open(data_dir / LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        yield False
        return
    try:
        yield _flock(fd)
    finally:
        os.close(fd)  # and that lets it go


def _flock(fd: int) -> bool:
    end = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= end:
                return False
        time.sleep(0.01)


def _not_locked() -> OSError:
    return OSError(errno.EWOULDBLOCK, f"{LOCK_FILE} is held")


def read(data_dir: Path) -> Marker:
    """The marker as it is on the disk. Never raises: what cannot be read is there."""
    p = data_dir / FILE
    try:
        os.lstat(p)
    except FileNotFoundError:
        try:
            listed = data_dir.is_dir() and os.access(data_dir, os.R_OK | os.X_OK)
        except OSError:
            listed = False
        return ABSENT if listed else UNREADABLE  # no folder, or one that cannot be searched, proves nothing
    except OSError:
        return UNREADABLE
    try:
        with p.open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
        if not isinstance(doc, dict) or not isinstance(doc.get("code"), str):
            return UNREADABLE
        return Marker(True, doc["code"], parse_ts(doc["ts"]))
    except (OSError, ValueError, KeyError, TypeError, ClockError, RecursionError):
        return UNREADABLE


def known(data_dir: Path) -> Known:
    """The memory as it is on the disk. Never raises: one that is missing or cannot be read says nothing."""
    try:
        with (data_dir / YES_FILE).open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else {}
        got = [None if doc[k] is None else parse_ts(doc[k]) for k in ("granted_at", "stop", "seen")]
    except (OSError, ValueError, KeyError, TypeError, ClockError, RecursionError):
        return NOTHING
    return Known(*got)


def _remember(data_dir: Path, k: Known) -> None:
    doc = {n: None if t is None else to_utc_iso(t) for n, t in vars(k).items()}
    durable_write(data_dir / YES_FILE, json.dumps(doc, sort_keys=True))


def _put(data_dir: Path, code: str, ts: dt.datetime) -> None:
    durable_write(data_dir / FILE, json.dumps({"code": code, "ts": to_utc_iso(ts)}, sort_keys=True))


def write(data_dir: Path, code: str, now: dt.datetime) -> None:
    """Suspend, durably, from `now`, and not earlier than the newest yes ever read. Raises OSError when that could not be
    written, the memory of it included, or was written without the lock. A marker already there keeps its code and takes
    the later time; with no readable time it stays as it is."""
    to_utc_iso(now)  # a time with no zone is refused before anything is written
    with _locked(data_dir) as held:
        if _write(data_dir, code, now) and not held:
            raise _not_locked()  # the holder may be about to remove what was just written


def _write(data_dir: Path, code: str, now: dt.datetime) -> bool:
    """False: the marker there has no readable time, so nothing ever removes it and nothing was written."""
    m, k = read(data_dir), known(data_dir)
    at = now if k.granted_at is None else max(now, k.granted_at)
    if m.present and _exists(data_dir / FILE):
        if m.code is None or m.ts is None:
            return False
        code, at = m.code, max(at, m.ts)
    if at != m.ts:
        _put(data_dir, code, at)
    _remember(data_dir, Known(k.granted_at, at, None))
    return True


def note(data_dir: Path, auto: object, *, after: bool) -> None:
    """The api's state was read. `after`: it was read after the marker now on the disk was written, so what it shows is
    what stood when the stop came, or a moment later: the marker is moved up to that yes. A state that does not say
    clearly whether there is a yes, and since when, is no read. Raises OSError when it could not be written: nothing is
    cleared then, and the next read does it again."""
    if not isinstance(auto, Mapping) or not isinstance(auto.get("granted"), bool):
        return
    at = granted_at(auto)
    if at is None and (auto["granted"] or auto.get("granted_at") is not None):
        return
    with _locked(data_dir) as held:
        if not held:
            raise _not_locked()
        _note(data_dir, at, after=after)


def _note(data_dir: Path, at: dt.datetime | None, *, after: bool) -> None:
    m, k = read(data_dir), known(data_dir)
    yes = max((t for t in (at, k.granted_at) if t is not None), default=None)
    new = Known(yes, k.stop, k.seen)
    if after and m.code is not None and m.ts is not None and k.seen != m.ts:
        ts = m.ts if yes is None else max(m.ts, yes)
        if ts != m.ts:
            _put(data_dir, m.code, ts)
        new = Known(yes, ts, ts)
    if new != k:
        _remember(data_dir, new)


def _exists(p: Path) -> bool:
    try:
        os.lstat(p)
    except OSError:
        return False
    return True


def granted_at(auto: object) -> dt.datetime | None:
    """The time of the yes in the api's `auto` object; None when there is none that can be read."""
    try:
        return parse_ts(auto.get("granted_at")) if isinstance(auto, Mapping) else None  # type: ignore[arg-type]
    except (ClockError, TypeError, ValueError):
        return None


def _later_grant(auto: object, than: dt.datetime) -> bool:
    if not isinstance(auto, Mapping) or auto.get("granted") is not True:
        return False
    at = granted_at(auto)
    return at is not None and at > than


def answered(m: Marker, auto: object) -> bool:
    """The owner has switched it on again since `m`: the api shows a standing yes later than the marker's own time."""
    return m.present and m.ts is not None and _later_grant(auto, m.ts)


def clearable(data_dir: Path, auto: object) -> bool:
    """`auto` ends the marker that is on the disk: the api's state was read since the last stop, and shows a standing yes
    later than all of it."""
    m = read(data_dir)
    return answered(m, auto) and known(data_dir).seen == m.ts


def clear_if_granted(data_dir: Path, auto: object) -> bool:
    """Remove the marker when `auto` (the api's `auto` object) shows a standing yes granted after it (`clearable`). True
    only when it was removed. Never raises: a removal that fails leaves it suspended."""
    if not clearable(data_dir, auto):
        return False  # the usual poll takes no lock
    with _locked(data_dir) as held:
        if not held or not clearable(data_dir, auto):
            return False
        try:
            durable_remove(data_dir / FILE)
        except OSError:
            return False
        return not read(data_dir).present
