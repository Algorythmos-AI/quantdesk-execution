"""The gateway's own disarm, told to the api (`POST /ingest/disarm`) until the api answers.

The api shows the desk armed until it hears of a disarm, and refuses the owner's own arming meanwhile. So a report with
no answer is sent again after 5, 10 and 30 s and then every 60 s, always the same document with its first `ts`: the api
takes a second identical one as the same report and writes nothing. It ends when

- the api answers: a 200, or a 4xx (paged once, `DISARM_REPORT_REFUSED`; not a 408, 425 or 429, and not
  `AHEAD_OF_CLOCK`, which passes with time). A 401 or a 403 is paged the same but ends nothing: it speaks about the
  sender (signature, clock, key, scope), not about the report, which goes again every 60 s;
- the disarm's New York day is over;
- the api serves another arming than the one it served at the disarm. The api ends whatever arming it holds at any
  disarm it hears for the first time, so a late report would end that later one.

So a report leaves only in a poll that has itself read which arming the api serves (`step`'s `read`). A poll whose read
failed sends nothing: what it does not know may be the owner's newer arming. No two clocks are ever compared. Of which
arming a disarm is:

- one made in a poll before that poll's own good read (`early`: the clock is read before the arming) is of the arming
  that read shows, whatever this service has journalled. The gateway does not take that arming as armed (`_hold_over`);
- any other is of the arming that the last good read showed. Before this process's first good read (`UNKNOWN`) it is of
  the arming this service has journalled as its own, and of no other. With nothing journalled it is of none that this
  service knows, and the report is dropped. So is that of a poll whose own read failed or never came, or showed none.

What stays is a report that was on its way when the owner armed again: the api may hear it after his arming and end that
one.

What is owed is in `disarm-reports.json` before it leaves, so the next process goes on with it. Only the process that
polls reads or writes that file: a scheduled job beside the gateway sends its own disarm once, at once (`send_now`), and
leaves the file alone.

`step` is the poll's one api call when it makes one (the gateway then makes no other), after the protective work. It
leaves on a thread of its own and no poll waits for it; its answer counts from a later poll, and one that is not back
after 10 s is left behind. In the process that polls a disarm made outside a poll is owed to the next one: it stands in
front of nothing, least of all the sell that found the fault."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from quantdesk_core.clock import ET, ClockError, parse_ts

from quantdesk_execution.auto_arm import take
from quantdesk_execution.auto_arm.suspended import Send
from quantdesk_execution.risk.latches import durable_write

FILE: Final = "disarm-reports.json"
THREAD: Final = "disarm-report"
WAITS_S: Final = (5.0, 10.0, 30.0, 60.0)
LEFT_S: Final = 10.0
AHEAD: Final = "AHEAD_OF_CLOCK"
SENDER: Final = frozenset({401, 403})  # the api does not accept who sends: nothing is said of the report
UNKNOWN: Final = "?"  # this process had not read which arming the api served at the disarm


@dataclass
class _Owed:
    doc: dict[str, Any]
    arm: str | None  # `arm_id` of the arming the api served at the disarm; None: it served none
    at: dt.datetime | None = None
    sent: int = 0
    early: bool = False  # made in the poll now on its way, which has not read the arming yet; never on the disk

    def due(self, now: dt.datetime) -> bool:
        if self.at is None:
            return True
        return not 0 <= (now - self.at).total_seconds() < WAITS_S[min(self.sent, len(WAITS_S)) - 1]

    def today(self, now: dt.datetime) -> bool:
        return parse_ts(self.doc["ts"]).astimezone(ET).date() == now.astimezone(ET).date()


def arm_id(raw: str | None) -> str | None:
    return None if raw is None else hashlib.sha256(raw.encode()).hexdigest()


def send_thread(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name=THREAD, daemon=True).start()


def answer(got: object) -> str:
    """`take.answer`, with a plain True for a 200 and `AHEAD_OF_CLOCK` as no answer yet."""
    if got is True:
        return take.NOTED
    how = take.answer(got)
    if how == take.REFUSED_BY_API and isinstance(got, tuple) and AHEAD in got[1]:
        return take.NOT_KNOWN
    return how


class DisarmReports:
    def __init__(
        self,
        data_dir: Path,
        send: Callable[[Mapping[str, Any]], object],
        now: Callable[[], dt.datetime],
        page_once: Callable[[str], object],
        spawn: Callable[[Callable[[], None]], None] = send_thread,
        *,
        polls: bool = True,
    ) -> None:
        self.path, self.send, self.now, self.page_once, self.spawn = data_dir / FILE, send, now, page_once, spawn
        self._owed: list[_Owed] = []
        self._served: str | None = UNKNOWN
        self.polls = polls  # this process polls, so the file is its own; False: a scheduled job
        self._keeps = False  # and it has taken over what the last process owed
        self._flying: tuple[_Owed, Send] | None = None

    # ---- what is owed ------------------------------------------------------------------------------------------
    def restore(self) -> None:
        """Once, at this process's first poll or first disarm: take over what the last process still owed."""
        if self._keeps or not self.polls:
            return
        self._keeps = True
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = '{"reports": []}'
        except (OSError, ValueError):
            text = ""
        try:
            rows = [_Owed(dict(x["doc"]), x["arm"]) for x in json.loads(text)["reports"]]
            for o in rows:
                parse_ts(o.doc["ts"])
            self._owed = rows
        except (ValueError, KeyError, TypeError, RecursionError, ClockError):
            self.page_once("DISARM_REPORT_FAILED")  # the api may show an arming that nobody holds

    def served(self, raw: str | None, own: str | None) -> None:
        """The arming the api serves now, as this poll read it. `own`: the last arming this service journalled, as it
        stands before this poll takes one."""
        now_served = self._served = arm_id(raw)
        moved = False
        for o in self._owed:
            if o.early and raw is not None:
                o.arm, moved = now_served, True
            elif own is not None and o.arm == UNKNOWN:
                o.arm = arm_id(own)
            o.early = False
        if moved:
            self._save()  # the next process tells it over that arming and no other
        self._replace([o for o in self._owed if o.arm != UNKNOWN and now_served in (None, o.arm)])

    def owe(self, rec: Mapping[str, Any], *, early: bool = False) -> None:
        self.restore()
        self._owed.append(_Owed(dict(rec), self._served, early=early))
        self._save()

    def _replace(self, owed: list[_Owed]) -> None:
        if len(owed) != len(self._owed):
            self._owed = owed
            self._save()

    def _save(self) -> None:
        if not self._keeps:
            return
        try:
            durable_write(
                self.path, json.dumps({"reports": [{"doc": o.doc, "arm": o.arm} for o in self._owed]}, sort_keys=True)
            )
        except OSError:
            self.page_once("DISARM_FILE_UNWRITABLE")

    # ---- the sends ---------------------------------------------------------------------------------------------
    def send_now(self) -> None:
        """A scheduled job's: the newest one, at once, and its answer."""
        o = self._owed[-1]
        o.at, o.sent = self.now(), o.sent + 1
        try:
            got = self.send(dict(o.doc))
        except Exception:  # noqa: BLE001 — an api that cannot be reached is told again at a later poll
            got = None
        self._answered(o, got)

    def step(self, *, read: bool) -> bool:
        """Once a poll. True when a report left: the poll makes no other api call. `read`: this very poll has read which
        arming the api serves, and `served` was told; without it nothing leaves, and one that is due is paged as one with
        no answer."""
        for x in self._owed:
            x.early = False  # this poll's read did not come
        self._collect()
        now = self.now()
        self._replace([o for o in self._owed if o.today(now)])
        o = next((o for o in self._owed if o.due(now)), None) if self._flying is None else None
        if o is None:
            return False
        if not read:
            self.page_once("DISARM_REPORT_FAILED")
            return False
        o.at, o.sent = now, o.sent + 1
        self._owed.sort(key=lambda x: x is o)  # the others first, next time
        s, call, doc = Send(), self.send, dict(o.doc)

        def run() -> None:
            try:
                s.answer = call(doc)
            except Exception:  # noqa: BLE001 — as above
                s.answer = None
            finally:
                s.done.set()

        self._flying = o, s
        try:
            self.spawn(run)
        except Exception:  # noqa: BLE001 — no thread to be had: no answer
            s.done.set()
        return True

    def _collect(self) -> None:
        if self._flying is None:
            return
        o, s = self._flying
        back = s.done.is_set()
        if not back and o.at is not None and 0 <= (self.now() - o.at).total_seconds() < LEFT_S:
            return
        self._flying = None
        if any(x is o for x in self._owed):
            self._answered(o, s.answer if back else None)

    def _answered(self, o: _Owed, got: object) -> None:
        how = answer(got)
        if how == take.NOT_KNOWN:
            self.page_once("DISARM_REPORT_FAILED")  # the api shows armed until it hears; the gateway is not
            return
        if how == take.REFUSED_BY_API:
            with contextlib.suppress(Exception):
                self.page_once("DISARM_REPORT_REFUSED")
            if isinstance(got, tuple) and got[0] in SENDER:
                o.sent = len(WAITS_S)  # kept, at the longest wait from now on
                return
        self._replace([x for x in self._owed if x is not o])
