"""What the suspended marker says, told to the api: one signed `POST /ingest/auto_suspended`, so the owner can see
whether automatic arming is on or suspended, since when and why.

A REPORT, NEVER A CONTROL. The marker file is the control and nothing here can change it, disarm, page or stop an
entry. A send that fails is one log line when the failing starts and one when it ends.

It is sent at the first poll of a process, at the poll that finds the marker says something else than was last sent,
and `EVERY_S` after the last send. A marker that cannot be read is told as suspended, with the code
`AUTO_MARK_UNREADABLE`; a stop whose marker is still owed to the disk is told as suspended with that stop's code and time.

THE BOUND. The send runs on a daemon thread of its own, one at a time, and `Reporter.step` never waits for it: what a
poll spends here is one small file read and the start of a thread, never the network. A send that has not come back
when the next one is due is left behind (its answer is not read any more) and counts as failed.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from quantdesk_core.clock import to_utc_iso

from quantdesk_execution.auto_arm.marker import Marker

SCHEMA: Final = "quantdesk/auto_suspended@1"  # the api's own schema for this report
UNREADABLE: Final = "AUTO_MARK_UNREADABLE"
EVERY_S: Final = 60.0
THREAD: Final = "auto-suspended-report"
MAX_CODE: Final = 64


@dataclass(frozen=True)
class View:
    """What the api is told: suspended or not, why, and since when (ISO-8601 with an offset)."""

    suspended: bool
    reason_code: str | None = None
    since: str | None = None


def _word(code: str | None) -> str:
    """The marker's code as one short upper-case word: it is free text in a file. Nothing usable: UNREADABLE."""
    word = re.sub(r"[^A-Z0-9_]+", "_", (code or "").upper())[:MAX_CODE]
    return word if re.search(r"[A-Z0-9]", word) else UNREADABLE


def view(m: Marker, owed: tuple[str, dt.datetime] | None = None) -> View:
    """The marker as it is on the disk (`marker.read`), else the stop whose marker could not be written yet."""
    if m.present:
        return View(True, _word(m.code), to_utc_iso(m.ts) if m.ts is not None else None)
    if owed is not None:
        return View(True, _word(owed[0]), to_utc_iso(owed[1]))
    return View(False)


def doc(account_ref: str, v: View, now: dt.datetime) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "account_ref": account_ref,
        "suspended": v.suspended,
        "reason_code": v.reason_code,
        "since": v.since,
        "ts": to_utc_iso(now),
    }


def _read(answer: object) -> tuple[int | None, list[str]]:
    """(http status, the api's codes) of `(status or None, codes)`; anything else is no status and no codes."""
    if not isinstance(answer, tuple) or len(answer) != 2:
        return None, []
    status, codes = answer
    return (
        status if isinstance(status, int) and not isinstance(status, bool) else None,
        [c for c in codes if isinstance(c, str)][:16] if isinstance(codes, tuple | list) else [],
    )


def delivered(answer: object) -> bool:
    """The api holds the report: a 200, and nothing else."""
    return _read(answer)[0] == 200


class Send:
    """One send and its answer. Each has its own, so the late answer of one left behind is never read as another's."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.answer: object = None


def _thread(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name=THREAD, daemon=True).start()


class Reporter:
    def __init__(
        self,
        account_ref: str,
        send: Callable[[Mapping[str, Any]], object],
        now: Callable[[], dt.datetime],
        log: Callable[..., object],
        *,
        spawn: Callable[[Callable[[], None]], None] = _thread,
    ) -> None:
        self.account_ref, self.send, self.now, self.log, self.spawn = account_ref, send, now, log, spawn
        self._sent: View | None = None  # what the last send said, whatever became of it
        self._at: dt.datetime | None = None  # when it left
        self._flying: Send | None = None
        self._failed = 0  # sends failed in a row

    def step(self, v: View) -> None:
        """Once a poll. Never raises and never waits for the api."""
        with contextlib.suppress(Exception):
            self._step(v)

    def _step(self, v: View) -> None:
        self._collect()
        now = self.now()
        due = self._at is None or not 0 <= (now - self._at).total_seconds() < EVERY_S
        if self._flying is not None:
            if not due:
                return  # one at a time: a change meanwhile is sent at the first poll after the answer
            self._flying = None  # never answered: left behind
            self._note(None)
        if not due and v == self._sent:
            return
        body = doc(self.account_ref, v, now)
        s = Send()

        def run() -> None:
            try:
                s.answer = self.send(body)
            except Exception:  # noqa: BLE001 — an api that cannot be reached is a failed send
                s.answer = None
            finally:
                s.done.set()

        self._sent, self._at, self._flying = v, now, s
        try:
            self.spawn(run)
        except Exception:  # noqa: BLE001 — no thread to be had: a failed send, tried again when the next is due
            s.done.set()
        self._collect()

    def _collect(self) -> None:
        s = self._flying
        if s is not None and s.done.is_set():
            self._flying = None
            self._note(s.answer)

    def _note(self, answer: object) -> None:
        """One line when the failing starts, one when it ends. A log that raises stops nothing."""
        with contextlib.suppress(Exception):
            if not delivered(answer):
                self._failed += 1
                if self._failed == 1:
                    status, codes = _read(answer)
                    self.log("auto_suspended_report_failed", status=status, codes=codes)
            elif self._failed:
                failed, self._failed = self._failed, 0
                self.log("auto_suspended_report_recovered", failed=failed)
