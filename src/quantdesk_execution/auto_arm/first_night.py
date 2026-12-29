"""The first automatic night: a one-contract test with one trade at most, and the same limits on every automatic night
after it until the owner takes them off.

`auto-arm-first-night` in the data folder holds `{"state": "pending" | "passed", "ny_date": ..., "ts": ...}`. It is `passed`
only once the end-of-day judgement found a clean automatic night with a trade (`clean.py`); `ny_date` is that night. No
file, a file that cannot be read, and anything that is not exactly `passed` are `pending`: the limit is never lifted by
a doubt. Nor on the first night's own day: the limits hold (`capped`) until the New York day after it, whatever the file
says by then.

A clean first night alone lifts nothing (accepted by the owner on 26 December 2026). The limits, one entry a night (not one
at a time) of one contract, stay until his own file `policy/auto-arm-cap` holds the one word `off` (`lifted`). It is in his
policy folder, which is read-only to this service; nothing here writes it. No file, any other word, a link, no plain file,
a file or a folder that cannot be read: the limits hold. The file is asked when an arming is taken and the answer is kept
in the night's record (`night.Night.capped`), so it counts from the next arming on. Taking the file away holds the limits
at once.

While they hold: quantity 1 at most (`cap`), and one entry a New York day, whoever armed. The gateway asks at every entry
(`Gateway._entry`, `_one_entry_used`), and refuses it as well while a trade is open or the broker shows a position or a
working buy. For the owner's own arming there is no night's record, so the owner's file counts there at once.
The day's entries are counted from the order service's own trade files, so a restart cannot forget one. A trade
file is written before its order is sent, and is kept whatever becomes of the order: an entry that was withdrawn,
never filled or failed at the send is still the night's one. An entry refused before a trade file exists (before
the confirmation, by any guard) is not counted. The count reads file names only (`<intent id>.json`: the engine and
the New York session date are in the id): the gateway's own `execution` trades (a delivery it protects) are not an
engine's entry. A folder that cannot be listed is the limit reached.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from quantdesk_core.clock import ET, to_utc_iso
from quantdesk_core.ids import IdError, parse_intent_id

from quantdesk_execution.risk.latches import durable_write

FILE: Final = "auto-arm-first-night"
PENDING: Final = "pending"
PASSED: Final = "passed"
MAX_QTY: Final = 1
MAX_BYTES: Final = 4096
CAP_FILE: Final = "auto-arm-cap"  # in the owner's policy folder; read here, written by him alone
CAP_OFF: Final = b"off"


def _read(data_dir: Path) -> dict[str, object]:
    try:
        with (data_dir / FILE).open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, RecursionError):
        return {}
    return doc if isinstance(doc, dict) else {}


def state(data_dir: Path) -> str:
    """`passed` only when the file says exactly that; `pending` otherwise. Never raises."""
    return PASSED if _read(data_dir).get("state") == PASSED else PENDING


def pending(data_dir: Path) -> bool:
    """No night has passed yet: tonight is still to be judged. What an entry asks is `capped`."""
    return state(data_dir) != PASSED


def lifted(data_dir: Path) -> bool:
    """The owner's own file takes the limits off: a plain file that can be read, in a folder that can be listed, with the
    one word `off`. Anything else is no. Never raises and never waits (a pipe)."""
    folder = data_dir / "policy"
    try:
        if folder / CAP_FILE not in folder.iterdir():
            return False
        fd = os.open(folder / CAP_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            plain = stat.S_ISREG(os.fstat(fd).st_mode)
            raw = os.read(fd, MAX_BYTES + 1) if plain else b""
        finally:
            os.close(fd)
    except OSError:
        return False
    return len(raw) <= MAX_BYTES and raw.strip() == CAP_OFF


def capped(data_dir: Path, today: dt.date) -> bool:
    """The first night's limits hold on `today`: none has passed, the one that did is not proven to be of an earlier
    day, or the owner has not taken them off (`lifted`). Never raises."""
    doc = _read(data_dir)
    if doc.get("state") != PASSED or not lifted(data_dir):
        return True
    try:
        return dt.date.fromisoformat(str(doc.get("ny_date"))) >= today
    except ValueError:
        return True


def write(data_dir: Path, value: str, now: dt.datetime, night: dt.date | None = None) -> None:
    """Durable. `night`: the New York day it is about (None: the day of `now`). Raises OSError when it could not be
    written (the state then reads as before, or pending)."""
    if value not in (PENDING, PASSED):
        raise ValueError("the first-night state is pending or passed")
    day = night or now.astimezone(ET).date()
    doc = {"state": value, "ny_date": day.isoformat(), "ts": to_utc_iso(now)}
    durable_write(data_dir / FILE, json.dumps(doc, sort_keys=True))


def entries_today(trades_dir: Path, day: dt.date, engines: Iterable[str]) -> int | None:
    """How many of the engines' entries of `day` have a trade file. None when the folder cannot be listed."""
    names = frozenset(engines)
    try:
        if not trades_dir.exists():
            return 0
        files = [p.name for p in trades_dir.iterdir() if p.name.startswith("qd-") and p.name.endswith(".json")]
    except OSError:
        return None
    n = 0
    for name in files:
        try:
            engine, date, _ = parse_intent_id(name.removesuffix(".json"))
        except IdError:
            n += 1  # a trade file that cannot be placed on a day is not proof that the day is unused
            continue
        if date == day and engine in names:
            n += 1
    return n


def one_entry_used(trades_dir: Path, day: dt.date, engines: Iterable[str]) -> bool:
    n = entries_today(trades_dir, day, engines)
    return n is None or n >= 1


def cap(qty: int) -> int:
    return min(qty, MAX_QTY)
