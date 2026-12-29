"""What the gateway holds for automatic arming: one object, and every hook in the gateway is one call on it.

    started()                      once, when the serving process holds its lock, before the first poll
    judge(raw, rec, env, pre_arm)  an automatic record was read: the codes that refuse it ([] takes it), or None
                                   when this record was judged before, or is not judged yet: the next poll asks again
    heard(arming, asked, served)   every read of the api, with the automatic arming held. The api ended it before its time:
                                   the owner disarmed at the console, and the night's record keeps that
    settle(codes)                  what became of the take ([]: in force); the api is told at the poll's end
    step(arming)                   every poll: stops seen from outside the gateway (a kill, a latch), the marker's
                                   repair and its clearing, the confirmation and its deadline. Returns KILL,
                                   KILL_UNREADABLE or DROP when the gateway must act on the arming it holds. Last, the api is told what
                                   the marker says (`suspended`), on a thread of its own
    suspend(code)                  every disarm: the suspended marker
    entry_codes(arming)            before an entry is accepted: the confirm lock, the kill folder as it is now, and
                                   one entry a night: the first, and every later one until the owner lifts it (the
                                   gateway holds the same limit for every arming, also with no chain)
    cap_qty(arming, qty)           the one contract of the same nights

The rules, in one place:

- A start is no refusal: before this process's first reconcile, or while the old process's lease can still run, or when
  the arming is issued up to 5 s ahead of this clock, and with nothing else against it, it is not judged yet and
  nothing is written. That ends at 09:59 New York, when nothing is taken any more.
- An automatic arming is judged ONCE. The night's record is written before anything is judged, so a refusal (also
  after one failed read), a crash and a restart are all final for the night. It is never restored after a restart:
  a process that starts and finds the night's record still in force writes the suspended marker.
- It is never taken while suspended: the marker is there, cannot be read, or is owed (a stop whose marker could not
  be written is kept in memory, paged, and written again at every poll).
- The night's record never says it is over while a stop is owed: first the marker, then the night.
- Every stop counts from its own time: the marker keeps the first stop's code and the last stop's time, on the disk and
  while it is owed. One stop that lasts is one stop, written when it begins and not at every poll: a kill until its
  folder changes, a latch while it is in force, a reconcile block while it is there, a disarm reported again at the
  next poll. Clearing a kill changes its folder and is a stop of that moment. A new process knows none of this: what is
  in force at its first poll is a stop of that time.
- It is held against the standing yes itself: `granted` is exactly true, and no figure of the arming is larger than the
  figure the yes was given for (`grant_figures`; missing or unreadable is larger).
- A yes given before a stop never ends it, whatever any clock says (`marker`): a stop is never dated before the newest yes
  ever read, on the disk too, and the yes shown by the first read of the api after a stop is taken as older than it.
- A kill folder that changed after the newest yes on file is a kill nobody here saw, also at a start: the service was
  down, or stopped between the change and its next poll. It suspends then, as the api's own rule does for that yes.
- The marker is removed only when the api's state shows a standing yes granted after the marker's own time and after that
  first read, and never while a kill or a latch is in force.
- An arming issued before the newest yes, or before the last stop, is refused, also when the marker is gone by then: it
  was made for a state of things that is over.
- Until root's confirmation for tonight is valid, every entry is refused. With none seen by 09:59 New York, by this
  clock and not by the time in the file, the arming is dropped for the night: no marker, no disarm.
- No api call of this chain stands in front of a poll's protective work, or is made by a judgement: `step` starts one at
  most, the last thing in the poll, a report or else a look at the state, never both.
- A report leaves on a daemon thread of its own, one at a time, and no poll waits for it. The thread touches its own
  `Send` and nothing else, never the gateway's lock; what the answer means is decided by the poll that picks it up, before
  that poll's work. One not back in `LEFT_S` is left behind, its late answer is never read, and it counts as no answer.
- Every arming refused or let go is told to the api with the reason (`arm_taken`, `taken: false`) until it answers 200 or
  a 4xx, up to the session's close, and by the next process too: again after 5, 10 and 30 s, then every 60 s. A take is
  told until 09:59 only.
- The owner's own arming is exempt from all of it. A stop under the owner's arming still writes the marker.
- No stop here needs a disarm reason of its own. The marker's `code` is this service's free text: the journalled
  disarm's reason, the latch's kind, `KILL` or `KILL_UNREADABLE`. Dropping an unconfirmed arming is not a disarm.
- A kill that is set, or was set and cleared between two polls, is the owner's act (`OWNER`). A kill folder that cannot
  be read stops just the same, but as a fault (`CONTRACT_MISMATCH`), and so does a change found while it was unread.

Nothing here raises into the gateway: a file that cannot be read or written always lands on the refusing side.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from quantdesk_core.clock import ET
from quantdesk_core.safety import ArmingRecord

from quantdesk_execution.auto_arm import confirm, first_night, marker, night, suspended, take
from quantdesk_execution.reconcile import eod

KILL: Final = "kill"  # the owner's kill while an automatic arming is in force: the gateway disarms
KILL_UNREADABLE: Final = "kill_unreadable"  # the kill folder cannot be read then: the gateway disarms, as for a fault
KILLS: Final = (KILL, KILL_UNREADABLE)  # the gateway disarms
DROP: Final = "drop"  # no valid confirmation by the deadline: the gateway lets the arming go, with no disarm
BEFORE_YES: Final = "AUTO_ISSUED_BEFORE_YES"
BEFORE_STOP: Final = "AUTO_ISSUED_BEFORE_STOP"
UNCONFIRMED: Final = "AUTO_UNCONFIRMED"
UNREPORTED: Final = "AUTO_TAKE_UNREPORTED"
ONE_ENTRY: Final = "AUTO_FIRST_NIGHT_ONE_ENTRY"
SUSPENDED: Final = "AUTO_SUSPENDED"
RESTART: Final = "AUTO_RESTART"
KILL_SINCE_POLL: Final = "KILL_SINCE_LAST_POLL"  # an entry finds a kill, or a change of the folder, no poll saw yet
PAST_DEADLINE: Final = "AUTO_PAST_DEADLINE"  # no take at or after 09:59 New York
LATCH: Final = "LATCH"  # the disarm's reason; the marker's code is the latch's own (`_latch_code`)
NOT_NOTED: Final = "ARM_TAKE_REPORT_REFUSED"  # the api refused the report of the take: let go
REPORT_WAITS_S: Final = (5.0, 10.0, 30.0, 60.0)  # between two sends of one report; the last one from then on
LEFT_S: Final = 10.0  # a send not back by then is left behind
THREAD: Final = "auto-take-report"
CLEAR_EVERY_S: Final = 30.0
SAME_STOP_S: Final = 60.0  # a disarm said again later than this is another stop, however many polls lie between
LEASE_WAIT_S: Final = 150.0  # after a start the old process's lease (`lease.TTL`, 120 s) may still run
ACCOUNT_UNTIL: Final = dt.time(9, 57)  # New York: until then an account that cannot be read is asked again
UNNOTED_S: Final = 60.0  # a take the api has not answered for this long is paged
AHEAD_S: Final = 5.0  # an arming issued up to this far ahead of our clock waits for its second; one ends so much early
SEEN_S: Final = 30.0  # the arming was served this shortly before its end: nothing came between, as far as can be known


class LatchView(Protocol):
    def active(self, day: dt.date, engine: str | None = None) -> list[str]: ...


@dataclass
class _Pending:
    """A judgement the gateway has not settled yet."""

    ny_date: str
    issued_at: str
    mine: bool  # this judgement wrote the night's record (else an earlier one stands and is not written over)
    until: str  # the session's close: a refusal is told up to then
    figures_sha256: str | None = None


@dataclass
class _Report:
    """An arming the api has not answered for yet."""

    doc: dict[str, Any]
    until: str  # its last moment
    at: dt.datetime | None = None  # when it was last sent
    sent: int = 0  # how often

    def due(self, now: dt.datetime) -> bool:
        if self.at is None:
            return True
        wait = REPORT_WAITS_S[min(self.sent, len(REPORT_WAITS_S)) - 1]
        return not 0 <= (now - self.at).total_seconds() < wait


def send_thread(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name=THREAD, daemon=True).start()


def _latch_code(kind: str) -> str:
    """The marker's code for a latch in force (`LATCH_DAY`, `LATCH_UNPROTECTED`, ...). It is this service's own free
    text; a latch's disarm reason is always the existing `LATCH`."""
    return "LATCH_" + re.sub(r"[^A-Z0-9]+", "_", kind.upper()).strip("_")[:40]


