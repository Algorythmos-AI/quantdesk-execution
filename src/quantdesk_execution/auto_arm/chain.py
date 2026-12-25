"""What the gateway holds for automatic arming: one object, and every hook in the gateway is one call on it.

    started()                      once, when the serving process holds its lock, before the first poll
    judge(raw, rec, env, pre_arm)  an automatic record was read: the codes that refuse it ([] takes it), or None
                                   when this record was judged before and nothing is left to do
    settle(codes)                  what became of the take ([]: in force); tells the api
    step(arming)                   every poll: stops seen from outside the gateway (a kill, a latch), the marker's
                                   repair and its clearing, the confirmation and its deadline. Returns KILL,
                                   KILL_UNREADABLE or DROP when the gateway must act on the arming it holds. Last, the api is told what
                                   the marker says (`suspended`), on a thread of its own
    suspend(code)                  every disarm: the suspended marker
    entry_codes(arming)            before an entry is accepted: the confirm lock and the first night's one entry
    cap_qty(arming, qty)           the first night's one contract

The rules, in one place:

- An automatic arming is judged ONCE. The night's record is written before anything is judged, so a refusal (also
  after one failed read), a crash and a restart are all final for the night. It is never restored after a restart:
  a process that starts and finds the night's record still in force writes the suspended marker.
- It is never taken while suspended: the marker is there, cannot be read, or is owed (a stop whose marker could not
  be written is kept in memory, paged, and written again at every poll).
- The marker is removed only when the api's state shows a standing yes granted after the marker's own time, and
  never while a kill or a latch is in force.
- Until root's confirmation for tonight is valid, every entry is refused. With none by 09:59 New York the arming is
  dropped for the night: no marker, no disarm.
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
DROP: Final = "drop"  # no valid confirmation by the deadline: the gateway lets the arming go, with no disarm
UNCONFIRMED: Final = "AUTO_UNCONFIRMED"
UNREPORTED: Final = "AUTO_TAKE_UNREPORTED"
ONE_ENTRY: Final = "AUTO_FIRST_NIGHT_ONE_ENTRY"
SUSPENDED: Final = "AUTO_SUSPENDED"
REPORT_RETRY_S: Final = 5.0
CLEAR_EVERY_S: Final = 30.0


class LatchView(Protocol):
    def active(self, day: dt.date, engine: str | None = None) -> list[str]: ...


@dataclass
class _Pending:
    """A judgement the gateway has not settled yet."""

    ny_date: str
    issued_at: str
    mine: bool  # this judgement wrote the night's record (else an earlier one stands and is not written over)
    figures_sha256: str | None = None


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
    ) -> None:
        self.data_dir, self.trades_dir, self.decisions_dir = data_dir, trades_dir, decisions_dir
        self.kill_root, self.engines, self.account_ref = kill_root, tuple(engines), account_ref
        self.latches, self.now = latches, now
        self._auto_state, self._report_take, self._page, self._log = auto_state, report_take, page, log
        self.serving, self.wired = serving, wired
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
        self._confirmed = False
        self._noted = False  # the api answered 200 to the report of this night's take
        self._api_refused = False  # the api answered the report of this night's take with a refusal
        self._owed: tuple[str, dt.datetime] | None = None  # a stop whose marker could not be written
        self._kill_seen: float | None = None  # the kill folder's time of last change, when it was last known
        self._kill_blind = False  # the last look at the kill folder could not read it
        self._report: dict[str, Any] | None = None  # a take report the api has not taken yet
        self._report_at: dt.datetime | None = None
        self._clear_at: dt.datetime | None = None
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
        try:
            night.write(self.data_dir, n, now)
        except (OSError, ValueError):
            self._page_once("AUTO_NIGHT_UNWRITABLE")
            return False
        return True

    def _state(self) -> object:
        try:
            return self._auto_state()
        except Exception:  # noqa: BLE001 — an api that cannot be read grants nothing
            return None

    # ---- the suspended marker ----------------------------------------------------------------------------------
    def suspend(self, code: str) -> None:
        """A stop: keep automatic arming off until the owner switches it on again. Never raises. When the marker
        cannot be written the stop is kept in memory, paged, and written again at every poll; until then no
        automatic arming is taken."""
        if not self.wired:
            return
        try:
            at = self.now()
            marker.write(self.data_dir, code, at)
        except Exception:  # noqa: BLE001 — whatever failed, the stop is owed
            if self._owed is None:
                self._owed = (code, self.now())
            self._page_once("AUTO_SUSPEND_UNWRITTEN")
            return
        self._owed = None

    def _repair(self) -> None:
        if self._owed is None:
            return
        try:
            marker.write(self.data_dir, *self._owed)
        except Exception:  # noqa: BLE001
            return
        self._owed = None
        self._paged.discard("AUTO_SUSPEND_UNWRITTEN")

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
        kill = take.kill_view(self.kill_root, self.engines)
        self._kill_seen, self._kill_blind = kill.changed, kill.unreadable
        n = night.read(self.data_dir)
        if n.status == night.UNREADABLE:
            self.suspend("AUTO_NIGHT_UNREADABLE")
        elif n.in_force:
            self.suspend("AUTO_RESTART")
            self._write_night(n.to(night.ENDED), self.now())
        if kill.unreadable:
            self.suspend("KILL" if kill.in_force else "KILL_UNREADABLE")

    # ---- the take ----------------------------------------------------------------------------------------------
    def _mark(self, today: str, issued_at: str, now: dt.datetime) -> tuple[list[str], bool]:
        """Use the night's one try, on the disk, before anything is judged."""
        n = night.read(self.data_dir)
        if n.status == night.UNREADABLE:
            return ["AUTO_MARK_UNREADABLE"], False
        if n.ny_date == today:
            return ["AUTO_SECOND_TODAY" if self._mine == today else "AUTO_RESTART"], False
        try:
            night.write(self.data_dir, night.Night(night.JUDGING, today, issued_at), now)
        except (OSError, ValueError):
            return ["AUTO_MARK_UNWRITABLE"], False
        self._mine = today
        return [], True

    def judge(
        self, raw: str, rec: ArmingRecord, env: object, pre_arm: Callable[[], list[str]], *, armed: bool
    ) -> list[str] | None:
        """The codes that refuse this automatic arming; [] takes it. None: this record was judged before by this
        process, and whatever was decided stands. `pre_arm` is the gateway's own pre-arm check, run last."""
        if raw == self._seen:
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
        used, mine = self._mark(today, issued_at, now)
        self._pending = _Pending(today, issued_at, mine)
        if used:
            return [*codes, *used]  # the night's try is gone or cannot be recorded: nothing else is judged
        auto = self._state()
        self._repair()
        self._clear(auto)
        if self.suspended():
            codes.append(SUSPENDED)
        sha = auto.get("grant_figures_sha256") if isinstance(auto, Mapping) else None
        if confirm.is_hash(sha):
            self._pending.figures_sha256 = str(sha)
        else:
            codes.append("AUTO_STATE_UNREADABLE")  # no confirmation could ever be checked against this arming
        codes += take.kill_codes(rec, take.kill_view(self.kill_root, self.engines))
        if armed:
            codes.append("ALREADY_ARMED")
        codes += [c for c in pre_arm() if c not in codes]
        return codes

    def settle(self, codes: Iterable[str]) -> None:
        """What became of the judgement: [] when the arming is in the journal and in force, else why not. Writes
        the night's record and tells the api. Nothing to do when no judgement is waiting."""
        p, self._pending = self._pending, None
        if p is None:
            return
        why = tuple(codes)
        now = self.now()
        if p.mine:
            status = night.REFUSED if why else night.TAKEN
            self._night = night.Night(status, p.ny_date, p.issued_at, p.figures_sha256, False, why)
            self._confirmed = self._noted = self._api_refused = False
            self._paged -= {"ARM_TAKE_REPORT_FAILED", "ARM_TAKE_REPORT_REFUSED"}  # a new night pages again
            self._write_night(self._night, now)  # not written: `judging` stays, and a restart suspends
        self._report = take.report_doc(self.account_ref, p.ny_date, p.issued_at, not why, why, now)
        self._send_report(now)

    def _send_report(self, now: dt.datetime) -> None:
        if self._report is None:
            return
        self._report_at = now
        try:
            got = self._report_take(self._report)
        except Exception:  # noqa: BLE001 — an api that cannot be reached is told again at a later poll
            got = None
        how = take.answer(got)
        if how == take.NOTED and confirm.past_deadline(self.now(), self._today(now)):
            how = take.NOT_KNOWN  # the api answers 200 to a take it hears of too late: that notes nothing
        if how == take.NOT_KNOWN:
            self._page_once("ARM_TAKE_REPORT_FAILED")  # root confirms only what the api shows as taken
            return
        taken, self._report = self._report.get("taken") is True, None  # answered: never sent again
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
        ok = confirm.valid(self.decisions_dir, now, self._night.figures_sha256)
        if ok and not self._confirmed:
            self._confirmed = True
            self._night = self._night.to(self._night.status or night.TAKEN, confirmed=True)
            self._write_night(self._night, now)
        return ok

    def _end(self, status: str, now: dt.datetime) -> None:
        self._night = self._night.to(status)
        self._write_night(self._night, now)

    def step(self, arming: ArmingRecord | None) -> str | None:
        """Once a poll, after the gateway read its arming. KILL: disarm the automatic arming. DROP: let it go with
        no disarm (no confirmation by the deadline). None: nothing for the gateway to do."""
        if not (self.wired and self.serving):
            return None
        try:
            return self._step(arming)
        finally:
            self._tell()  # last, on every way out of the poll: what the marker says now

    def _tell(self) -> None:
        if self.switch is not None:
            with contextlib.suppress(Exception):  # a report: whatever fails in it changes nothing here
                self.switch.step(suspended.view(marker.read(self.data_dir), self._owed))

    def _step(self, arming: ArmingRecord | None) -> str | None:
        now = self.now()
        self._repair()
        if self._report is not None and self._report_at is not None:
            if confirm.past_deadline(now, self._today(self._report_at)):
                self._report = None  # too late to matter: nothing is confirmed after the deadline
            elif (now - self._report_at).total_seconds() >= REPORT_RETRY_S:
                self._send_report(now)
        killed = self._killed()
        if killed:
            self.suspend("KILL" if killed == KILL else "KILL_UNREADABLE")
        latched = self._latched(now)
        if latched:
            self.suspend(latched)
        blocked = eod.blocked(
            self.data_dir
        )  # the end-of-day job writes the marker itself; this is the second pair of eyes
        if blocked:
            self.suspend("RECONCILE_MISMATCH")
        if not (killed or latched or blocked):
            self._maybe_clear(now)
        if not take.is_auto(arming):
            if self._night.status == night.TAKEN:
                self._end(night.ENDED, now)  # its window ended, or the owner withdrew it through the api
            return None
        if self._night.status != night.TAKEN:
            return DROP if self._night.status == night.DROPPED else None
        if killed:
            return killed
        if self._api_refused:
            self._end(night.DROPPED, now)
            return DROP
        confirmed = self._confirmed or self._confirm_now(now)
        if confirmed and self._noted:
            return None  # held for the night: root confirmed it, and the api took note that it was taken
        if confirm.past_deadline(now, dt.date.fromisoformat(str(self._night.ny_date))):
            self._end(night.DROPPED, now)
            return DROP
        return None

    def _killed(self) -> str | None:
        """KILL: the owner's kill, in force or set and cleared since the last look (only the folder's time shows it).
        KILL_UNREADABLE: the folder cannot be read, or changed while it could not be: a fault, nobody's act."""
        kill = take.kill_view(self.kill_root, self.engines)
        moved = self._kill_seen is not None and kill.changed is not None and kill.changed != self._kill_seen
        blind, self._kill_blind = self._kill_blind or kill.unreadable, kill.unreadable
        if kill.changed is not None:
            self._kill_seen = kill.changed
        if kill.in_force or (moved and not blind):
            return KILL
        return KILL_UNREADABLE if kill.unreadable or moved else None

    def _latched(self, now: dt.datetime) -> str | None:
        """The marker's code for a latch in force (its kind: `LATCH_DAY`, `LATCH_UNPROTECTED`, ...), or None. The
        code is this service's own free text; a latch's disarm reason is always the existing `LATCH`."""
        if self.latches is None:
            return None
        try:
            kinds = self.latches.active(self._today(now))
        except Exception:  # noqa: BLE001 — latches that cannot be read are in force
            return "LATCH_UNREADABLE"
        if not kinds:
            return None
        return "LATCH_" + re.sub(r"[^A-Z0-9]+", "_", str(kinds[0]).upper()).strip("_")[:40]

    def _maybe_clear(self, now: dt.datetime) -> None:
        """Ask the api for the grant only while a marker with a readable time is there, and not at every poll."""
        if self._clear_at is not None and (now - self._clear_at).total_seconds() < CLEAR_EVERY_S:
            return
        m = marker.read(self.data_dir)
        if not m.present or m.ts is None or self._owed is not None:
            return
        self._clear_at = now
        self._clear(self._state())

    # ---- every entry -------------------------------------------------------------------------------------------
    def entry_codes(self, arming: ArmingRecord | None) -> list[str]:
        """Why an entry is refused under the automatic arming ([]: it is not). The owner's arming: never."""
        if arming is None:
            return self._spent_codes()
        if not take.is_auto(arming):
            return []
        if not self._held(arming):
            return [UNCONFIRMED]  # an automatic arming this chain did not take is never confirmed
        now = self.now()
        if not self._confirm_now(now):
            return [UNCONFIRMED]
        if not self._noted:
            return [UNREPORTED]  # the api has not answered 200 to the take report: it may not hold it as taken
        if first_night.pending(self.data_dir) and first_night.one_entry_used(
            self.trades_dir, self._today(now), self.engines
        ):
            return [ONE_ENTRY]
        return []

    def _spent_codes(self) -> list[str]:
        """With no arming held: the first night's one entry is still the night's one, read from the disk. After a
        restart the automatic arming is gone for good, and an engine that asks again is told why by this code
        beside the gateway's own. Nothing when today was not an automatic night, or its entry was not used."""
        if not self.wired:
            return []
        today = self._today(self.now())
        n = night.read(self.data_dir)
        if n.ny_date != today.isoformat() or n.status not in (night.JUDGING, night.TAKEN, night.ENDED):
            return []
        if first_night.pending(self.data_dir) and first_night.one_entry_used(self.trades_dir, today, self.engines):
            return [ONE_ENTRY]
        return []

    def cap_qty(self, arming: ArmingRecord | None, qty: int) -> int:
        """The first night's one contract."""
        if self._held(arming) and first_night.pending(self.data_dir):
            return first_night.cap(qty)
        return qty
