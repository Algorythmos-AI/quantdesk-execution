"""FLATTEN_NOT_FLAT: a close of the gateway's own that has gone on for `NOT_FLAT_AFTER` with the trade still held.

Its own closes are kill 3, the session's end, the expiry flatten and the close for a silent engine
(`StandingStops`: the engine sent nothing for `engine_silent_s` of the session). Each is tried at every poll until the trade is
flat, and what holds one up (no quote, no bid, a halt, an error, an option whose price steps ran out) is paged without
sound in the owner's quiet hours, or not at all. This is the one page that says the close has not worked, whatever the
reason: once a trade, and on the ringing list (`quiet.RINGS`).

It is a page only: no order, no price and no step of the close depends on it, and a fault in here never stops a poll.

The start is the first poll at which one of these rules applied to the trade, also when that poll had no usable
view of the broker and could send nothing. It is kept with the trade (`Trade.own_flatten_at`), so a restart does not
begin it again; a start that could not be saved is counted from the restart. When none of them applies any more (a
kill lowered below 3, an engine heard again, a new day) nothing is being closed: the start is dropped, and a later close has its own. A kill
file that cannot be read does not say that, and the count goes on.

Not counted, on purpose: the database rule's closes (`DATABASE_LOST`), which stop at 110 s and have
DATABASE_LOST_NO_STOP for a bare trade; and the closer of a trade that could not be protected (`OMS._give_up`), whose
PROTECT_FAILED_CLOSING and LATCH_UNPROTECTED ring at its start."""

from __future__ import annotations

import contextlib
import datetime as dt
from typing import TYPE_CHECKING, Final

from quantdesk_core.clock import to_utc_iso
from quantdesk_core.kill import KillState

from quantdesk_execution.oms.trades import Trade

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

NOT_FLAT_AFTER: Final = dt.timedelta(seconds=300)
FLATTEN_NOT_FLAT: Final = "FLATTEN_NOT_FLAT"


class OwnFlatten:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw

    def begin(self) -> None:
        """Before the rules of this poll: which trades they apply to, and since when."""
        for t in self.gw.oms.active():
            try:
                due = self._due(t)
                if due and self._since(t) is None:
                    self._start(t, to_utc_iso(self.gw.now()))
                elif due is False and t.own_flatten_at:
                    self._start(t, "")
            except Exception as e:  # noqa: BLE001 — a page's clock never stands in front of the close itself
                self.gw.log("own_flatten_failed", error=e.__class__.__name__)

    def check(self) -> None:
        """After them: what is still held `NOT_FLAT_AFTER` later is paged, once a trade."""
        for t in self.gw.oms.active():
            try:
                since = self._since(t)
                if since is None or t.held <= 0 or self.gw.now() - since < NOT_FLAT_AFTER:
                    continue
                if not any(n[1:2] == [FLATTEN_NOT_FLAT] for n in t.notes):
                    self._told(t)
            except Exception as e:  # noqa: BLE001 — tried again at the next poll
                self.gw.log("own_flatten_failed", error=e.__class__.__name__)

    def _due(self, t: Trade) -> bool | None:
        """Does the gateway close this trade by itself now? None: not known (its kill file cannot be read)."""
        gw, close = self.gw, self.gw._close_at()
        if close is not None:
            left = close - gw.now()
            if left <= gw.lim.flat_before_close:
                return True
            if t.option and left <= gw.lim.option_flat_before_close and gw._is_expiry(t.symbol):
                return True
        if t.engine not in gw.engines:
            return False  # a delivery is of no engine: a kill does not close it (`KillController.apply`)
        if gw.standing._silent(t.engine):  # its closer's own question, not a copy of it
            return True
        kill = gw.kill.reading(t.engine, gw.market_halt)
        if kill.state is not None and kill.state >= KillState.FLATTEN:
            return True
        return None if kill.unreadable else False

    def _since(self, t: Trade) -> dt.datetime | None:
        """The kept start; None when there is none, or it is no time, has no zone, or is still to come."""
        try:
            at = dt.datetime.fromisoformat(t.own_flatten_at)
            return at if at <= self.gw.now() else None
        except (ValueError, TypeError):
            return None

    def _start(self, t: Trade, at: str) -> None:
        t.own_flatten_at = at  # kept in memory whatever the disk does; the trade's next save writes it too
        with contextlib.suppress(OSError):
            self.gw.oms.save(t)

    def _told(self, t: Trade) -> None:
        """Paged before it is noted: a stop between the two pages it again after the restart, never not at all."""
        oms = self.gw.oms
        try:
            oms._tpage(t, FLATTEN_NOT_FLAT)
        except OSError:  # the trade's number could not be saved; it has one now, and the page does not wait for a disk
            oms._tpage(t, FLATTEN_NOT_FLAT)
        with contextlib.suppress(OSError):
            oms.note(t, FLATTEN_NOT_FLAT)
