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
                  leave lots (a partial) starts nothing. Nothing is sent for it: what the gateway already does for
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

  * A fill with no stop the broker has shown within `first_stop_s` of it, on the broker's own times
    (protect/first_stop.py), is treated as unprotected: the trade is noted STOP_NOT_CONFIRMED_IN_TIME and closed by
    the closer the manager already has for a stop that cannot be kept resting (`OMS._give_up`:
    PROTECT_FAILED_CLOSING, the collared flatten), one try each GIVE_UP_EVERY until it is flat, across restarts.
    The trade is not marked given up: between the tries the manager keeps a stop under it as for any other trade.
    Judged on a fresh view only, once a trade in this process; a trade judged in time is not asked again, and one
    the manager has itself given up is the manager's to close.
  * A trade the manager gave up (more than `max_rerest` tries to rest its stop again, the H1 timer) or that the
    rule above closes trips `unprotected` at the next poll with a fresh view: the gateway does not stay armed after
    closing a trade it could not protect. While the trade is open the condition holds; once it is closed it has
    tripped the latch once, and does not again. One already closed before this process started is not counted again.

A latch whose condition still holds is in force again at the next poll after its file was removed, and no arming is
taken before that (`holds`). Only a condition that is over ends with the file; `blind_exits` is an event, not a
condition.

The gateway calls `poll` once a poll, on this poll's view of the broker or the last usable one, after everything the
poll does by itself to protect or close a position (the trades synced, the kill states, the session-end and expiry
flattens, the do-not-exercise sweep) and before it disarms on the latches in force. It calls `asked` for each engine
intent it has matched to a trade, before that intent runs.

Neither call raises: no exit waits on a stop. Each check of `poll` stands alone. One that fails is logged
(`standing_check_failed`, the check and the class of the error), the others run at that poll, and it is asked again at
the next. Within the first-fill rule each trade stands alone too, and so does its closer: a close that fails is logged
and paged the same way and tried again. What a failure of a check does:
  * a latch file that cannot be written (OSError, ValueError, TypeError) is paged LATCH_UNREADABLE and, while armed,
    disarms as an unreadable latch does: a stop that cannot be recorded is never taken as not tripped.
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
from quantdesk_execution.protect.first_stop import stop_in_time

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
LATE: Final = "STOP_NOT_CONFIRMED_IN_TIME"  # the note on a trade whose first stop the broker did not show in time


def _late(t: Trade) -> bool:
    return any(n[1:2] == [LATE] for n in t.notes)


