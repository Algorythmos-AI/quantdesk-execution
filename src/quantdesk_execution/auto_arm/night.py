"""The night's record: one file in the data folder that says what became of tonight's automatic arming.

`auto-arm-night` holds `{ny_date, status, issued_at, figures_sha256, confirmed, codes, until, untold, suspended, seen_out,
owner_disarmed, capped, ts}`. It is written as `judging` BEFORE anything about the arming is judged, so the night's one try is on the disk whatever happens next: a
refusal, a crash or a restart cannot get a second one. Then:

    taken     the arming was accepted and is in force
    refused   the take was refused (`codes` says why)
    dropped   let go for the night, with no stop: no valid confirmation by the deadline, or the api never took note
              of the take (`codes` says which)
    ended     it was in force and is not any more (its window ended, a disarm, or a restart found it in force)

`judging` and `taken` are "in force" to whoever starts next: a process that finds either did not see the arming end.
A record that cannot be read is `unreadable`, and counts as in force too.

`untold` true: the arming was refused or let go and the api has not answered that yet. It is told again, also by the
next process, until it answers or `until` (the session's close) has come.

`suspended` true: a stop was written while this was the night's record (`marker.write` keeps it here, from any process). It
is never taken back: a new yes, the owner's `rm` of the marker and every later write of the same night leave it. A record
that could not be read when it was written over counts as suspended.

`seen_out` true: the api was seen to serve the arming up to its own end (`chain.heard`). False, or not there: nobody knows
whether the owner disarmed before it.

`owner_disarmed` true: the api ended the arming before its time: the owner's disarm or his kill. After a kill the marker
says `KILL`; he set it himself, so there is no disarm page and no `disarm` row for it. Written at the poll that saw it and
never taken back: every later write of the same night leaves it, as with `suspended`. It is kept here and not in the
journal, whose `disarm` rows are this service's own.

`capped` false: the owner's file had taken the cap (one entry a night, one contract) off when this arming was taken (`first_night.lifted`).
Anything else, or not there: they hold for this night. Every write is under the lock of `lock`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from quantdesk_core.clock import to_utc_iso

from quantdesk_execution.auto_arm.lock import locked, not_locked
from quantdesk_execution.risk.latches import durable_write

FILE: Final = "auto-arm-night"
JUDGING: Final = "judging"
TAKEN: Final = "taken"
REFUSED: Final = "refused"
DROPPED: Final = "dropped"
ENDED: Final = "ended"
UNREADABLE: Final = "unreadable"
STATUSES: Final = (JUDGING, TAKEN, REFUSED, DROPPED, ENDED)
MAX_BYTES: Final = 16384
_DATE: Final = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


@dataclass(frozen=True)
class Night:
    """`status` None: no record at all."""

    status: str | None
    ny_date: str | None = None
    issued_at: str | None = None
    figures_sha256: str | None = None
    confirmed: bool = False
    codes: tuple[str, ...] = ()
    until: str | None = None  # the session's close, as an ISO-8601 time
    untold: bool = False
    suspended: bool = False  # a stop came while this was the night's record, whatever ended it later
    seen_out: bool = False  # the api served the arming up to its own end
    owner_disarmed: bool = False  # the api ended it before that: the owner's disarm or his kill
    capped: bool = True  # one entry a night, one contract, as asked when the arming was taken (`first_night.capped`)

    @property
    def in_force(self) -> bool:
        return self.status in (JUDGING, TAKEN, UNREADABLE)

    def used(self, today: str) -> bool:
        """The try of `today` (ISO date) is gone: the record is of that day, or of a later one. A later one was written
        on a clock that was ahead, over whatever today's said."""
        return self.ny_date is not None and self.ny_date >= today

    def to(self, status: str, **changes: object) -> Night:
        return replace(self, status=status, **changes)  # type: ignore[arg-type]


NONE: Final = Night(None)
BAD: Final = Night(UNREADABLE)


def read(data_dir: Path) -> Night:
    """The record on the disk. Never raises: what cannot be read is `unreadable`."""
    p = data_dir / FILE
    try:
        os.lstat(p)
    except FileNotFoundError:
        try:
            listed = data_dir.is_dir() and os.access(data_dir, os.R_OK | os.X_OK)
        except OSError:
            listed = False
        return NONE if listed else BAD
    except OSError:
        return BAD
    try:
        with p.open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, RecursionError):
        return BAD
    if not isinstance(doc, dict):
        return BAD
    day, status, codes = doc.get("ny_date"), doc.get("status"), doc.get("codes", [])
    issued, sha, until = doc.get("issued_at"), doc.get("figures_sha256"), doc.get("until")
    ok = (
        isinstance(day, str)
        and _DATE.fullmatch(day) is not None
        and status in STATUSES
        and isinstance(codes, list)
        and all(isinstance(c, str) for c in codes)
        and isinstance(issued, str | None)
        and isinstance(sha, str | None)
        and isinstance(until, str | None)
    )
    if not ok:
        return BAD
    untold = doc.get("untold") is True
    suspended = doc.get("suspended", False) is not False
    return Night(
        str(status), day, issued, sha, doc.get("confirmed") is True, tuple(codes), until, untold, suspended,
        doc.get("seen_out") is True, doc.get("owner_disarmed", False) is not False,
        doc.get("capped", True) is not False,
    )  # fmt: skip


def write(data_dir: Path, night: Night, now: dt.datetime) -> None:
    """Durable. Raises OSError when it could not be written, or not under the lock. A stop kept with the same night's
    record on the disk stays (`suspended`), and so does the owner's disarm."""
    with locked(data_dir) as held:
        if not held:
            raise not_locked()
        old = read(data_dir)
        same = (old.ny_date, old.issued_at) == (night.ny_date, night.issued_at)
        if old.status == UNREADABLE or (same and old.suspended):
            night = replace(night, suspended=True)
        if same and old.owner_disarmed:
            night = replace(night, owner_disarmed=True)
        _put(data_dir, night, now)


def keep_suspended(data_dir: Path, now: dt.datetime) -> None:
    """A stop came: keep that with the record of a night whose arming was in force. For the holder of the lock
    (`marker.write`). Raises OSError when it could not be written."""
    n = read(data_dir)
    if n.status in (JUDGING, TAKEN, ENDED) and not n.suspended:
        _put(data_dir, replace(n, suspended=True), now)


def _put(data_dir: Path, night: Night, now: dt.datetime) -> None:
    doc = {
        "ny_date": night.ny_date,
        "status": night.status,
        "issued_at": night.issued_at,
        "figures_sha256": night.figures_sha256,
        "confirmed": night.confirmed,
        "codes": list(night.codes),
        "until": night.until,
        "untold": night.untold,
        "suspended": night.suspended,
        "seen_out": night.seen_out,
        "owner_disarmed": night.owner_disarmed,
        "capped": night.capped,
        "ts": to_utc_iso(now),
    }
    durable_write(data_dir / FILE, json.dumps(doc, sort_keys=True))
