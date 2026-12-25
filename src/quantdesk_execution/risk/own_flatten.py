"""FLATTEN_NOT_FLAT: a close of the gateway's own that has gone on for `NOT_FLAT_AFTER` with the trade still held.

Its own closes are kill 3, the session's end and the expiry flatten. Each is tried at every poll until the trade is
flat, and what holds one up (no quote, no bid, a halt, an error, an option whose price steps ran out) is paged without
sound in the owner's quiet hours, or not at all. This is the one page that says the close has not worked, whatever the
reason: once for each start of a close, and on the ringing list (`quiet.RINGS`).

It is a page only: no order, no price and no step of the close depends on it, and a fault in here never stops a poll.

The start is the first poll at which one of the three rules applied to the trade, also when that poll had no usable
view of the broker and could send nothing. It is kept with the trade (`Trade.own_flatten_at`), so a restart does not
begin it again; a start that could not be saved is counted from the restart. When none of the three applies any more (a
kill lowered below 3, a new day) nothing is being closed: the start is dropped, a page sent for it is told to be over,
and a later close has a start and a page of its own. A kill file that cannot be read does not say that, nor does a
close of today that is not known, and the count goes on.

What was paged is remembered by this process only, never in the trade's file: a page can die in the memory of the
process that raised it. A process that finds the trade held and the start old enough pages it, whatever an earlier one
did; core holds back the copy of a page that did get out in the same half hour."""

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

    def begin(self) -> None:
        """Before the rules of this poll: which trades they apply to, and since when."""
        for t in self.gw.oms.active():
            try:
                due = self._due(t)
                if due and self._since(t) is None:
                    self._start(t, to_utc_iso(self.gw.now()))
                elif due is False and t.own_flatten_at:
                    if self._paged.pop(t.trade_id, None) is not None:
                        end_trade_page(self.gw, t, FLATTEN_NOT_FLAT)
                    self._start(t, "")
            except Exception as e:  # noqa: BLE001 — a page's clock never stands in front of the close itself
                self.gw.log("own_flatten_failed", error=e.__class__.__name__)

    def check(self) -> None:
        """After them: what is still held `NOT_FLAT_AFTER` later is paged, once for each start."""
        for t in self.gw.oms.active():
            try:
                since = self._since(t)
                if since is None or t.held <= 0 or self.gw.now() - since < NOT_FLAT_AFTER:
                    continue
                if self._paged.get(t.trade_id) != t.own_flatten_at:
                    self._page(t)
            except Exception as e:  # noqa: BLE001 — tried again at the next poll
                self.gw.log("own_flatten_failed", error=e.__class__.__name__)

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
        t.own_flatten_at = at  # kept in memory whatever the disk does; the trade's next save writes it too
        with contextlib.suppress(OSError):
            self.gw.oms.save(t)

    def _page(self, t: Trade) -> None:
        page_trade(self.gw, t, FLATTEN_NOT_FLAT)
        self._paged[t.trade_id] = t.own_flatten_at
        with contextlib.suppress(OSError):  # for who reads the trade later; nothing here reads it
            self.gw.oms.note(t, FLATTEN_NOT_FLAT)


def page_trade(gw: Gateway, t: Trade, code: str) -> None:
    """A page about one trade that waits for no disk: its number may have to be saved first (`_tpage`), and when that
    fails the trade has the number all the same, and the page goes out at the second try."""
    try:
        gw.oms._tpage(t, code)
    except Exception:  # noqa: BLE001
        gw.oms._tpage(t, code)


def end_trade_page(gw: Gateway, t: Trade, code: str) -> None:
    """What `page_trade` told is over: core forgets the page, so the next one with this code is sent at once and not
    only half an hour after the last."""
    if gw.resolve is not None:
        gw.resolve(f"{code}_T{t.page_no}")