class StandingStops:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self._started = gw.hb.monotonic()  # this process's start, on the heartbeats' clock
        self._session_since: float | None = None  # the first poll that found the session open, on the same clock
        # each check that failed when it was last asked: the class of its error, and whether FAILED is its page
        self._failing: dict[str, tuple[str, bool]] = {}
        # the latches whose condition held when it was last judged (`_trip` was asked for it), file or no file
        self._holding: set[str] = set()
        self._stop_in_time: set[str] = set()  # trades whose first stop was judged in time (F7), in this process
        # trades given up that `unprotected` was tripped for; one closed before this start is not counted again
        self._given_up = {
            t.trade_id for t in gw.oms.trades.values() if (t.protect_given_up or _late(t)) and not t.active
        }

    # ---- plumbing --------------------------------------------------------------------------------------------
    def _trip(self, kind: str, *, holds: bool = True) -> None:
        """Trip the standing latch `kind` and page it, once: a latch already in force is left as it stands. Asked at
        every poll that finds the condition (`holds`), so a file removed meanwhile is back; an event trips it once."""
        gw = self.gw
        if holds:
            self._holding.add(kind)
        day = gw.ny_date()
        if kind in gw.latches.active(day):
            return
        gw.latches.trip(kind, day.isoformat(), kind.upper(), gw.now())
        gw._page_once(f"LATCH_{kind.upper()}")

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
        bare = any(n >= self.gw.lim.unprotected_polls_latch for n in self.gw._unprotected.values())
        return bool(self._holding) or bare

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
        except Exception:  # noqa: BLE001 — no exit waits on a stop; told as a latch that could not be kept
            with contextlib.suppress(Exception):
                self.gw._page_once("LATCH_UNREADABLE")

    def _asked(self, intent: Mapping[str, Any], t: Trade) -> None:
        kind = intent["kind"]
        if kind not in CLOSING or intent["intent_id"] in t.exit_intents:
            return
        if not t.exit_asked_at and (kind == "flatten" or int(intent["qty"]) >= t.held):
            t.exit_asked_at = to_utc_iso(self.gw.now())  # saved with the tie, before anything is sent
        day = self.gw.ny_date()
        if BLIND.fullmatch(str(intent["reason_code"])) and any(
            self._blind(x, day) for x in self.gw.oms.trades.values() if x is not t and x.engine == t.engine
        ):
            # this trade's first trips it. A later one finds it in force, or trips it again after a removal
            self._trip(BLIND_EXITS, holds=False)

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

    # ---- each poll -------------------------------------------------------------------------------------------
    def poll(self, *, fresh: bool) -> None:
        """`fresh`: the account was read at this poll (otherwise the last usable view stands)."""
        self._checked(FIRST_STOPS, lambda: self._first_stops(fresh=fresh))
        self._checked(ENGINE_SILENT, self._silent_engines)
        self._checked(SELL_REFUSED, self._sells_refused)
        if fresh:
            # like the latch's own count (`Gateway._count_unprotected`): never on a view that was not read
            self._checked(UNPROTECTED, self._closed_unprotected)
            self._checked(EXIT_NOT_FLAT, self._exits_not_flat)
            self._checked(HELD_PAST_CLOSE, self._held_past_close)
        if any(paged for _, paged in self._failing.values()):
            self.gw._condition(FAILED)  # one not asked at this poll is still failing

    def _first_stops(self, *, fresh: bool) -> None:
        fault: Exception | None = None
        active = {f"{CLOSER}:{t.trade_id}" for t in self.gw.oms.active()}
        for name in [n for n in self._failing if n.startswith(f"{CLOSER}:") and n not in active]:
            del self._failing[name]  # closed, by whichever closer
        for t in list(self.gw.oms.active()):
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
        if fresh and not late and not t.protect_given_up and t.trade_id not in self._stop_in_time:
            verdict = stop_in_time(gw.oms, t, now, gw.lim.first_stop_s)
            if verdict:
                self._stop_in_time.add(t.trade_id)
            elif verdict is False:
                gw.oms.note(t, LATE)  # on the trade's file: a restart goes on closing it
                late = True
        last = dt.datetime.fromisoformat(t.give_up_at) if t.give_up_at else None
        if late and (last is None or now - last >= GIVE_UP_EVERY):
            # the manager's own closer, one try each GIVE_UP_EVERY until the trade is flat. Between the tries
            # the manager keeps a stop under the trade as for any other (the trade is not marked given up)
            try:
                gw.oms._give_up(t, gw.positions, gw.open_orders)
            except Exception as e:  # noqa: BLE001 — one trade's failure (a lost lease) never stops the poll
                # one with a page of its own (LEASE_NOT_HELD) is paged as that; it disarms nothing by itself: the
                # trade it could not close trips `unprotected`
                code = getattr(e, "code", None)
                self._still_failing(f"{CLOSER}:{t.trade_id}", e, paged=code is None)
                if code is not None:
                    gw._page_once(code)
            else:
                self._failing.pop(f"{CLOSER}:{t.trade_id}", None)

    def _closed_unprotected(self) -> None:
        for t in list(self.gw.oms.trades.values()):
            if not (t.protect_given_up or _late(t)):
                continue
            still = t.active and t.held > 0  # still open: the condition holds, and a file removed meanwhile is back
            if still or t.trade_id not in self._given_up:
                self._trip(UNPROTECTED, holds=still)
                self._given_up.add(t.trade_id)  # only once the latch stands: a failed write is tried again

    def _silent_engines(self) -> None:
        gw = self.gw
        mono = gw.hb.monotonic()
        if not gw._in_session():
            self._session_since = None
            return
        if self._session_since is None:
            self._session_since = mono
        for engine in gw.engines:
            held = [t for t in gw.oms.active(engine) if t.held > 0]
            if not held:
                continue
            age = gw.hb.age_s(engine)
            silent = min(mono - self._started if age is None else age, mono - self._session_since)
            if silent < gw.lim.engine_silent_s:
                continue
            for t in held:  # the close first: it never waits on the latch file
                gw.oms.flatten_isolated(t, "ENGINE_SILENT", gw.positions, gw.open_orders)
            self._trip(ENGINE_SILENT)

    def _exits_not_flat(self) -> None:
        gw = self.gw
        if not gw._in_session():
            return
        now, limit = gw.now(), dt.timedelta(seconds=gw.lim.exit_not_flat_s)
        for t in gw.oms.active():
            if t.exit_asked_at and t.held > 0 and now - dt.datetime.fromisoformat(t.exit_asked_at) >= limit:
                self._trip(EXIT_NOT_FLAT)
                return

    def _sells_refused(self) -> None:
        if any(t.broker_sell_refusals >= MAX_SELL_REFUSALS for t in self.gw.oms.active()):
            self._trip(SELL_REFUSED)

    def _held_past_close(self) -> None:
        gw = self.gw
        today, close = gw.ny_date().isoformat(), gw._close_at()
        closed = close is not None and gw.now() >= close
        for t in gw.oms.active():
            if t.held <= 0 or not (closed or t.date < today):
                continue
            pos = gw.positions.get(t.symbol)
            if pos is not None and pos.qty > 0:
                self._trip(HELD_PAST_CLOSE)
                return
