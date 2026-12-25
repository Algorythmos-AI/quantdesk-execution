"""The owner's quiet hours (`QD_QUIET_HOURS`): in them a page makes a sound only for a danger.

A danger is a page of `RINGS` (a trade that has no stop, or that cannot be closed) while a trade may be open. Every
other page is still sent, on the same channels, without sound. Nothing else about a page changes: its priority, its
60 s marker, its spool, its ledger line and its loss are core's and the gateway's as before, so a priority-5 page that
is lost turns entries off whether it would have made a sound or not (W2).

There is no default. With no setting, or one that cannot be read (malformed, a time zone that does not exist), there
are no quiet hours and every page rings.

Whether a page is a danger is decided once, when it is raised, on the thread that raises it (`suffix`), and travels in
the page's key, which core keeps with the page through its spool and a restart:

  * a code off the list keeps the key it always had, and is silent in the hours by its code;
  * a listed code raised while a trade may be open, or while that is not known, keeps the key it always had, and rings;
  * a listed code raised while nothing is held has `MARK` after its key, and is silent in the hours. Should it become a
    danger the same night, it is paged again (`rings_now`) under the plain key, which core has not seen: it rings.

So the mark can only ever take a sound away, and a key that is not one of ours rings. The plain key is also what the
host's evening command reads out of core's delivery latches: a marked one it passes over."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final
from zoneinfo import ZoneInfo

# The pages that ring in the quiet hours while a trade may be open. A page about one trade carries its number after the
# code (`_T<n>`). A code that is raised and is on no list is sent without sound: a new page for a trade that cannot be
# protected or closed belongs here.
UNPROTECTED: Final = frozenset(
    {
        "NO_STOP_ORDER_UNKNOWN",
        "DATABASE_LOST_NO_STOP",
        "PROTECT_MISSING",
        "UNPROTECTED_NO_ROOM",
        "H1_PROTECTION_TIMEOUT",
        "LATCH_UNPROTECTED",
    }
)
NOT_CLOSED: Final = frozenset(
    {
        "SELL_REFUSED_REPEATEDLY",
        "FLATTEN_LADDER_EXHAUSTED",
        "EOD_NOT_FLAT",
        "SHORT_POSITION",
        "UNKNOWN_POSITION",
    }
)
# a job that could not find out whether a trade is open, or whether an option that expires today was dealt with
NOT_KNOWN: Final = frozenset({"EOD_POSITIONS_UNREADABLE", "DNE_SWEEP_FAILED"})
RINGS: Final = UNPROTECTED | NOT_CLOSED | NOT_KNOWN

MARK: Final = "@quiet"  # after `@`, so that core's `resolve` of the plain key ends the marked page too

_SETTING: Final = re.compile(
    r"((?:[01][0-9]|2[0-3]):[0-5][0-9])-((?:[01][0-9]|2[0-3]):[0-5][0-9]) ([A-Za-z][A-Za-z0-9_+/-]*)", re.ASCII
)


def listed(code: str) -> bool:
    return re.sub(r"_T\d+$", "", code) in RINGS


@dataclass(frozen=True)
class QuietHours:
    """From `start` (in) to `end` (out) on the wall clock of `zone`, across midnight when `end` is the earlier."""

    start: dt.time
    end: dt.time
    zone: ZoneInfo

    @classmethod
    def parse(cls, text: str | None) -> QuietHours | None:
        """`HH:MM-HH:MM Area/City`, exactly. Anything else is None: no quiet hours. Never raises."""
        m = _SETTING.fullmatch(text) if text else None
        if m is None:
            return None
        try:
            start, end, zone = dt.time.fromisoformat(m[1]), dt.time.fromisoformat(m[2]), ZoneInfo(m[3])
        except Exception:  # noqa: BLE001 — no such zone, or a name that is a folder or a path: no quiet hours
            return None
        return cls(start, end, zone) if start != end else None  # an empty night, or a whole day: neither is meant

    def at(self, now: dt.datetime) -> bool:
        if now.tzinfo is None:
            raise ValueError("a time without a zone")
        t = now.astimezone(self.zone).time()
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end


class QuietPages:
    """Which pages ring, for one process. `may_hold` is the gateway's own answer to "may a trade be open?"
    (`Gateway.may_hold`), attached once the gateway is built; until then it is not known, and a danger rings."""

    def __init__(self, hours: QuietHours | None, now: Callable[[], dt.datetime]) -> None:
        self.hours, self._now = hours, now
        self.may_hold: Callable[[], bool] | None = None
        self.on = False  # both channels carry the rule; until then no key is marked and every page rings
        self._marked: dict[str, bool] = {}  # a listed code last paged with the mark -> whether it made no sound

    def _in_hours(self) -> bool:
        return self.hours is not None and self.hours.at(self._now())

    def danger(self, code: str) -> bool:
        """The code first: the gateway's trades are read only for a listed one. Memory only, no lock; an answer that
        is not a plain False is not known, which is a danger. Never raises."""
        if not listed(code):
            return False
        try:
            return self.may_hold is None or self.may_hold() is not False
        except Exception:  # noqa: BLE001 — not known whether a trade is open
            return True

    def suffix(self, code: str) -> str:
        """What the page's key ends with: `MARK` for a listed code while nothing is held, nothing otherwise. Never
        raises."""
        if not self.on or not listed(code):
            return ""
        if self.danger(code):
            self._marked.pop(code, None)
            return ""
        try:
            self._marked[code] = self._in_hours()
        except Exception:  # noqa: BLE001 — not known whether it rang
            self._marked[code] = True
        return MARK

    def rings_now(self, code: str) -> bool:
        """A code already paged today must be paged again: it went out marked, it is a danger now, and either it made
        no sound then or these are quiet hours. Once: the page that follows is not marked. Never raises."""
        silent = self._marked.get(code)
        if silent is None or not self.danger(code):
            return False
        try:
            return silent or self._in_hours()
        except Exception:  # noqa: BLE001 — not known whether these are quiet hours
            return True
