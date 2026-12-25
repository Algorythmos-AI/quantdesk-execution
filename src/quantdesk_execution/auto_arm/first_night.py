"""The first automatic night: a one-contract test with one trade at most.

`auto-arm-first-night` in the data folder holds `{"state": "pending" | "passed", "ny_date": ..., "ts": ...}`. It is `passed`
only once the end-of-day judgement found a clean automatic night with a trade (`clean.py`); `ny_date` is that night. No
file, a file that cannot be read, and anything that is not exactly `passed` are `pending`: the limit is never lifted by
a doubt. Nor on the first night's own day: the limits hold (`capped`) until the New York day after it, whatever the file
says by then.

While they hold and the arming is the automatic one: quantity 1 at most (`cap`), and one entry for the day.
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


def capped(data_dir: Path, today: dt.date) -> bool:
    """The first night's limits hold on `today`: none has passed, or the one that did is not proven to be of an
    earlier day. Never raises."""
    doc = _read(data_dir)
    if doc.get("state") != PASSED:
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
