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
  * a listed code raised while nothing is held (`Gateway.may_hold`) has `MARK` after its key, and is
    silent in the hours. Should it become a danger the same night, it is paged again (`rings_now`) under the plain key,
    which core has not seen: it rings.

So the mark can only ever take a sound away, and a key that is not one of ours rings. The plain key is also what the
host's evening command reads out of core's delivery latches: a marked one it passes over.

Core has no parameter for a channel of ours, so `install` replaces `post` on the two channel objects of
`Alerts.channels`; core delivers every page through them, at once and from the spool. `post` runs on core's threads: it
reads the message and the clock, never the gateway, the broker or a file. A page that may ring goes to core's own
`post`, untouched. A silent one is Pushover's priority -1, or Telegram's own silent form, and its answer is read as
core reads it. Pinned on the real core by tests/unit/test_quiet_pages_core.py; a core the rule does not fit leaves
every page as it was."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final
from zoneinfo import ZoneInfo

from quantdesk_core import pushover, telegram
from quantdesk_core.alerts import Alerts

# The pages that ring in the quiet hours while a trade may be open. Numbers may follow the code (`listed`). A code that
# is not here is sent without sound; tests/unit/test_quiet_pages_codes.py has the list of those, and fails for a code
# of `src` that is on neither.
UNPROTECTED: Final = frozenset(
    {
        "NO_KNOWN_STOP",  # for a minute: whatever the reason
        "NO_STOP_ORDER_UNKNOWN",
        "DATABASE_LOST_NO_STOP",
        "PROTECT_MISSING",
        "UNPROTECTED_NO_ROOM",
        "H1_PROTECTION_TIMEOUT",
        "LATCH_UNPROTECTED",
        "PROTECTED_SHORTFALL",  # some of its lots have no stop
        "STOP_UNDERSIZED",  # the same, while the stop's resize waits; a warning, so on Telegram only
        "STOP_LIMIT_UNFILLED",  # the stop was reached and has not filled
    }
)
NOT_CLOSED: Final = frozenset(
    {
        "SELL_REFUSED_REPEATEDLY",
        "FLATTEN_LADDER_EXHAUSTED",
        "FLATTEN_NOT_FLAT",  # the gateway's own close, five minutes on
        "CLOSE_NOT_KNOWN",  # so it cannot be closed at the session's end
        "EOD_NOT_FLAT",
        "SHORT_POSITION",
        "UNKNOWN_POSITION",
        "SHORT_DELIVERY",
        "PROTECT_FAILED_CLOSING",  # bare while it is closed
        "LATCH_EXIT_NOT_FLAT",
        "LATCH_HELD_PAST_CLOSE",
    }
)
# a job that could not find out whether a trade is open, or whether an option that expires today was dealt with
NOT_KNOWN: Final = frozenset({"EOD_POSITIONS_UNREADABLE", "DNE_SWEEP_FAILED"})
RINGS: Final = UNPROTECTED | NOT_CLOSED | NOT_KNOWN

MARK: Final = "@quiet"  # after `@`, so that core's `resolve` of the plain key ends the marked page too

Post = Callable[[dict[str, Any]], str]  # core's `Channel.post`: sent, retry, refused or blocked

_KEY: Final = re.compile(rf"([a-z0-9_]+):([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})({MARK})?", re.ASCII)  # runtime.page_key
_NOTICE: Final = "qd:channel:"  # core's own word that a channel did not take a page: never a danger itself

_SETTING: Final = re.compile(
    r"((?:[01][0-9]|2[0-3]):[0-5][0-9])-((?:[01][0-9]|2[0-3]):[0-5][0-9]) ([A-Za-z_]+(?:/[A-Za-z0-9_+-]+)+)",
    re.ASCII,
)
LONGEST: Final = dt.timedelta(hours=12)  # more is a start and an end the wrong way round


def listed(code: str) -> bool:
    """On the ringing list, whatever numbers follow: a second outage's (`_2`), a trade's (`_T<n>`), or both."""
    return re.sub(r"(_\d+)?(_T\d+)?$", "", code, count=1) in RINGS


