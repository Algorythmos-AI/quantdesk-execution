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
  sell_refused    the broker refused a trade's sell `MAX_SELL_REFUSALS` times in a row: the trade is blocked
                  (`Trade.sell_blocked`, oms/manager.py), whoever asked for the sells (an engine's exits, the
                  gateway's own flatten). The block itself is as before: SELL_REFUSED_REPEATEDLY paged once, the stop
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
                  trade and another trade of that engine already has one that day. It is counted from what is on
                  disk (each trade's `exit_intents`, and the intents themselves, which a start reads back from the
                  journal), so a restart between the two loses nothing. The exit itself goes out as any other.

The gateway calls `poll` once a poll, after the trades are synced and the kill states applied, on this poll's view of
the broker or the last usable one, and `asked` for each engine intent it has matched to a trade, before that intent
runs. A latch file that cannot be written is paged LATCH_UNREADABLE and, while armed, disarms as an unreadable latch
does: a stop that cannot be recorded is never taken as not tripped. Neither call raises: no exit waits on a stop.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final

from quantdesk_core.clock import to_utc_iso
from quantdesk_core.ids import IdError, parse_intent_id

from quantdesk_execution.oms.trades import Trade

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

ENGINE_SILENT: Final = "engine_silent"
EXIT_NOT_FLAT: Final = "exit_not_flat"
SELL_REFUSED: Final = "sell_refused"
HELD_PAST_CLOSE: Final = "held_past_close"
BLIND_EXITS: Final = "blind_exits"
CLOSING: Final = ("exit", "flatten")
BLIND: Final = re.compile(r"EXIT_BLIND(_R\d+)?")  # the engine's code for a blind exit, and for its later attempts


class StandingStops:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self._started = gw.hb.monotonic()  # this process's start, on the heartbeats' clock
        self._session_since: float | None = None  # the first poll that found the session open, on the same clock

    # ---- plumbing --------------------------------------------------------------------------------------------
    def _trip(self, kind: str) -> None:
        """Trip the standing latch `kind` and page it, once: a latch already in force is left as it stands."""
        gw = self.gw
        day = gw.ny_date()
        if kind in gw.latches.active(day):
            return
        gw.latches.trip(kind, day.isoformat(), kind.upper(), gw.now())
        gw._page_once(f"LATCH_{kind.upper()}")

    def _checked(self, check: Callable[[], None]) -> None:
        """Run one stop's check. One that cannot read or write its latch never stops the others or the poll."""
        gw = self.gw
        try:
            check()
        except (OSError, ValueError, TypeError):
            gw._page_once("LATCH_UNREADABLE")
            if gw.arming is not None:
                gw._disarm_for_latch(["latch:unreadable"])

    # ---- each engine intent matched to a trade ----------------------------------------------------------------
    def asked(self, intent: Mapping[str, Any], t: Trade) -> None:
        """An engine's intent for the trade `t`, before it runs and before an exit or flatten is tied to the trade
        (`Trade.exit_intents`): an intent already tied was seen when it was first posted."""
        self._checked(lambda: self._asked(intent, t))

    def _asked(self, intent: Mapping[str, Any], t: Trade) -> None:
        kind = intent["kind"]
        if kind not in CLOSING or intent["intent_id"] in t.exit_intents:
            return
        if not t.exit_asked_at and (kind == "flatten" or int(intent["qty"]) >= t.held):
            t.exit_asked_at = to_utc_iso(self.gw.now())  # saved with the tie, before anything is sent
        day = self.gw.ny_date()
        if (
            BLIND.fullmatch(str(intent["reason_code"]))
            and not self._blind(t, day)  # this trade's first
            and any(self._blind(x, day) for x in self.gw.oms.trades.values() if x is not t and x.engine == t.engine)
        ):
            self._trip(BLIND_EXITS)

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
        self._checked(self._silent_engines)
        self._checked(self._sells_refused)
        if fresh:
            self._checked(self._exits_not_flat)
            self._checked(self._held_past_close)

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
        if any(t.sell_blocked for t in self.gw.oms.active()):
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
