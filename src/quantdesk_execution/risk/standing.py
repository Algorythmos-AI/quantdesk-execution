"""The standing stops: conditions of an unattended session that end it until the owner has looked.

Each one trips a standing latch of its own (risk/latches.py STANDING), exactly as `unprotected` is tripped: a file,
in force across days until the owner removes it, read through `Latches.active`. From there on nothing here is new:
every entry is refused for the latch (`LATCH_<KIND>`), the poll's latch check disarms the session with the reason
LATCH (a journalled disarm, reported to the api), and an arming is refused (LATCHED) while the file stands. The latch
is paged once, `LATCH_<KIND>`, at the priority that wakes the owner. Exits and protection carry on.

  engine_silent   an engine in `engines` sent no heartbeat for `engine_silent_s` while a trade of its own held shares
                  or contracts. The time runs from its last heartbeat, or from this process's start when it has seen
                  none, and only while the session is open (it starts again at the first poll that finds the session
                  open). It is read on the heartbeats' own monotonic clock (`Heartbeats.monotonic`), never on the
                  wall clock: a wall clock that jumps is not silence. That engine's trades are closed with the
                  collared flatten (`OMS.flatten`, a poll at a time) for as long as the silence lasts. A delivery is
                  the gateway's own trade (engine `execution`): no engine beats for it and it is never sold here.
  exit_not_flat   an engine's exit or flatten of a whole trade (every lot the trade held when it was asked) was
                  first asked `exit_not_flat_s` ago and, in session, the trade still holds. The time runs from the
                  first ask, kept on the trade (`exit_asked_at`); a later ask does not move it. An exit meant to
                  leave lots (a partial) starts nothing; before the entry's fill is booked it is
                  measured against what the entry was sent for. Nothing is sent for it: what the gateway already does for
                  the trade (the stop rested again, a flatten's own tries) carries on. Judged on a fresh view only.
  sell_refused    the broker refused a trade's sell `MAX_SELL_REFUSALS` times with none taken in between, whoever
                  asked for the sells (an engine's exits, the gateway's own flatten). A sell this gateway's own call
                  budget turned away was never asked of the broker: it neither counts nor ends the count
                  (`Trade.broker_sell_refusals`). The block (`Trade.sell_blocked`, oms/manager.py) counts every
                  refusal, the budget's too, and is as before: SELL_REFUSED_REPEATEDLY paged once, the stop
                  put back after every refusal, a flatten still trying a collared sell each BLOCKED_SELL_EVERY.
  held_past_close a trade still holds a position after its session's close: today's protective close
                  (`Gateway._close_at`) has come, or the trade is of an earlier New York day (a close nobody
                  watched: found at the first poll of a later start). Held means the trade's own fills say so and
                  this poll's fresh view of the broker shows the position. It trips also when nothing is armed:
                  there is then no arming to disarm (`Gateway._latches`), and the file refuses the next arming.
  blind_exits     blind exits are counted by trade, for each engine and each New York day. A blind exit is an
                  engine's exit or flatten whose reason code is EXIT_BLIND, or EXIT_BLIND_R<n> for a later attempt:
                  every one of them for one trade is one. An intent the gateway could not match to a trade is not
                  counted (it never reaches `asked`). The latch trips when an engine posts the first blind exit of a
                  trade and another trade of that engine already has one that day. The day's count is kept when the
                  owner removes the file: it does not trip the latch again by itself, and that engine's next blind
                  exit of the day, of any trade, does at once. It is counted from what is on
                  disk (each trade's `exit_intents`, and the intents themselves, which a start reads back from the
                  journal), so a restart between the two loses nothing. The exit itself goes out as any other.

The first-fill closers (F7) are here too. They add no latch of their own: a trade the gateway closes because it could
not keep it protected trips `unprotected`, the latch that already means that.

  * The latch comes first, then the sell; a latch that cannot be written never holds the sell back. Each trade's file
    says which latch it was a reason for and whether that latch stood (`Trade.latched`), for all six, so a start
    counts a fault that never latched, the trade closed or not, and never one the owner has cleared. A mark that
    could not be saved is tried again at the end of every poll until it is.
  * A stop is cancelled for a close only when what is left of the poll holds the cancel, its landing and the sell
    (`_fits`); else the trade waits under its stop and is worked first at the next poll (`ahead`), the oldest try
    first. Once a cancel is out the closer goes on with the trade at every poll. A silent engine's trades are closed
    under the same two rules.
  * A fill with no stop the broker has shown within `first_stop_s` of it, on the broker's own times
    (protect/first_stop.py), is treated as unprotected: the trade is noted STOP_NOT_CONFIRMED_IN_TIME and closed by
    the closer the manager already has for a stop that cannot be kept resting (`OMS._give_up`:
    PROTECT_FAILED_CLOSING, the collared flatten), one try each GIVE_UP_EVERY until it is flat, across restarts.
    The trade is not marked given up: between the tries the manager keeps a stop under it as for any other trade.
    The mark is taken back (STOP_WAS_IN_TIME) only when that stop is found after all, on the broker's proof: it rests
    for every lot held, the broker's own times say it was there in time, and no sell of the trade is on its way. The
    latch and the disarm stand.
    Judged on a fresh view only, once a trade in this process; a trade judged in time is not asked again, and one
    the manager has itself given up is the manager's to close.
  * A trade the manager gave up (more than `max_rerest` tries to rest its stop again, the H1 timer) or that the
    rule above closes trips `unprotected`: the gateway does not stay armed after closing a trade it could not
    protect. While the trade is open the condition holds; once it is closed it has tripped the latch once, and does
    not again.

A latch whose condition still holds is in force again at the next poll after its file was removed, and no arming is
taken before that (`holds`). Only a condition that is over ends with the file; `blind_exits` is an event, not a
condition.

The gateway calls `poll` once a poll, on this poll's view of the broker or the last usable one, after everything the
poll does by itself to protect or close a position (the trades synced, the kill states, the session-end and expiry
flattens, the do-not-exercise sweep) and before it disarms on the latches in force. It calls `asked` for each engine
intent it has matched to a trade, before that intent runs. Before the poll works any trade it calls `ahead`.

After a start, while an engine that holds an open trade has sent this process no heartbeat, no arming is restored or
taken and no entry goes out (LATCHED, unpaged for UNHEARD_QUIET_S): `engine_silent` counts from the start, and a
restart would otherwise buy a silent engine ten more minutes.

Neither call raises: no exit waits on a stop. Each check of `poll` stands alone. One that fails is logged
(`standing_check_failed`, the check and the class of the error), the others run at that poll, and it is asked again at
the next. Within the first-fill rule each trade stands alone too, and so does its closer: a close that fails is logged
and paged the same way and tried again. What a failure of a check does:
  * a latch file that cannot be written (OSError, ValueError, TypeError) is paged LATCH_UNREADABLE and, while armed,
    disarms as an unreadable latch does: a stop that cannot be recorded is never taken as not tripped. It is owed:
    tried at every poll, and until it stands no arming is taken and no entry goes out (LATCHED).
    A trade held on its own books past its exit's time or its session's close refuses entries on any view (`_overtime`).
  * any other failure is paged STANDING_CHECK_FAILED, once while any check goes on failing (a condition, DAMPED).
    When it is the broker's own answer that kept the check from judging (a refused read), nothing else is done. Any
    other is a stop that is not being checked, and disarms as a fault does.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final

from quantdesk_core.clock import to_utc_iso
from quantdesk_core.ids import IdError, parse_intent_id
from quantdesk_core.safety import DisarmReason

from quantdesk_execution.broker.base import BrokerError
from quantdesk_execution.oms.manager import GIVE_UP_EVERY, MAX_SELL_REFUSALS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.protect.first_stop import found_in_time, stop_in_time
from quantdesk_execution.risk.latches import STANDING
from quantdesk_execution.types import BrokerOrder, Position

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

ENGINE_SILENT: Final = "engine_silent"
EXIT_NOT_FLAT: Final = "exit_not_flat"
SELL_REFUSED: Final = "sell_refused"
HELD_PAST_CLOSE: Final = "held_past_close"
BLIND_EXITS: Final = "blind_exits"
UNPROTECTED: Final = "unprotected"  # the existing latch (risk/latches.py): what the first-fill closers trip
CLOSING: Final = ("exit", "flatten")
BLIND: Final = re.compile(r"EXIT_BLIND(_R\d+)?")  # the engine's code for a blind exit, and for its later attempts
# the name of the first-fill rule's check, its closer included; the other checks bear their latch's name
FIRST_STOPS: Final = "first_stops"
CLOSER: Final = "closer"  # in the log; kept as `closer:<trade>`, for each trade its closer fails on
FAILED: Final = "STANDING_CHECK_FAILED"  # the page while a check goes on failing
OWED: Final = "owed_latches"  # the check that writes a latch that could not be written
CLOSERS_AHEAD: Final = "closers_ahead"  # the closers' trades worked before any other
UNHEARD_QUIET_S: Final = 120.0  # so long after the start an arming waits unpaged for an engine's first heartbeat
CLOSE_CALLS: Final = 5  # two position reads, the stop's read, the cancel and the sell, each taken to last as a read
CANCEL_GUESS_S: Final = 1.0  # a cancel's landing, until this process has waited for one
LATE: Final = "STOP_NOT_CONFIRMED_IN_TIME"  # the note on a trade whose first stop the broker did not show in time
FOUND: Final = "STOP_WAS_IN_TIME"  # the note that takes it back: the broker shows that stop after all, by its own times


def _late(t: Trade) -> bool:
    said = [n[1] for n in t.notes if n[1:2] in ([LATE], [FOUND])]
    return said[-1:] == [LATE]


def _found_since(t: Trade) -> bool:
    """The manager found a stop of the trade that was lost (STOP_FOUND_LATE) after the trade was marked late."""
    said = [n[1] for n in t.notes if n[1:2] in ([LATE], ["STOP_FOUND_LATE"])]
    return LATE in said and said[-1] != LATE


class StandingStops:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self._started = gw.hb.monotonic()  # this process's start, on the heartbeats' clock
        self._session_since: float | None = None  # the first poll that found the session open, on the same clock
        # each check that failed when it was last asked: the class of its error, and whether FAILED is its page
        self._failing: dict[str, tuple[str, bool]] = {}
        # the latches whose condition held when it was last judged (`_all_found`), file or no file
        self._holding: set[str] = set()
        self._stop_in_time: set[str] = set()  # trades whose first stop was judged in time (F7), in this process
        # latches that could not be written, tried again at every poll; in this process only: every one was found on a
        # trade, and is on that trade's file for a later start (`Trade.latched`)
        self._owed: dict[str, None] = {}
        # the marks each trade's file is known to carry; the others are saved again at every poll (`_save_marks`)
        self._on_file = {t.trade_id: dict(t.latched) for t in gw.oms.trades.values()}
        # the closers' trades: when each was last gone on with, those left under their stop for want of time (and why
        # they are closed), those gone on with at this poll (`_close`)
        self._tried: dict[str, float] = {}
        self._waiting: dict[str, str] = {}
        self._gone_on: set[str] = set()
        self._own_tried: set[str] = set()
        gw.oms.unprotected = self.given_up

    # ---- plumbing --------------------------------------------------------------------------------------------
    def _trip(self, kind: str) -> None:
        """Trip the standing latch `kind` and page it, once: a latch already in force is left as it stands. Asked at
        every poll that finds the condition (`_all_found`), so a file removed meanwhile is back; an event trips it
        once."""
        gw = self.gw
        day = gw.ny_date()
        if kind in gw.latches.active(day):
            self._owed.pop(kind, None)
            return
        self._owed[kind] = None
        gw.latches.trip(kind, day.isoformat(), kind.upper(), gw.now())
        del self._owed[kind]
        gw._page_once(f"LATCH_{kind.upper()}")

    def _found(self, t: Trade, kind: str) -> None:
        """A fault of the trade `t` that `kind` latches for: on the trade's file first, then the latch, then that it
        stood. Raises what the latch raised: it is then owed, and the trade's file says so to a later start."""
        if kind not in t.latched:
            self._mark(t, kind, stood=False)
        try:
            self._trip(kind)
        except Exception:
            self._mark(t, kind, stood=False)  # it stood once, was cleared, and could not be written again
            raise
        self._mark(t, kind, stood=True)

    def _mark(self, t: Trade, kind: str, *, stood: bool) -> None:
        """On the trade's file: the latch it was a reason for, and whether that latch stood."""
        if t.latched.get(kind) is stood:
            return
        t.latched[kind] = stood
        self._save(t)

    def _save(self, t: Trade) -> None:
        """The latch is what counts, and it is tried whatever becomes of this: never raises."""
        with contextlib.suppress(Exception):
            self.gw.oms.save(t)  # one the disk refuses is the manager's to write again (`OMS.save_again`, every poll)
            self._on_file[t.trade_id] = dict(t.latched)

    def _save_marks(self) -> None:
        """Every mark not known to be on its trade's file, whoever made it (`OMS._sell_refused` too), until it is: a
        start knows only what the files say. At the end of the poll's checks: it stands before no sell and no close."""
        for t in list(self.gw.oms.trades.values()):
            if t.latched != self._on_file.get(t.trade_id, {}):
                self._save(t)

    def _all_found(self, trades: list[Trade], kind: str) -> None:
        """The condition of `kind` holds for `trades`: each one is marked, whatever becomes of the latch."""
        fault: Exception | None = None
        for t in trades:
            self._holding.add(kind)
            try:
                self._found(t, kind)
            except Exception as e:  # noqa: BLE001 — told once every trade is marked
                fault = e
        if fault is not None:
            raise fault

    def given_up(self, t: Trade) -> None:
        """A trade the gateway could not protect: before it is sold for it (`OMS.unprotected`, and a late first stop
        here), or at the end of the gateway's own count of polls with no stop (`Gateway._count_unprotected`). Never
        raises: the sell goes out, and the other trades are counted, whatever becomes of the latch."""
        try:
            try:
                self._found(t, UNPROTECTED)
            except (OSError, ValueError, TypeError):
                self._unwritable()
        except Exception:  # noqa: BLE001 — as in `asked`
            with contextlib.suppress(Exception):
                self.gw._page_once("LATCH_UNREADABLE")

    def _unwritable(self) -> None:
        """A latch that could not be read or written: told and disarmed on as an unreadable latch."""
        self.gw._page_once("LATCH_UNREADABLE")
        if self.gw.arming is not None:
            self.gw._disarm_for_latch(["latch:unreadable"])

    def _checked(self, name: str, check: Callable[[], None]) -> None:
        """Run one check of the poll. Whatever it raises stops neither the other checks nor the poll. A check that
        did not come to its end does not say that its latch's condition is over."""
        held = name in self._holding
        self._holding.discard(name)
        try:
            check()
        except Exception as e:  # noqa: BLE001 — see the module's text: told, and never in the way of the poll
            if held:
                self._holding.add(name)
            with contextlib.suppress(Exception):
                self._failed(name, e)
        else:
            self._failing.pop(name, None)

    def _failed(self, name: str, e: Exception) -> None:
        gw, unwritable = self.gw, isinstance(e, (OSError, ValueError, TypeError))
        self._still_failing(name, e, paged=not unwritable)
        if unwritable:
            self._unwritable()
        elif not isinstance(e, BrokerError) and gw.arming is not None:
            if str(DisarmReason.LATCH) not in gw.disarmed:
                gw.latch_fault = True  # a fault, not a loss: said so beside every refusal until the next arming
            gw.disarm(DisarmReason.LATCH)

    def _still_failing(self, name: str, e: Exception, *, paged: bool) -> None:
        """Logged once while it lasts, and again when the error is of another class."""
        now = (type(e).__name__, paged)
        if self._failing.get(name) != now:
            self._failing[name] = now
            self.gw.log("standing_check_failed", check=name.partition(":")[0], error=now[0])

    def holds(self) -> bool:
        """The condition of a standing latch held when it was last judged. An arming is then refused (LATCHED,
        `Gateway.pre_arm_codes`) with its file or without: a poll reads the arming before it judges, and a file removed
        while its condition holds is back only at that poll's end. Reads only; never raises."""
        return self._faulty() or self._unheard()

    def _faulty(self) -> bool:
        return bool(self._holding) or self._not_stood() or self._bare()

    def _bare(self) -> bool:
        """A trade has had no stop for as many polls as trip `unprotected` (`Gateway._count_unprotected`)."""
        return any(n >= self.gw.lim.unprotected_polls_latch for n in self.gw._unprotected.values())

    def _not_stood(self) -> bool:
        """A latch is owed: it could not be written, or a fault found on a trade waits for the poll that trips it."""
        return bool(self._owed) or any(False in list(t.latched.values()) for t in list(self.gw.oms.trades.values()))

    def _unheard(self) -> bool:
        """An engine that holds an open trade has sent this process no heartbeat."""
        gw = self.gw
        return any(gw.hb.age_s(e) is None and any(t.held > 0 for t in gw.oms.active(e)) for e in gw.engines)

    def entry_codes(self) -> list[str]:
        """What refuses every entry beside the latches in force: a latch that is owed, an engine that holds a trade and
        has not been heard since this process started, or a trade out of its time (`_overtime`). Reads only; never
        raises."""
        return ["LATCHED"] if self._not_stood() or self._unheard() or self._overtime() else []

    def _overtime(self) -> bool:
        """A trade still held by its own books, `exit_not_flat_s` after its exit was asked or after its session's close.
        The latch and its disarm wait for a view that was read; an entry does not, however long the reads fail. What
        cannot be told refuses it too."""
        try:
            return any(t.held > 0 and (self._not_flat(t) or self._past_close(t)) for t in self.gw.oms.active())
        except Exception:  # noqa: BLE001 — the entry gate is never broken by a stop
            return True

    def _not_flat(self, t: Trade) -> bool:
        limit = dt.timedelta(seconds=self.gw.lim.exit_not_flat_s)
        return bool(t.exit_asked_at) and self.gw.now() - dt.datetime.fromisoformat(t.exit_asked_at) >= limit

    def _past_close(self, t: Trade) -> bool:
        close = self.gw._close_at()
        return t.date < self.gw.ny_date().isoformat() or (close is not None and self.gw.now() >= close)

    def starting(self, codes: list[str]) -> bool:
        """An arming refused with `codes` waits unpaged: all that refuses it is an engine not heard yet, and this
        process started less than UNHEARD_QUIET_S ago."""
        gw = self.gw
        if codes != ["LATCHED"] or self._faulty() or not self._unheard() or gw.database_lost.owed:
            return False  # the last: the lost database's latch is not on disk yet, and says LATCHED too
        if gw.hb.monotonic() - self._started >= UNHEARD_QUIET_S:
            return False
        try:
            return not gw.latches.active(gw.ny_date())
        except (OSError, ValueError):
            return False

    # ---- each engine intent matched to a trade ----------------------------------------------------------------
    def asked(self, intent: Mapping[str, Any], t: Trade) -> None:
        """An engine's intent for the trade `t`, before it runs and before an exit or flatten is tied to the trade
        (`Trade.exit_intents`): an intent already tied was seen when it was first posted. Never raises: whatever
        goes wrong here, the engine's exit runs."""
        try:
            try:
                self._asked(intent, t)
            except (OSError, ValueError, TypeError):
                self._unwritable()
        except Exception as e:  # noqa: BLE001 — no exit waits on a stop; told as a latch that could not be kept
            with contextlib.suppress(Exception):
                self.gw.log("standing_check_failed", check="asked", error=type(e).__name__)
            with contextlib.suppress(Exception):
                self.gw._page_once("LATCH_UNREADABLE")

    def _asked(self, intent: Mapping[str, Any], t: Trade) -> None:
        kind = intent["kind"]
        if kind not in CLOSING or intent["intent_id"] in t.exit_intents:
            return
        # before the entry's fill is booked the whole trade is what the entry was sent for
        if not t.exit_asked_at and (kind == "flatten" or int(intent["qty"]) >= (t.held or t.qty)):
            t.exit_asked_at = to_utc_iso(self.gw.now())  # saved with the tie, before anything is sent
        day = self.gw.ny_date()
        if BLIND.fullmatch(str(intent["reason_code"])) and any(
            self._blind(x, day) for x in self.gw.oms.trades.values() if x is not t and x.engine == t.engine
        ):
            # this trade's first trips it. A later one finds it in force, or trips it again after a removal
            self._found(t, BLIND_EXITS)

    def _blind(self, t: Trade, day: dt.date) -> bool:
        """An exit or flatten tied to the trade `t` was blind and is of the New York day `day` (the day in its id,
        which the gateway checked against its own when the intent was posted)."""
        for iid in t.exit_intents:
            doc = self.gw.intents.get(iid)
            if doc is None or not BLIND.fullmatch(str(doc.get("reason_code"))):
                continue
            try:
                if parse_intent_id(iid)[1] == day:
                    return True
            except IdError:
                continue
        return False

    # ---- the closers' time ------------------------------------------------------------------------------------
    def _unfinished(self, t: Trade) -> bool:
        """The cancel of the trade's stop was asked, for a sell that has not gone out, and the stop is held back for
        it: the closer goes on with the trade at every poll."""
        return bool(t.stop_broker_id) and t.exit_hold_stop == t.stop_broker_id and self.gw.oms._hold_active(t)

    def _fits(self) -> bool:
        """What is left of this poll holds a trade's position and stop read, its stop's cancel asked and seen to land,
        the position read again and the sell, at the times the broker has just taken: the slowest read of this poll's
        view, and the longest of the last waits for a cancel."""
        gw = self.gw
        if gw.oms.deadline is None:
            return True
        read = max((s for _, s in gw._view_reads), default=0.0)
        cancel = max(gw.oms.s.cancel_took, default=CANCEL_GUESS_S)
        return (gw.oms.deadline - gw.now()).total_seconds() >= CLOSE_CALLS * read + cancel

    def _close(self, t: Trade, why: str, *, ahead: bool = False) -> None:
        """Go on with closing the trade `t`, or leave it under its stop for the next poll, where it is worked before
        any other (`ahead`). Its stop is never cancelled with too little of the poll left to follow with the sell; a
        trade that has waited its turn is gone on with whatever is left, or a slow broker would never see a sell."""
        gw = self.gw
        if t.trade_id in self._gone_on or gw.oms._working_sell(t) is not None:
            return  # a sell of it works: the manager follows it
        if not (ahead or not t.stop_broker_id or self._unfinished(t) or self._fits()):
            self._waiting.setdefault(t.trade_id, why)
            return
        self._waiting.pop(t.trade_id, None)
        self._gone_on.add(t.trade_id)
        self._tried[t.trade_id] = gw.hb.monotonic()
        if why == ENGINE_SILENT:
            gw.oms.flatten_isolated(t, "ENGINE_SILENT", gw.positions, gw.open_orders)
        else:
            t.give_up_at = ""  # its minute is over, or its last try is not: the manager's own closer goes now
            gw.oms._give_up(t, gw.positions, gw.open_orders)

    def own_close(self, t: Trade, why: str, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """The close of `t` by kill 3, the session's end or the expiry rule (`why`), at every poll until it is flat: once
        a poll while its stop is taken away for it. A stop rested after a try that sent nothing stays for that poll."""
        oms = self.gw.oms
        if t.trade_id in self._own_tried and t.stop_broker_id and oms._working_sell(t) is None:
            return
        if why == "KILL_3":
            oms.flatten_isolated(t, "KILL_3", positions, open_orders)
        elif why == "SESSION_END":
            oms.flatten_isolated(t, "SESSION_END", positions, open_orders)
        else:  # the expiry rule; a new reason needs its own branch and a name in `COUNTED`, and closes the trade till then
            oms.flatten_isolated(t, "EXPIRY_FLAT", positions, open_orders)

    def _in_turn(self, trades: list[Trade]) -> list[Trade]:
        """The oldest try first, so no trade without a buyer keeps another from its sell."""
        return sorted(trades, key=lambda t: self._tried.get(t.trade_id, float("-inf")))

    def ahead(self) -> None:
        """Before the poll works any trade: the closers' trades whose stop has ended for a sell not sent yet (`protect`
        would rest a new one once the hold is over, only for the closer to cancel it again); a late trade's or a silent
        engine's also while the cancel is on its way, and the first of those that waited for time at the last poll.
        Never raises."""
        self._gone_on, self._own_tried = set(), set()
        self._checked(CLOSERS_AHEAD, self._ahead)

    def _ahead(self) -> None:
        waiting, self._waiting = self._waiting, {}
        oms = self.gw.oms
        outage = oms.s.outage
        # an engine's own exit is not looked at: it goes on when the engine posts it again
        asked = [
            t
            for t in oms.active()
            if t.exit_hold_stop
            and (t.stop_broker_id == t.exit_hold_stop or (not t.stop_broker_id and outage.follows(t.trade_id)))
        ]
        why_own = {t.trade_id: self.gw.own_close(t) for t in asked}
        due = [t for t in asked if why_own[t.trade_id] or _late(t) or self.closes(t)]
        # with the lease store lost, or a stop that its rule took off the trade: only the gateway's own closes, which that
        # rule leaves to it (`DatabaseLost._close`). It has the late trades and a silent engine's to itself
        mine = [t for t in due if why_own[t.trade_id] or (t.stop_broker_id and not outage.lost())]
        ended = {t.trade_id for t in mine if oms.awaited_stop_ended(t)}
        own = {i: why_own[i] for i in ended}
        trades = self._in_turn(
            [t for t in oms.active() if self._to_close(t, own=bool(own.get(t.trade_id)), ended=t.trade_id in ended)]
        )
        going = [t for t in trades if self._unfinished(t) or t.trade_id in ended]
        going += [t for t in trades if t.trade_id in waiting and t not in going][:1]
        if ended:
            self._first_stops_go_first()
        for t in going:
            oms._book_known(t)  # `sync` comes later in the poll: what the journal knows as sold is not sold again here
            if t.held <= 0:
                continue
            if why := own.get(t.trade_id):
                self.own_close(t, why, self.gw.positions, self.gw.open_orders)
                self._gone_on.add(t.trade_id)
                self._own_tried.add(t.trade_id)
            else:
                self._close_late(t, ahead=True) if _late(t) else self._close(t, ENGINE_SILENT, ahead=True)
                if why_own.get(t.trade_id):  # kill 3 too: it leaves the stop rested after this try alone in this poll
                    self._own_tried.add(t.trade_id)

    def _first_stops_go_first(self) -> None:
        """A trade just filled that never had a stop gets it before another's early sell takes the poll's time."""
        gw = self.gw
        for t in gw.oms.active():
            pos = gw.positions.get(t.symbol)
            if t.stop_broker_id or t.stop_cid or t.protect_cids or t.exit_cids or pos is None or pos.qty <= 0:
                continue
            with contextlib.suppress(Exception):  # the poll's own pass over the trades tries it again, and tells
                gw.oms.sync(t, gw.positions, gw.open_orders)

    def _to_close(self, t: Trade, *, own: bool, ended: bool) -> bool:
        """The trade is still one a closer here goes on with."""
        if t.held <= 0 or t.state not in ("open", "exiting") or self.gw.oms._working_sell(t) is not None:
            return False
        return own or (ended or self._due(t) if _late(t) else self.closes(t))

    # ---- each poll -------------------------------------------------------------------------------------------
    def poll(self, *, fresh: bool) -> None:
        """`fresh`: the account was read at this poll (otherwise the last usable view stands)."""
        self._checked(OWED, self._still_owed)
        self._checked(FIRST_STOPS, lambda: self._first_stops(fresh=fresh))
        self._checked(ENGINE_SILENT, self._silent_engines)
        self._checked(SELL_REFUSED, self._sells_refused)
        if fresh:
            # like the latch's own count (`Gateway._count_unprotected`): never on a view that was not read
            self._checked(UNPROTECTED, self._closed_unprotected)
            self._checked(EXIT_NOT_FLAT, self._exits_not_flat)
            self._checked(HELD_PAST_CLOSE, self._held_past_close)
        self._tried = {k: v for k, v in self._tried.items() if k in self.gw.oms.trades and self.gw.oms.trades[k].active}
        self._cleared()
        self.unjudged()

    def unjudged(self) -> None:
        """At every poll, one that could judge nothing (no usable view) too: the marks not yet saved, and the page of
        the checks that go on failing. One that was not asked at this poll is not said to be well again."""
        self._save_marks()
        if any(paged for _, paged in self._failing.values()):
            self.gw._condition(FAILED)

    def _cleared(self) -> None:
        """A latch the owner cleared, its condition over: its page is resolved, and a second episode the same day is
        paged again. One whose condition still holds was tripped again just now, and is not."""
        gw = self.gw
        try:
            standing = gw.latches.active(gw.ny_date())
        except (OSError, ValueError):
            return
        lasting = {*standing, *self._holding, *self._owed, *([UNPROTECTED] if self._bare() else [])}
        for kind in STANDING:
            code = f"LATCH_{kind.upper()}"
            if code in gw._paged and not {kind, f"{kind}:unreadable"} & lasting:
                gw._paged.discard(code)
                if gw.resolve is not None:
                    gw.resolve(code)

    def _first_stops(self, *, fresh: bool) -> None:
        fault: Exception | None = None
        active = {f"{CLOSER}:{t.trade_id}" for t in self.gw.oms.active()}
        for name in [n for n in self._failing if n.startswith(f"{CLOSER}:") and n not in active]:
            del self._failing[name]  # closed, by whichever closer
        for t in self._in_turn(self.gw.oms.active()):
            try:
                self._first_stop(t, fresh=fresh)
            except Exception as e:  # noqa: BLE001 — one trade's failure never keeps another from its closer
                if fault is None or isinstance(fault, BrokerError):  # one not the broker's says more: it is told
                    fault = e
        if fault is not None:
            raise fault

    def _first_stop(self, t: Trade, *, fresh: bool) -> None:
        gw = self.gw
        now = gw.now()
        # a trade whose sell ended after the poll that followed it stays `exiting`, its stop put back: judged and
        # closed as an open one. While a sell of it works the manager follows that sell, and nothing is added
        left = t.state == "exiting" and gw.oms._working_sell(t) is None
        if not (t.state == "open" or left) or t.held <= 0:
            return
        late = _late(t)
        # while the broker's order list has not been read since the start (`OMS.unread`), a stop it did not show is not
        # known to have come late: not judged yet
        known = t.trade_id not in self._stop_in_time and t.trade_id not in gw.oms.unread
        if fresh and not late and not t.protect_given_up and known:
            verdict = stop_in_time(gw.oms, t, now, gw.lim.first_stop_s)
            if verdict:
                self._stop_in_time.add(t.trade_id)
            elif verdict is False:
                t.latched.setdefault(UNPROTECTED, False)  # saved with the note: neither is ever there alone
                gw.oms.note(t, LATE)  # on the trade's file: a restart goes on closing it
                late = True
        elif (
            late
            and fresh
            and t.trade_id not in gw.oms.unread  # while it is, a sell may be out unseen
            and _found_since(t)
            and found_in_time(gw.oms, t, gw.lim.first_stop_s)
        ):
            self._stop_in_time.add(t.trade_id)
            t.give_up_at = ""  # the closer's minute ends with the mark: a trade given up later is closed at once
            gw.oms.note(t, FOUND)  # nothing more is sold for it; the latch and the disarm stand
            late = False
        if late:
            self.given_up(t)  # before the sell, and never in its way
            if self._due(t):
                self._close_late(t)

    def _due(self, t: Trade) -> bool:
        """A late trade's next try: a minute after the last one, or at once while that one is not finished."""
        last = dt.datetime.fromisoformat(t.give_up_at) if t.give_up_at else None
        return last is None or self.gw.now() - last >= GIVE_UP_EVERY or self._unfinished(t)

    def _close_late(self, t: Trade, *, ahead: bool = False) -> None:
        # the manager's own closer, one try each GIVE_UP_EVERY until the trade is flat. Between the tries the manager
        # keeps a stop under the trade as for any other (the trade is not marked given up)
        try:
            self._close(t, LATE, ahead=ahead)
        except Exception as e:  # noqa: BLE001 — one trade's failure (a lost lease) never stops the poll
            # one with a page of its own (LEASE_NOT_HELD) is paged as that; it disarms nothing by itself: the trade it
            # could not close trips `unprotected`
            code = getattr(e, "code", None)
            self._still_failing(f"{CLOSER}:{t.trade_id}", e, paged=code is None)
            if code is not None:
                self.gw._page_once(code)
        else:
            self._failing.pop(f"{CLOSER}:{t.trade_id}", None)

    def _still_owed(self) -> None:
        """The latches that could not be written, and those a trade's file says were not when a process ended."""
        fault: Exception | None = None
        for kind in list(self._owed):
            try:
                self._trip(kind)
            except Exception as e:  # noqa: BLE001 — one latch's fault never keeps another from being tried
                fault = e
        for t in list(self.gw.oms.trades.values()):
            for kind in [k for k, stood in t.latched.items() if not stood]:
                try:
                    self._found(t, kind)
                except Exception as e:  # noqa: BLE001 — as above
                    fault = e
        if fault is not None:
            raise fault

    def _closed_unprotected(self) -> None:
        today = self.gw.ny_date().isoformat()
        for t in list(self.gw.oms.trades.values()):
            if not (t.protect_given_up or _late(t)):
                continue
            still = t.active and t.held > 0  # still open: the condition holds, and a file removed meanwhile is back
            if still:
                self._holding.add(UNPROTECTED)
            if still or (t.date == today and not t.latched.get(UNPROTECTED)):
                self._found(t, UNPROTECTED)

    def _silent(self, engine: str) -> bool:
        """The engine has sent nothing for `engine_silent_s` of the open session."""
        gw = self.gw
        if self._session_since is None or not gw._in_session():
            return False
        mono, age = gw.hb.monotonic(), gw.hb.age_s(engine)
        silent = min(mono - self._started if age is None else age, mono - self._session_since)
        return silent >= gw.lim.engine_silent_s

    def closes(self, t: Trade) -> bool:
        """The gateway closes the trade `t` by itself because its engine is silent. Also what `OwnFlatten` counts and
        `Gateway._own_close_due` leaves to it: a trade of no engine (a delivery) is closed by no silence."""
        return t.engine in self.gw.engines and self._silent(t.engine)

    def _silent_engines(self) -> None:
        gw = self.gw
        if not gw._in_session():
            self._session_since = None
            return
        if self._session_since is None:
            self._session_since = gw.hb.monotonic()
        fault: Exception | None = None
        held = [t for e in gw.engines if self._silent(e) for t in gw.oms.active(e) if t.held > 0]
        try:  # the latch first, for every trade; one that cannot be written never holds a close back
            self._all_found(held, ENGINE_SILENT)
        except Exception as e:  # noqa: BLE001 — told once the trades are closed
            fault = e
        for t in self._in_turn(held):
            self._close(t, ENGINE_SILENT)
        if fault is not None:
            raise fault

    def _exits_not_flat(self) -> None:
        if self.gw._in_session():
            self._all_found([t for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)], EXIT_NOT_FLAT)

    def _sells_refused(self) -> None:
        # the third refusal itself is on the trade's file (`OMS._sell_refused`) and tripped by `_still_owed`; this is
        # the condition, for as long as it lasts, its file removed or not
        for t in self.gw.oms.active():
            if t.broker_sell_refusals >= MAX_SELL_REFUSALS and self.gw.oms._working_sell(t) is None:
                self._holding.add(SELL_REFUSED)
                self._found(t, SELL_REFUSED)

    def _held_past_close(self) -> None:
        def at_the_broker(t: Trade) -> bool:
            pos = self.gw.positions.get(t.symbol)
            return pos is not None and pos.qty > 0

        held = [t for t in self.gw.oms.active() if t.held > 0 and self._past_close(t) and at_the_broker(t)]
        self._all_found(held, HELD_PAST_CLOSE)