@dataclass(frozen=True)
class QuietHours:
    """From `start` (in) to `end` (out) on the wall clock of `zone`, across midnight when `end` is the earlier."""

    start: dt.time
    end: dt.time
    zone: ZoneInfo

    @classmethod
    def parse(cls, text: str | None) -> QuietHours | None:
        """`HH:MM-HH:MM Area/City`, exactly, and at most `LONGEST` on the clock. Anything else is None: no quiet
        hours. Never raises."""
        m = _SETTING.fullmatch(text) if text else None
        if m is None:
            return None
        try:
            start, end, zone = dt.time.fromisoformat(m[1]), dt.time.fromisoformat(m[2]), ZoneInfo(m[3])
        except Exception:  # noqa: BLE001 — no such zone, or a name that is a folder or a path: no quiet hours
            return None
        span = dt.timedelta(hours=end.hour - start.hour, minutes=end.minute - start.minute) % dt.timedelta(days=1)
        # a start equal to the end is an empty night or a whole day: neither is meant
        return cls(start, end, zone) if dt.timedelta(0) < span <= LONGEST else None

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

    def __init__(self, hours: QuietHours | None, now: Callable[[], dt.datetime], state: str = "not_set") -> None:
        self.hours, self._now = hours, now
        self.state = state  # for the log at the start: `on`, or why not (`unset`, `unreadable`, `not_set`)
        self.may_hold: Callable[[], bool] | None = None
        self.on = False  # both channels carry the rule; until then no key is marked and every page rings
        self._marked: dict[str, bool] = {}  # a listed code last paged with the mark -> whether it made no sound

    @classmethod
    def of(cls, setting: str | None, now: Callable[[], dt.datetime]) -> QuietPages:
        hours = QuietHours.parse(setting)
        return cls(hours, now, "not_set" if hours is not None else "unreadable" if setting else "unset")

    def _in_hours(self) -> bool:
        return self.hours is not None and self.hours.at(self._now())

    def quiet_now(self) -> bool:
        """For the log at the start: do pages off the list go without sound now? Never raises."""
        try:
            return self.on and self._in_hours()
        except Exception:  # noqa: BLE001 — not known: a page rings then
            return False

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

    # ---- the two channels --------------------------------------------------------------------------------------------
    def install(self, alerts: Alerts) -> Alerts:
        """`alerts`, with the rule on both its channels, before a `Pager` starts its threads on them. All or nothing: a core it does
        not fit (other channels, another quiet form) keeps its own `post` everywhere, and every page rings. Never
        raises. With no quiet hours nothing is touched."""
        if self.hours is None:
            return alerts
        done: list[Any] = []
        try:
            if dict(pushover.QUIET) != {"priority": -1}:
                raise ValueError("core's quiet form is another one")
            for ch in alerts.channels:
                rule = {"pushover": self._pushover, "telegram": self._telegram}[ch.name](ch, ch.post)
                vars(ch)["post"] = rule
                done.append(ch)
        except Exception:  # noqa: BLE001 — a page that rings, never a gateway without its pager
            for ch in done:
                vars(ch).pop("post", None)
            return alerts
        self.on, self.state = True, "on"
        return alerts

    def _silent(self, msg: dict[str, Any]) -> bool:
        """May this page go without sound now? Only a key that says so: read from the latch, which core stores as it
        was given (the message's `key` went through the scrubber). A key of another shape, or anything that cannot be
        worked out, rings. A page with no latch is a recovery, which core sends silently itself."""
        try:
            latch = msg.get("latch")
            if not isinstance(latch, str) or int(msg["priority"]) <= telegram.SILENT_AT_OR_BELOW:
                return False
            if not latch.startswith(_NOTICE):
                m = _KEY.fullmatch(latch.rpartition("@")[0])
                if m is None:
                    return False
                dt.date.fromisoformat(m[2])
                if m[3] is None and listed(m[1].upper()):
                    return False
            return self._in_hours()
        except Exception:  # noqa: BLE001 — not known: it rings
            return False

    def _telegram(self, ch: Any, core: Post) -> Post:
        if not callable(core):
            raise TypeError("no post")

        def post(msg: dict[str, Any]) -> str:
            """Core's own `post` with a copy at priority 1, which core sends with `disable_notification`. Core's word
            for that priority comes first, so the page's own is put into the title."""
            if not self._silent(msg):
                return core(msg)
            try:
                word = telegram.LABELS[int(msg["priority"])]
                copy = {**msg, "priority": 1, "title": f"{word}, sent without sound: {msg['title']}"}
            except Exception:  # noqa: BLE001 — no copy could be made: as core sends it
                return core(msg)
            return core(copy)

        return post

    def _pushover(self, ch: Any, core: Post) -> Post:
        url = pushover.url_of(ch.server, pushover.MESSAGES_PATH)
        if not callable(core) or not callable(ch.client.post):
            raise TypeError("no post")

        def post(msg: dict[str, Any]) -> str:
            """Core's request with core's quiet form (priority -1: no sound, no vibration, nothing repeated)."""
            if not self._silent(msg):
                return core(msg)
            try:
                form = pushover.form_of(msg["title"], msg["message"], int(msg["priority"]), pushover.QUIET)
            except Exception:  # noqa: BLE001 — no form could be made: as core sends it
                return core(msg)
            try:
                r = ch.client.post(url, content=form, headers={"content-type": "application/x-www-form-urlencoded"})
                return pushover.classify(r)
            except Exception:  # noqa: BLE001 — it may have gone out: spooled as core does, never sent again to ring
                return "retry"

        return post
