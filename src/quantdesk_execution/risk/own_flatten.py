"""FLATTEN_NOT_FLAT: a close of the gateway's own that has gone on for `NOT_FLAT_AFTER` with the trade still held.

Its own closes are kill 3, the session's end, the expiry flatten and the close for a silent engine
(`StandingStops`: the engine sent nothing for `engine_silent_s` of the session). Each is tried at every poll until the trade is
flat, and what holds one up (no quote, no bid, a halt, an error, an option whose price steps ran out) is paged without
sound in the owner's quiet hours, or not at all. This is the one page that says the close has not worked, whatever the
reason: once for each start of a close, and on the ringing list (`quiet.RINGS`).

It is a page only: no order, no price and no step of the close depends on it, and a fault in here never stops a poll.

The start is the first poll at which one of these rules applied to the trade, also when that poll had no usable
view of the broker and could send nothing. It is kept with the trade (`Trade.own_flatten_at`), so a restart does not
begin it again; a start that could not be saved is counted from the restart. When none of them applies any more (a kill
lowered below 3, an engine heard again, a new day) nothing is being closed: the start is dropped, a page sent for it is
told to be over, and a later close has a start and a page of its own. A kill file that cannot be read does not say that, nor does a
close of today that is not known, and the count goes on.

What was paged is remembered by this process only, never in the trade's file: a page can die in the memory of the
process that raised it. A process that finds the trade held and the start old enough pages it, whatever an earlier one
did; core holds back the copy of a page that did get out in the same half hour. The other way round, a process that finds
no close due for a trade tells once that a page of an earlier process is over: else core would hold back the page of a
second close in the same half hour.

Nothing is written, and nothing is told as over, before the poll has sent what it owes and every page of it has gone
out (`finish`).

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
        self._paged: dict[str, str] = {}  # trade id -> the start this process has paged
        self._settled: set[str] = set()  # trades this process has seen with no close due: an older page is over
        # what is written when the poll has done its work: ends to tell, pages to note, trades to save
        self._asked: dt.datetime | None = None  # when this poll asked which closes are due
        self._ended: list[Trade] = []
        self._noted: list[Trade] = []
        self._unsaved: list[Trade] = []

    def begin(self) -> None:
        """Before the rules of this poll: which trades they apply to, and since when. Memory only: neither the disk nor
        a pager stands in front of the close."""
        self._asked = self.gw.now()
        for t in self.gw.oms.active():
            try:
                due = self._due(t)
                if due and self._since(t) is None:
                    self._start(t, to_utc_iso(self.gw.now()))
                elif due is False:
                    told = self._paged.pop(t.trade_id, None) is not None
                    if told or (t.trade_id not in self._settled and t.page_no):
                        self._ended.append(t)  # this process told it, or one before it may have
                    self._settled.add(t.trade_id)
                    if t.own_flatten_at:
                        self._start(t, "")
            except Exception as e:  # noqa: BLE001 — a page's clock never stands in front of the close itself
                fault(self.gw, "own_flatten_failed", e)

    def check(self) -> None:
        """At the end of every poll: what is still held `NOT_FLAT_AFTER` later is paged, once for each start. It is judged by when
        `begin` ran, and by now after a poll that did not come so far."""
        now, self._asked = self._asked or self.gw.now(), None
        for t in self.gw.oms.active():
            try:
                since = self._since(t)
                if since is None or t.held <= 0 or now - since < NOT_FLAT_AFTER:
                    continue
                if self._paged.get(t.trade_id) != t.own_flatten_at:
                    page_trade(self.gw, t, FLATTEN_NOT_FLAT)
                    self._paged[t.trade_id] = t.own_flatten_at
                    self._noted.append(t)
            except Exception as e:  # noqa: BLE001 — tried again at the next poll
                fault(self.gw, "own_flatten_failed", e)

    def finish(self) -> None:
        """Last in the poll: what is told as over, and what is written. A save that fails is the trade's next one's."""
        while self._ended:
            with contextlib.suppress(Exception):
                end_trade_page(self.gw, self._ended.pop(0), FLATTEN_NOT_FLAT)
        while self._noted:  # for who reads the trade later; nothing here reads it
            with contextlib.suppress(Exception):
                self.gw.oms.note(self._noted.pop(0), FLATTEN_NOT_FLAT)
        while self._unsaved:
            with contextlib.suppress(Exception):
                self.gw.oms.save(self._unsaved.pop(0))

    def _due(self, t: Trade) -> bool | None:
        """Does the gateway close this trade by itself now? None: not known (its kill file cannot be read, or neither
        the calendar nor the broker's clock says when today's session ends)."""
        gw, close = self.gw, self.gw._close_at()
        if close is not None:
            left = close - gw.now()
            if left <= gw.lim.flat_before_close:
                return True
            if t.option and left <= gw.lim.option_flat_before_close and gw._is_expiry(t.symbol):
                return True
        if t.engine not in gw.engines:
            return None if close is None else False  # of no engine (a delivery): a kill does not close it
        if gw.standing.closes(t):  # its closer's own question, not a copy of it
            return True
        kill = gw.kill.reading(t.engine, gw.market_halt)
        if kill.state is not None and kill.state >= KillState.FLATTEN:
            return True
        return None if kill.unreadable or close is None else False

    def _since(self, t: Trade) -> dt.datetime | None:
        """The kept start; None when there is none, or it is no time, has no zone, or is still to come."""
        try:
            at = dt.datetime.fromisoformat(t.own_flatten_at)
            return at if at <= self.gw.now() else None
        except (ValueError, TypeError):
            return None

    def _start(self, t: Trade, at: str) -> None:
        t.own_flatten_at = at  # kept in memory whatever the disk does
        self._unsaved.append(t)


def fault(gw: Gateway, event: str, e: Exception) -> None:
    """A fault in what only pages is logged, and a log that breaks as well ends no poll."""
    with contextlib.suppress(Exception):
        gw.log(event, error=e.__class__.__name__)


def page_trade(gw: Gateway, t: Trade, code: str) -> bool:
    """A page about one trade that waits for no disk (`OMS._tpage` saves a new number itself). True: the trade has a
    number that is not saved yet. It raises when the page did not go out."""
    new = t.number(gw.oms.trades.values())
    gw.oms.page(f"{code}_T{t.page_no}")
    return new


def end_trade_page(gw: Gateway, t: Trade, code: str) -> None:
    """What `page_trade` told is over: core forgets the page, so the next one with this code is sent at once and not
    only half an hour after the last."""
    if gw.resolve is not None:
        gw.resolve(f"{code}_T{t.page_no}")
