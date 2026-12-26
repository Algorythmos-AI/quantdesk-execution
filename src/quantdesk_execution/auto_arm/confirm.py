"""Root's confirmation of tonight's automatic arming, as the order service reads it.

Root writes `<ny_date>.confirm.json` into its decisions folder once the api serves tonight's arming as taken, never
at or after 09:59 New York. The folder is mounted read-only here; nothing in this package writes there.

`valid` is true only when today's file reads and holds: the known schema; today's New York date; a `ts` with an
offset that is today in New York, before 09:59 there, not ahead of this clock and not before the arming was issued;
and the `figures_sha256` of the arming that was taken. A file that is missing, unreadable, too large, not an object,
or wrong in any of these is no confirmation. With no folder configured, or no known hash or time for the arming,
nothing confirms.

A limit, by choice: once found valid, a file that is removed refuses entries while it is gone, and put back later in the
day it opens them again (the arming is not let go for it). Only root writes there.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import re
from pathlib import Path
from typing import Final

from quantdesk_core.clock import ET, ClockError, parse_ts

SCHEMA: Final = "quantdesk-infra/arm-confirm@1"
DEADLINE: Final = dt.time(9, 59)  # New York: no valid confirmation by then, and the arming is dropped for the night
MAX_BYTES: Final = 65536
_SHA: Final = re.compile(r"[0-9a-f]{64}", re.ASCII)


def path(folder: Path, day: dt.date) -> Path:
    return folder / f"{day.isoformat()}.confirm.json"


def is_hash(value: object) -> bool:
    """A sha256 as the host writes it: 64 lower-case hex characters."""
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def past_deadline(now: dt.datetime, day: dt.date) -> bool:
    """`now` is at or after 09:59 New York on `day` (or on a later day)."""
    ny = now.astimezone(ET)
    return ny.date() > day or (ny.date() == day and ny.time() >= DEADLINE)


def valid(folder: Path | None, now: dt.datetime, figures_sha256: object, issued_at: object) -> bool:
    """Whether today's confirmation is there and valid for the arming whose figures hash is `figures_sha256` and that
    was issued at `issued_at` (as it was served). Never raises."""
    if folder is None or not is_hash(figures_sha256):
        return False
    today = now.astimezone(ET).date()
    try:
        with path(folder, today).open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return False
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("ny_date") != today.isoformat():
            return False
        ts = parse_ts(doc.get("ts"))  # type: ignore[arg-type]
        if ts < parse_ts(issued_at):  # type: ignore[arg-type]
            return False  # written before there was anything to confirm
    except (OSError, ValueError, TypeError, ClockError, RecursionError):
        return False
    ny = ts.astimezone(ET)
    if ny.date() != today or ny.time() >= DEADLINE or ts > now:
        return False
    given = doc.get("figures_sha256")
    return is_hash(given) and hmac.compare_digest(str(given), str(figures_sha256))