def _later(a: dt.datetime, b: dt.datetime) -> dt.datetime:
    try:
        return max(a, b)
    except TypeError:  # one of them from a clock that lost its zone: the one read now
        return b


def _quiet(_event: str, **_fields: Any) -> None:
    return None


class Chain:
    def __init__(
        self,
        *,
        data_dir: Path,
        trades_dir: Path,
        decisions_dir: Path | None,
        kill_root: Path,
        engines: Iterable[str],
        account_ref: str,
        latches: LatchView | None,
        now: Callable[[], dt.datetime],
        auto_state: Callable[[], object],
        report_take: Callable[[Mapping[str, Any]], object],
        page: Callable[[str], object],
        log: Callable[..., object] = _quiet,
        serving: bool = True,
        wired: bool = True,
        report_suspended: Callable[[Mapping[str, Any]], object] | None = None,
        at_hand: Callable[[], object] | None = None,
        spawn: Callable[[Callable[[], None]], None] = send_thread,
    ) -> None:
        self.data_dir, self.trades_dir, self.decisions_dir = data_dir, trades_dir, decisions_dir
        self.kill_root, self.engines, self.account_ref = kill_root, tuple(engines), account_ref
        self.latches, self.now = latches, now
        self._auto_state, self._report_take, self._page, self._log = auto_state, report_take, page, log
        self.serving, self.wired = serving, wired
        self._at_hand = at_hand  # the `auto` object of the poll's own read of the arming, with no call: `_note_yes`
        self._yes: dt.datetime | None = None  # the newest standing yes this process has seen
        # the marker as the last poll left it: the api's state of this poll was read after that stop, not before it
        self._saw: tuple[object, ...] | None = None
        # what the marker says, told to the api: a report only (`suspended`), None when none is wired
        self.switch = (
            suspended.Reporter(account_ref, report_suspended, now, log)
            if wired and report_suspended is not None
            else None
        )
        self._seen: str | None = None  # the record this process judged (once)
        self._mine: str | None = None  # the New York day whose record this process wrote
        self._pending: _Pending | None = None
        self._night: night.Night = night.NONE  # the night this process holds in force, or its end
        self._late_night: night.Night | None = None  # the night's end, not on the disk while a marker is owed
        self._confirmed = False
        self._noted = False  # the api answered 200 to the report of this night's take
        self._api_refused = False  # the api answered the report of this night's take with a refusal
        self._unnoted_since: dt.datetime | None = None  # the take, while the api has answered nothing about it
        self._owed: tuple[str, dt.datetime] | None = None  # a stop whose marker could not be written
        self._polls = 0
        self._said: dict[str, tuple[int, dt.datetime]] = {}  # each disarm's last report: its poll and its time
        # what the last poll found in force: the kill's code, the kinds of latch, the reconcile block
        self._kill_was: str | None = None
        self._latches_were: frozenset[str] = frozenset()
        self._block_was = False
        self._kill_moved = False  # the last look found the kill folder changed
        self._kill_seen: float | None = None  # the kill folder's time of last change, when it was last known
        self._kill_blind = False  # the last look at the kill folder could not read it
        self._started_at: dt.datetime | None = None
        # the last read that served tonight's arming, the yes it showed (None: no standing one) and the arming's end; None
        # when a read failed since
        self._seen_on: tuple[dt.datetime, dt.datetime | None, dt.datetime] | None = None
        # what the api has not answered yet, each with its last moment: at most one report an arming
        self._reports: list[_Report] = []
        self.spawn = spawn
        self._flying: tuple[_Report, suspended.Send] | None = None  # the one report on its way
        self._clear_at: dt.datetime | None = None
        self._may_clear = False  # this poll found no kill, latch or reconcile block
        self._paged: set[str] = set()

    @classmethod
    def unwired(cls, data_dir: Path, now: Callable[[], dt.datetime]) -> Chain:
        """For a gateway built with no chain: it refuses every automatic arming and touches no file."""
        return cls(
            data_dir=data_dir, trades_dir=data_dir, decisions_dir=None, kill_root=data_dir, engines=(),
            account_ref="", latches=None, now=now, auto_state=lambda: None, report_take=lambda _d: False,
            page=lambda _c: None, serving=False, wired=False,
        )  # fmt: skip

    # ---- small helpers -----------------------------------------------------------------------------------------
    def _today(self, now: dt.datetime) -> dt.date:
        return now.astimezone(ET).date()

    def _page_once(self, code: str) -> None:
        if code not in self._paged:
            self._paged.add(code)
            with contextlib.suppress(Exception):  # a pager that fails must not stop a stop
                self._page(code)

    def _write_night(self, n: night.Night, now: dt.datetime) -> bool:
        """First the marker, then the night: while a stop is owed, a night that is over stays in force on the disk, so
        a process that starts before the repair finds it and suspends. `_repair` writes it then."""
        self._late_night = None
        if self._owed is not None and not n.in_force:
            self._late_night = n
            return False
        try:
            night.write(self.data_dir, n, now)
        except (OSError, ValueError):
            self._page_once("AUTO_NIGHT_UNWRITABLE")
            return False
        return True

    def _state(self) -> object:
        try:
            auto = self._auto_state()
        except Exception:  # noqa: BLE001 — an api that cannot be read grants nothing
            return None
        self._note_yes(auto, read=True)
        return auto

    def _note_yes(self, auto: object, *, read: bool) -> None:
        """`read`: this poll read it, and on the disk it counts as read after the marker when the last poll left that
        marker there."""
        at = marker.granted_at(auto)
        if at is not None and (self._yes is None or at > self._yes):
            self._yes = at
        if read:
            with contextlib.suppress(Exception):  # not written: nothing is cleared, and the next poll does it again
                marker.note(self.data_dir, auto, after=self._saw is not None and self._saw == self._on_disk())

    def _on_disk(self) -> tuple[object, ...]:
        return marker.read(self.data_dir), marker.known(self.data_dir)

    def _look_at_hand(self, *, read: bool) -> None:
        if self._at_hand is not None:
            with contextlib.suppress(Exception):
                self._note_yes(self._at_hand(), read=read)

    # ---- the suspended marker ----------------------------------------------------------------------------------
    def suspend(self, code: str, *, lasts: bool | None = None) -> None:
        """A stop: keep automatic arming off until the owner switches it on again. Never raises. When the marker
        cannot be written the stop is kept in memory, paged, and written again at every poll; until then no
        automatic arming is taken. `lasts`: it is the stop of the last poll, still in force, and has its marker (None:
        not known, a disarm; see `_said_before`)."""
        if not self.wired:
            return
        try:
            now = self.now()
        except Exception:  # noqa: BLE001 — a stop is a stop: the host's own clock then
            now = dt.datetime.now(dt.UTC)
        again = self._said_before(code, now) if lasts is None else lasts
        if again and self.suspended():
            return
        if code == LATCH:  # the gateway's one reason for every latch: the marker says which, the new one if any
            kinds = self._latched(now)
            code = _latch_code(next((k for k in kinds if k not in self._latches_were), kinds[0])) if kinds else code
        self._saw = None
        self._look_at_hand(read=False)
        if self._yes is not None:
            now = _later(self._yes, now)  # a yes seen before this stop is older than it, whatever the clocks say
        first, at = self._owed or (code, now)
        self._owed = (first, _later(at, now))
        self._repair()
        if self._owed is not None:
            self._page_once("AUTO_SUSPEND_UNWRITTEN")

    def _said_before(self, code: str, now: dt.datetime) -> bool:
        """The gateway says a disarm again at every poll while its cause lasts. The same stop only when it was said in
        this poll or the last one, a moment ago; the latch's also while a latch the last poll saw is in force (after a
        broker outage). A process that never polls repeats nothing."""
        before = self._said.get(code)
        self._said[code] = (self._polls, now)
        if code == LATCH and self._latches_were:
            return True
        if before is None or self._polls == 0:
            return False
        try:
            return self._polls - before[0] <= 1 and (now - before[1]).total_seconds() <= SAME_STOP_S
        except TypeError:  # a clock that lost its zone, or found it again
            return False

    def _repair(self) -> None:
        if self._owed is None:
            return
        try:
            marker.write(self.data_dir, *self._owed)
        except Exception:  # noqa: BLE001
            return
        self._owed = None
        self._paged.discard("AUTO_SUSPEND_UNWRITTEN")
        if self._late_night is not None:
            with contextlib.suppress(Exception):  # a clock that fails: the next night's write, or a restart, says it
                self._write_night(self._late_night, self.now())

    def suspended(self) -> bool:
        return self._owed is not None or marker.read(self.data_dir).present

    def _clear(self, auto: object) -> None:
        """The owner switched it on again: remove the marker when the grant is newer than it."""
        m = marker.read(self.data_dir)
        if m.present and self._owed is None and marker.clear_if_granted(self.data_dir, auto):
            with contextlib.suppress(Exception):  # a log that fails must not stop a poll
                self._log("auto_arm_marker_cleared", code=m.code)

    # ---- the start ---------------------------------------------------------------------------------------------
    def started(self) -> None:
        """Once, in the serving process, after it has the process lock (a second start that is refused judges and
        writes nothing) and before its first poll. A record still in force was never seen to end: the process
        restarted under an automatic arming, and that suspends. So does a kill folder that cannot be read now: what
        changed in it before is never known."""
        if not (self.wired and self.serving):
            return
        self._started_at = self.now()
        kill = take.kill_view(self.kill_root, self.engines)
        self._kill_seen, self._kill_blind = kill.changed, kill.unreadable
        missed = self._kill_missed(kill)
        n = night.read(self.data_dir)
        if n.status == night.UNREADABLE:
            self.suspend("AUTO_NIGHT_UNREADABLE")
        elif n.in_force:
            self.suspend(RESTART)
            n = n.to(night.ENDED, codes=(RESTART,), untold=True)
            self._write_night(n, self.now())
        if kill.unreadable:
            self.suspend("KILL" if kill.in_force else "KILL_UNREADABLE")
        elif missed:
            self.suspend("KILL")
        self._saw = self._on_disk()  # whatever this process reads from the api comes after it
        self._still_untold(n)

    def _kill_missed(self, kill: take.KillView) -> bool:
        """The kill folder changed after the newest yes on file, and no marker of that time or later is there. No yes on
        file: not known, and nothing is said."""
        yes, m = marker.known(self.data_dir).granted_at, marker.read(self.data_dir)
        if yes is None or kill.changed is None or kill.changed <= yes.timestamp():
            return False
        return not m.present or (m.ts is not None and m.ts.timestamp() < kill.changed)

    def _still_untold(self, n: night.Night) -> None:
        """What the last process could not tell the api about today's arming: the first poll tells it again."""
        now = self.now()
        if n.untold and n.issued_at and n.ny_date == self._today(now).isoformat() and not take.closed(n.until, now):
            self._night = n
            self._owe(n.ny_date, n.issued_at, n.codes, n.until or "", now)

    # ---- the take ----------------------------------------------------------------------------------------------
    def _mark(self, today: str, issued_at: str, until: str, now: dt.datetime) -> tuple[list[str], bool]:
        """Use the night's one try, on the disk, before anything is judged."""
        n = night.read(self.data_dir)
        if n.status == night.UNREADABLE:
            return ["AUTO_MARK_UNREADABLE"], False
        if n.used(today):
            return [RESTART if n.ny_date == today and self._mine != today else "AUTO_SECOND_TODAY"], False
        try:
            night.write(self.data_dir, night.Night(night.JUDGING, today, issued_at, until=until), now)
        except (OSError, ValueError):
            return ["AUTO_MARK_UNWRITABLE"], False
        self._mine, self._late_night = today, None
        return [], True

    def judge(
        self,
        raw: str,
        rec: ArmingRecord,
        env: object,
        pre_arm: Callable[[], list[str]],
        *,
        armed: bool,
        starting: Callable[[], Iterable[str]] = tuple,
    ) -> list[str] | None:
        """The codes that refuse this automatic arming; [] takes it. None: this record was judged before by this
        process, and whatever was decided stands; or it waits (`_waits`) and the next poll asks again. `pre_arm` is
        the gateway's own pre-arm check, run last; `starting`: those of its codes that this process's own start
        explains, as they stand now (no reconcile has run yet, the lease is not ours yet), and an account not read."""
        if raw == self._seen:
            return None
        if self.wired and self.serving and self._waits(raw, rec, env, pre_arm, armed=armed, starting=starting):
            return None
        self._seen, self._pending = raw, None
        if not self.wired:
            return ["AUTO_NOT_WIRED"]
        if not self.serving:
            return ["AUTO_NOT_SERVING"]  # a scheduled job beside the gateway never takes an arming
        now = self.now()
        today = self._today(now).isoformat()
        try:
            issued_at = str(json.loads(raw)["issued_at"])
        except (ValueError, KeyError, TypeError):
            issued_at = rec.issued_at.isoformat()
        codes = take.record_codes(rec, env, now)
        until = take.close_of(rec, now).isoformat()
        used, mine = self._mark(today, issued_at, until, now)
        self._pending = _Pending(today, issued_at, mine, until)
        if used:
            return [*codes, *used]  # the night's try is gone or cannot be recorded: nothing else is judged
        auto = self._state()
        self._repair()
        self._clear(auto)
        codes += [SUSPENDED] if self.suspended() else self._issue_codes(rec)
        sha = auto.get("grant_figures_sha256") if isinstance(auto, Mapping) else None
        if confirm.is_hash(sha):
            self._pending.figures_sha256 = str(sha)
        else:
            codes.append("AUTO_STATE_UNREADABLE")  # no confirmation could ever be checked against this arming
        codes += take.yes_codes(rec, auto)
        codes += self._kill_codes(rec)
        if armed:
            codes.append("ALREADY_ARMED")
        codes += [c for c in pre_arm() if c not in codes]
        if confirm.past_deadline(self.now(), self._today(now)):  # asked last: the checks above take time
            codes.append(PAST_DEADLINE)
        return codes

    def _issue_codes(self, rec: ArmingRecord) -> list[str]:
        """The arming against the newest yes and the last stop, both as the disk remembers them (`marker`)."""
        k = marker.known(self.data_dir)
        yes = max((t for t in (self._yes, k.granted_at) if t is not None), default=None)
        codes = [BEFORE_YES] if yes is not None and rec.issued_at < yes else []
        return [*codes, BEFORE_STOP] if k.stop is not None and rec.issued_at < k.stop else codes

    def _kill_codes(self, rec: ArmingRecord) -> list[str]:
        """The kill folder against this arming, and against the last poll's look: a kill set and cleared after that look
        and before the arming's own second is not `since its issue`, and this poll suspends for it (`_killed`)."""
        view = take.kill_view(self.kill_root, self.engines)
        codes = take.kill_codes(rec, view)
        if not codes and self._kill_seen is not None and view.changed != self._kill_seen:
            codes = ["KILL_SINCE_ISSUE"]
        return codes

    def _waits(
        self, raw: str, rec: ArmingRecord, env: object, pre_arm: Callable[[], list[str]], *, armed: bool,
        starting: Callable[[], Iterable[str]],
    ) -> bool:  # fmt: skip
        """Nothing is against this arming but this process's own start, a broker account that this poll could not read
        (until 09:57), or that its second has not come yet. Reads only: every check of the judgement is asked, nothing
        of the night is written, and the judgement that follows the wait asks them all again. Whatever else is found, or
        fails, is judged at once."""
        now, today = self.now(), self._today(self.now())
        ahead = 0 < (rec.issued_at - now).total_seconds() <= AHEAD_S
        n = night.read(self.data_dir)
        if armed or confirm.past_deadline(now, today) or n.status == night.UNREADABLE or n.used(today.isoformat()):
            return False
        try:
            may = set(starting())
            if self._started_at is None or not 0 <= (now - self._started_at).total_seconds() < LEASE_WAIT_S:
                may.discard("LEASE_NOT_HELD")
            if now.astimezone(ET).time() >= ACCOUNT_UNTIL:
                may.discard("ACCOUNT_UNREADABLE")
            if ahead:
                may.add("ARM_NOT_STARTED")
            if not may:
                return False  # the usual night: judged at once, and every check is asked once
            codes = [*take.record_codes(rec, env, now), *self._kill_codes(rec), *pre_arm()]
        except Exception:  # noqa: BLE001 — the judgement meets it once; here it would come back at every poll
            return False
        if not set(codes) <= may or not (codes or ahead):
            return False
        auto = self._state()
        if not isinstance(auto, Mapping) or not confirm.is_hash(auto.get("grant_figures_sha256")):
            return False
        if take.yes_codes(rec, auto) or self._issue_codes(rec):
            return False
        m = marker.read(self.data_dir)
        return self._owed is None and (not m.present or marker.clearable(self.data_dir, auto))

    def settle(self, codes: Iterable[str]) -> None:
        """What became of the judgement: [] when the arming is in the journal and in force, else why not. Writes
        the night's record; the api is told at the end of this poll (`step`), after its protective work. Nothing to do
        when no judgement is waiting."""
        p, self._pending = self._pending, None
        if p is None:
            return
        why = tuple(codes)
        now = self.now()
        if p.mine:
            status = night.REFUSED if why else night.TAKEN
            self._night = night.Night(
                status, p.ny_date, p.issued_at, p.figures_sha256, False, why, until=p.until, untold=bool(why),
                capped=first_night.capped(self.data_dir, dt.date.fromisoformat(p.ny_date)),
            )  # fmt: skip
            self._confirmed = self._noted = self._api_refused = False
            self._paged -= {"ARM_TAKE_REPORT_FAILED", "ARM_TAKE_REPORT_REFUSED"}  # a new night pages again
            self._write_night(self._night, now)  # not written: `judging` stays, and a restart suspends
            self._unnoted_since = None if why else now
        self._owe(p.ny_date, p.issued_at, why, p.until, now)

    def _owe(self, ny_date: str, issued_at: str, why: tuple[str, ...], until: str, now: dt.datetime) -> None:
        """The api is to be told of this arming: taken, or with `why` refused or let go. That takes the place of the
        report of its take; a refusal not answered yet keeps its first reason."""
        if any(r.doc["issued_at"] == issued_at and r.doc["taken"] is False for r in self._reports):
            return
        doc = take.report_doc(self.account_ref, ny_date, issued_at, not why, why, now)
        self._reports = [r for r in self._reports if r.doc["issued_at"] != issued_at] + [_Report(doc, until)]

    def _send_report(self) -> bool:
        """The one api call of a poll: the first report that is due leaves on its thread. True when one did."""
        if self._flying is not None:
            return False
        now = self.now()
        # not told: a take too late to matter (nothing is confirmed after the deadline), a refusal after the close
        self._reports = [r for r in self._reports if not self._too_late(r, now)]
        r = next((r for r in self._reports if r.due(now)), None)
        if r is None:
            return False
        r.at, r.sent = now, r.sent + 1
        self._reports.sort(key=lambda x: x is r)  # the others first, next time
        call, doc, s = self._report_take, dict(r.doc), suspended.Send()

        def run() -> None:
            try:
                s.answer = call(doc)
            except Exception:  # noqa: BLE001 — an api that cannot be reached is told again at a later poll
                s.answer = None
            finally:
                s.done.set()

        self._flying = r, s
        try:
            self.spawn(run)
        except Exception:  # noqa: BLE001 — no thread to be had: no answer
            s.done.set()
        return True

    def _collect(self) -> None:
        """Pick up the answer of the report on its way, or leave it behind."""
        if self._flying is None:
            return
        now, (r, s) = self.now(), self._flying
        back = s.done.is_set()
        if not back and r.at is not None and 0 <= (now - r.at).total_seconds() < LEFT_S:
            return
        self._flying = None
        if any(x is r for x in self._reports):  # else its arming was let go meanwhile, and that is told instead
            self._answered(r, s.answer if back else None, now)

    def _answered(self, r: _Report, got: object, now: dt.datetime) -> None:
        doc, taken = r.doc, r.doc["taken"] is True
        how = take.answer(got)
        if taken and how == take.NOTED and confirm.past_deadline(now, dt.date.fromisoformat(doc["ny_date"])):
            how = take.NOT_KNOWN  # the api answers 200 to a take it hears of too late: that notes nothing
        if how == take.NOT_KNOWN:
            return
        self._unnoted_since = None
        self._reports = [x for x in self._reports if x is not r]  # answered: never sent again
        if not taken and self._night.untold and self._night.issued_at == doc["issued_at"]:
            self._night = self._night.to(str(self._night.status), untold=False)
            self._write_night(self._night, now)  # not written: the next process tells it once more
        if how == take.NOTED:
            self._noted = self._noted or taken
            return
        # the api's refusal: it does not hold this arming as taken, so nothing stays armed here on its own
        self._api_refused = self._api_refused or taken
        self._page_once("ARM_TAKE_REPORT_REFUSED")
        with contextlib.suppress(Exception):
            status, codes = got if isinstance(got, tuple) else (None, ())
            self._log("auto_arm_take_report_refused", status=status, codes=[str(c) for c in codes][:16])

    # ---- every poll --------------------------------------------------------------------------------------------
    def _held(self, arming: ArmingRecord | None) -> bool:
        return take.is_auto(arming) and self._night.status == night.TAKEN

    def _confirm_now(self, now: dt.datetime) -> bool:
        """The confirmation is there and valid. One first seen at or after 09:59 is none, whatever time it carries; one
        seen before that stands for the night."""
        ok = confirm.valid(self.decisions_dir, now, self._night.figures_sha256, self._night.issued_at)
        if ok and not self._confirmed:
            if confirm.past_deadline(self.now(), dt.date.fromisoformat(str(self._night.ny_date))):
                return False
            self._confirmed = True
            self._night = self._night.to(self._night.status or night.TAKEN, confirmed=True)
            self._write_night(self._night, now)
        return ok

    def heard(self, arming: ArmingRecord | None, asked: dt.datetime, *, served: bool | None) -> None:
        """What the api served to the gateway's read of this poll, which began at `asked`: this very arming (True), none
        or another (False), or no answer (None). `arming`: the one in force; one that this service disarmed itself is none.
        The api ended the automatic arming, whose take it had noted, before its time: that is the owner's disarm at the
        console, and the night's record keeps it from this poll on. Nothing is journalled, disarmed, reported, paged or
        suspended for it. Up to `AHEAD_S` before the end it may be the api's clock, and `_seen_out` says what is known."""
        if arming is None or not self._held(arming):
            return
        if served is None:
            self._seen_on = None
            return
        if served:
            self._seen_on = asked, self._stands(self._hand()), arming.expires_at
            return
        early = (arming.expires_at - self.now()).total_seconds() > AHEAD_S
        if not early or not self._noted or self._night.owner_disarmed:
            return
        self._night = self._night.to(night.TAKEN, owner_disarmed=True)
        self._write_night(self._night, self.now())  # not written: the night's end writes it, and it was not seen out

    def _hand(self) -> object:
        try:
            return None if self._at_hand is None else self._at_hand()
        except Exception:  # noqa: BLE001 — what cannot be read says nothing
            return None

    @staticmethod
    def _stands(auto: object) -> dt.datetime | None:
        """Since when the standing yes in `auto` stands; None when none does."""
        return marker.granted_at(auto) if isinstance(auto, Mapping) and auto.get("granted") is True else None

    def _seen_out(self, now: dt.datetime) -> bool:
        """The api served the arming up to its end. A disarm ends the owner's yes: the one that stood at the last read
        that served the arming still stands, so there was none. With that yes revoked before, that read must lie shortly
        before the end. A read that failed since, this poll's too: not known."""
        if self._night.owner_disarmed or self._seen_on is None:
            return False
        at, yes, end = self._seen_on
        auto = self._hand()
        if not isinstance(auto, Mapping):
            return False
        if yes is not None:
            return self._stands(auto) == yes
        return now >= end and (end - at).total_seconds() <= SEEN_S

    def _end(self, status: str, now: dt.datetime) -> None:
        self._night = self._night.to(status, seen_out=self._seen_out(now))
        self._write_night(self._night, now)

    def _let_go(self, why: str, now: dt.datetime) -> str:
        """No marker and no disarm. The api is told at the end of this poll, or of a later one."""
        n = self._night = self._night.to(night.DROPPED, codes=(why,), untold=True)
        self._write_night(n, now)
        self._owe(str(n.ny_date), str(n.issued_at), n.codes, n.until or "", now)
        return DROP

    def step(self, arming: ArmingRecord | None, *, quiet: bool = False) -> str | None:
        """Once a poll, after the gateway read its arming. KILL: disarm the automatic arming. DROP: let it go with
        no disarm (no confirmation by the deadline). None: nothing for the gateway to do. `quiet`: this poll has made its
        api call already; nor is one made here when the gateway is to disarm, which it tells the api itself."""
        if not (self.wired and self.serving):
            return None
        try:
            self._polls += 1
            self._look_at_hand(read=True)
            self._collect()
            if self._unnoted_since is not None and (self.now() - self._unnoted_since).total_seconds() >= UNNOTED_S:
                self._page_once("ARM_TAKE_REPORT_FAILED")  # root confirms only what the api shows as taken
            act = self._step(arming)
            # the poll's one api call, the last thing in it: a report that is due, else the state (`_maybe_clear`)
            if not quiet and act not in KILLS and not self._send_report():
                self._maybe_clear(self.now())
            return act
        finally:
            self._saw = self._on_disk()
            self._tell()  # last, on every way out of the poll: what the marker says now

    def _tell(self) -> None:
        if self.switch is not None:
            with contextlib.suppress(Exception):  # a report: whatever fails in it changes nothing here
                self.switch.step(suspended.view(marker.read(self.data_dir), self._owed))

    def _step(self, arming: ArmingRecord | None) -> str | None:
        now = self.now()
        self._repair()
        killed = self._killed()
        if killed:
            same = killed == self._kill_was and not self._kill_moved
            self.suspend("KILL" if killed == KILL else "KILL_UNREADABLE", lasts=same)
        self._kill_was = killed
        latched = self._latched(now)
        if latched:
            self.suspend(_latch_code(latched[0]), lasts=self._latches_were >= set(latched))
        self._latches_were = frozenset(latched)
        blocked = eod.blocked(
            self.data_dir
        )  # the end-of-day job writes the marker itself; this is the second pair of eyes
        if blocked:
            self.suspend("RECONCILE_MISMATCH", lasts=self._block_was)
        self._block_was = blocked
        self._may_clear = not (killed or latched or blocked)
        if not take.is_auto(arming):
            if self._night.status == night.TAKEN:
                if self._noted:
                    self._end(night.ENDED, now)  # its window ended, or the owner withdrew it through the api
                else:  # the api never held it as taken, and serves it no more: no entry was ever possible
                    self._let_go(UNREPORTED, now)
            return None
        if self._night.status != night.TAKEN:
            return DROP if self._night.status == night.DROPPED else None
        if killed:
            return killed
        if self._api_refused:
            return self._let_go(NOT_NOTED, now)
        confirmed = self._confirmed or self._confirm_now(now)
        if confirmed and self._noted:
            return None  # held for the night: root confirmed it, and the api took note that it was taken
        if confirm.past_deadline(now, dt.date.fromisoformat(str(self._night.ny_date))):
            return self._let_go(UNREPORTED if confirmed else UNCONFIRMED, now)
        return None

    def _too_late(self, r: _Report, now: dt.datetime) -> bool:
        if r.doc["taken"] is True:
            return confirm.past_deadline(now, dt.date.fromisoformat(r.doc["ny_date"]))
        return take.closed(r.until, now)

    def _killed(self) -> str | None:
        """KILL: the owner's kill, in force or set and cleared since the last look (only the folder's time shows it).
        KILL_UNREADABLE: the folder cannot be read, or changed while it could not be: a fault, nobody's act."""
        kill = take.kill_view(self.kill_root, self.engines)
        moved = self._kill_seen is not None and kill.changed is not None and kill.changed != self._kill_seen
        self._kill_moved = moved
        blind, self._kill_blind = self._kill_blind or kill.unreadable, kill.unreadable
        if kill.changed is not None:
            self._kill_seen = kill.changed
        if kill.in_force or (moved and not blind):
            return KILL
        return KILL_UNREADABLE if kill.unreadable or moved else None

    def _latched(self, now: dt.datetime) -> list[str]:
        """The kinds of latch in force (`day`, `unprotected`, ...)."""
        if self.latches is None:
            return []
        try:
            return [str(k) for k in self.latches.active(self._today(now))]
        except Exception:  # noqa: BLE001 — latches that cannot be read are in force
            return ["unreadable"]

    def _maybe_clear(self, now: dt.datetime) -> None:
        """Ask the api for the grant only while a marker with a readable time is there, no stop is in force, and not
        at every poll."""
        if not self._may_clear:
            return
        if self._clear_at is not None and (now - self._clear_at).total_seconds() < CLEAR_EVERY_S:
            return
        m = marker.read(self.data_dir)
        if not m.present or m.ts is None or self._owed is not None:
            return
        self._clear_at = now
        self._clear(self._state())

    # ---- every entry -------------------------------------------------------------------------------------------
    def entry_codes(self, arming: ArmingRecord | None) -> list[str]:
        """Why an entry is refused under the automatic arming ([]: it is not). The owner's arming: never here. The
        one entry a day holds for both, in the gateway's own entry path (`Gateway._one_entry_used`)."""
        if arming is None:
            return self._spent_codes()
        if not take.is_auto(arming):
            return []
        if not self._held(arming):
            return [UNCONFIRMED]  # an automatic arming this chain did not take is never confirmed
        now = self.now()
        if not self._confirm_now(now):
            return [UNCONFIRMED]
        kill = take.kill_view(self.kill_root, self.engines)
        if kill.in_force or kill.unreadable or kill.changed is None or kill.changed != self._kill_seen:
            return [KILL_SINCE_POLL]  # nothing is noted here: the next poll sees it too, disarms and suspends
        if not self._noted:
            return [UNREPORTED]  # the api has not answered 200 to the take report: it may not hold it as taken
        today = self._today(now)
        if self._capped(self._night, today) and first_night.one_entry_used(self.trades_dir, today, self.engines):
            return [ONE_ENTRY]
        return []

    def _spent_codes(self) -> list[str]:
        """With no arming held: the one entry of a capped night is still the night's one, read from the disk. After a
        restart the automatic arming is gone for good, and an engine that asks again is told why by this code
        beside the gateway's own. Nothing when today was not an automatic night, or its entry was not used."""
        if not self.wired:
            return []
        today = self._today(self.now())
        n = night.read(self.data_dir)
        if not n.used(today.isoformat()) or n.status not in (night.JUDGING, night.TAKEN, night.ENDED):
            return []
        if self._capped(n, today) and first_night.one_entry_used(self.trades_dir, today, self.engines):
            return [ONE_ENTRY]
        return []

    def _capped(self, n: night.Night, today: dt.date) -> bool:
        """One entry a night, of one contract: so it was when the arming was taken, or so it is now. The owner's file
        lifts it for the next arming, never in the middle of a night; taking the file away holds it at once."""
        return n.capped or first_night.capped(self.data_dir, today)

    def cap_qty(self, arming: ArmingRecord | None, qty: int) -> int:
        """One contract, on every night the cap holds."""
        if self._held(arming) and self._capped(self._night, self._today(self.now())):
            return first_night.cap(qty)
        return qty
