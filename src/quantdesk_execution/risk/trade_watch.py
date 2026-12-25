"""What a held trade has at the broker, as far as this process KNOWS: pages only.

NO_KNOWN_STOP: for `BARE_AFTER_S` in a row a trade held lots while no stop was known to rest for them and no sell of it
was known to work. The gateway's other pages for a trade without a stop each name a cause, and leave out the causes it
is working on (an order whose fate is not known, a rate limit, an exit under way); this one asks only whether the trade
is covered.

Known is what a good read of the broker, or its stream, last said of an order of the trade (`Sender._open`), with no
cancel of ours asked for it since. So:

  * the broker lost while the stop was seen resting: known, and silent;
  * a stop or a sell whose send was not answered, was refused, or was taken and not seen yet; a stop whose cancel was
    asked, whatever came of it; a process that has not read the broker since it started: not known.

What the outbox, the trade's file, its notes and the latches say proves nothing here: they are what the gateway meant to
do. A stop of any size is a stop (STOP_UNDERSIZED tells one that is too small). Lots are what the trade's own book has,
or more when the outbox or the stream has a fill the book does not have yet, less every sale any of them has.

It looks twice in a poll: when the broker has just been read, which shows what the last poll left there, and at the end.
So a stop that is put back between two sells of a close is seen. The minute runs on the monotonic clock and is kept in
memory; no save, latch or note is asked, and a poll that raises does not skip it (`Gateway.poll`). A trade rings once,
and again only when a stop was known in between; the end of a page is told, so that core takes the next one at once.

No order, price, step or time of the gateway depends on anything here, it makes no call to the broker, and a fault in it
never stops a poll."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from quantdesk_execution.broker.statuses import RESTING, is_resting_protection
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.risk.own_flatten import end_trade_page, page_trade

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

BARE_AFTER_S: Final = 60.0
NO_KNOWN_STOP: Final = "NO_KNOWN_STOP"


class TradeWatch:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self._bare: dict[str, float] = {}  # trade id -> since when nothing is known to cover it (monotonic)
        self._told: dict[str, Trade] = {}  # paged, and no stop known since

    def look(self) -> None:
        """The broker has just been read, or could not be."""
        self._try(self._look)

    def check(self) -> None:
        """At the end of every poll, one that raised too."""
        self._try(self._look)
        self._try(self._stops)

    def _try(self, step: Callable[[], None]) -> None:
        try:
            step()
        except Exception as e:  # noqa: BLE001 — a page never stands in front of a poll; tried again at the next
            self.gw.log("trade_watch_failed", error=e.__class__.__name__)

    # ---- NO_KNOWN_STOP -----------------------------------------------------------------------------------------------
    def _look(self) -> None:
        now, held = self.gw.monotonic(), set()
        for t in self.gw.oms.active():
            try:
                lots, stop, sell = self.lots(t) > 0, self._known(t, stop=True), self._known(t, stop=False)
            except Exception as e:  # noqa: BLE001 — not known, which counts; the other trades are looked at
                self.gw.log("trade_watch_failed", error=e.__class__.__name__)
                lots, stop, sell = True, False, False
            if not lots:
                continue
            held.add(t.trade_id)
            if stop:
                self._over(t.trade_id)
            if stop or sell:
                self._bare.pop(t.trade_id, None)
            else:
                self._bare.setdefault(t.trade_id, now)
        for k in (self._bare.keys() | self._told.keys()) - held:
            self._bare.pop(k, None)
            self._over(k)

    def _over(self, trade_id: str) -> None:
        t = self._told.pop(trade_id, None)
        if t is not None:
            end_trade_page(self.gw, t, NO_KNOWN_STOP)

    def _stops(self) -> None:
        for k, since in list(self._bare.items()):
            # a time since then that reads as negative is not "too soon"
            if k in self._told or 0 <= self.gw.monotonic() - since < BARE_AFTER_S:
                continue
            t = self.gw.oms.trades[k]
            self._told[k] = t
            page_trade(self.gw, t, NO_KNOWN_STOP)

    def _known(self, t: Trade, *, stop: bool) -> bool:
        """Is a stop of the trade known to rest (`stop`), or a sell of it known to work?"""
        s = self.gw.oms.s
        for i in self._ids(t, stop=stop):
            o = s._open.get(i)
            if o is None or i in s.cancel_asked or i in s.gone:
                continue
            if is_resting_protection(o) if stop else (o.side == "sell" and o.status in RESTING and o.remaining > 0):
                return True
        return False

    def _ids(self, t: Trade, *, stop: bool) -> set[str]:
        """The broker's ids of the trade's stops, or of its other sells."""
        legs = self.gw.oms.s.ob.legs
        cids = t.protect_cids if stop else t.exit_cids
        ids = {x.broker_id for c in cids if (x := legs.get(c)) is not None and x.broker_id}
        return ids | {t.stop_broker_id} if stop and t.stop_broker_id else ids

    def lots(self, t: Trade) -> int:
        """What the trade holds: its book, or what the outbox and the stream know that is not booked yet (nothing is
        booked while no view of the broker can be used)."""
        s = self.gw.oms.s
        entry = s.ob.legs.get(t.entry_cid)
        bought = max(t.filled_qty, entry.filled_qty if entry is not None else 0)
        sold = {i: int(q) for i, (q, _) in t.sells.items()}
        for i in self._ids(t, stop=True) | self._ids(t, stop=False):
            o = s._done.get(i) or s._open.get(i)
            cid = s.ob.by_broker_id.get(i)
            sold[i] = max(sold.get(i, 0), o.filled_qty if o is not None else 0, s.ob.legs[cid].filled_qty if cid else 0)
        return max(bought - sum(sold.values()), 0)
