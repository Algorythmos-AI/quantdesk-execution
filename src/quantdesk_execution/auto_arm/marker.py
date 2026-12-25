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
`granted_at` is later than the marker's own `ts`. A marker that is empty, unreadable or has no readable `ts` is
never removed here: it stays until the owner removes the file on the host.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from quantdesk_core.clock import ClockError, parse_ts, to_utc_iso

from quantdesk_execution.risk.latches import durable_remove, durable_write

FILE: Final = "auto-arm-suspended"
MAX_BYTES: Final = 4096  # a marker is two short fields: more than this is not one


@dataclass(frozen=True)
class Marker:
    """`present`: suspended. `ts` is None whenever the marker's own time could not be read."""

    present: bool
    code: str | None = None
    ts: dt.datetime | None = None


ABSENT: Final = Marker(False)
UNREADABLE: Final = Marker(True)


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


def write(data_dir: Path, code: str, now: dt.datetime) -> None:
    """Suspend, durably, from `now`. Raises OSError when the marker could not be written. One already there keeps its
    code and takes the later time; with no readable time it stays as it is."""
    ts = to_utc_iso(now)
    m = read(data_dir)
    if m.present and _exists(data_dir / FILE):
        if m.code is None or m.ts is None or m.ts >= now:
            return
        code = m.code
    durable_write(data_dir / FILE, json.dumps({"code": code, "ts": ts}, sort_keys=True))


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


def clear_if_granted(data_dir: Path, auto: object) -> bool:
    """Remove the marker when `auto` (the api's `auto` object) shows a standing yes granted after the marker's own
    time. True only when it was removed. Never raises: a removal that fails leaves it suspended."""
    if not answered(read(data_dir), auto):
        return False
    try:
        durable_remove(data_dir / FILE)
    except OSError:
        return False
    return not read(data_dir).present
