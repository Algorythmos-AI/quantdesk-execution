"""What a held trade has at the broker, as far as this process KNOWS: pages only.

NO_KNOWN_STOP: for `BARE_AFTER_S` in a row a trade held more lots than the stops known to rest and the sells known to
work have between them. The gateway's other pages for a trade without a stop each name a cause, and leave out the causes
it is working on (an order whose fate is not known, a rate limit, an exit under way); this one asks only whether every
lot is covered.

Known is what a good read of the broker, or its stream, last said of an order of the trade (`Sender._open`), with no
cancel of ours asked for it since. So:

  * the broker lost while the stop was seen resting: known, and silent, also when the broker ends the stop in the dark.
    The first read that comes back decides;
  * a stop that is not on the last list of open orders does not rest, though the positions read after that list failed
    and the gateway has no view to use (`orders`). A lookup by id later than the list is believed;
  * a cancel that does not land: known at every read, later than the ask, that shows the stop resting. When the reads
    end it is not known, because the cancel may have landed;
  * a stop or a sell whose send was not answered, was refused, or was taken and not seen yet; a stop whose cancel was
    asked and that was not read since; a process that has not read the broker since it started: not known.

A sell covers its lots until `SELL_OVER_S` after its own time limit (`OmsConfig.sell_timeout_s`): the gateway takes a
sell back then, so one that is still there is stuck, whatever its price. Its age is counted from its send, over a restart
too, and on the monotonic clock from when this process first saw it: the greater of the two.

What the outbox, the trade's file, its notes and the latches say proves nothing here: they are what the gateway meant to
do. Lots held are what the trade's own book has, or more when the outbox or the stream has a fill the book does not have
yet, less every sale any of them has.

An entry on its way may be filled, and a filled option entry has no stop at all. So one that was sent and has not ended
counts as held, and uncovered, for all it has not bought, from the last look at which something said what it is: a list
of open orders with it, a lookup, or an event of the stream (`_unsaid`). A lookup that says "not found" does not say
that. One known to have ended, known absent (`Resolver.WINDOW`) or refused by the broker is nothing.

The minute runs from the last look that knew every lot covered (monotonic), or from the first look at the trade.

It looks twice in a poll: when the broker has just been read, which shows what the last poll left there, and at the end.
So a stop that is put back between two sells of a close is seen. Pages go out at the end only: a page waits for the disk
(its line in the ledger, the trade's number), and the poll owes the broker its stops and sells first. The minute is kept
in memory; no save, latch or note is asked, and a poll that raises does not skip it (`Gateway.poll`). A trade rings
once, and again only when its entry was known and stops for every lot were known in between; the end of a page is told,
so that core takes the next one at once.

CLOSE_NOT_KNOWN: for `NO_CLOSE_AFTER_S` of this process a trade was held while neither the calendar nor the broker's
clock said when today's session ends, so the gateway cannot close it then. A day the calendar has no session for is
known. CALENDAR_MISSING_TRADE_OPEN tells at once, without sound, that the calendar is missing: the clock may do.

A latch whose page rings (`quiet.listed`) and that stood when this process started is paged once more by it while a trade
is held: the page of the process that tripped it may have died in its memory, and the file says nothing of that. A file
that cannot be read is a latch in force.

No order, price, step or time of the gateway depends on anything here, it makes no call to the broker, and a fault in it
never stops a poll."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from quantdesk_execution.broker.statuses import RESTING, is_resting_protection
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.quiet import listed
from quantdesk_execution.risk.own_flatten import end_trade_page, page_trade
from quantdesk_execution.types import BrokerOrder

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

BARE_AFTER_S: Final = 60.0
SELL_OVER_S: Final = 60.0
NO_KNOWN_STOP: Final = "NO_KNOWN_STOP"
NO_CLOSE_AFTER_S: Final = 300.0
CLOSE_NOT_KNOWN: Final = "CLOSE_NOT_KNOWN"


class TradeWatch:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self._bare: dict[str, float] = {}  # trade id -> the last look that knew every lot covered, else the first look
        self._entries: dict[str, float] = {}  # trade id -> the last look at which something said what its entry is
        self._proof: dict[str, tuple[bool, BrokerOrder | None, BrokerOrder | None]] = {}  # and what said it
        self._rows: dict[str, BrokerOrder] = {}  # the last list of open orders, by our own order id
        self._told: dict[str, Trade] = {}  # paged, and no stop known for every lot since
        self._ended: list[Trade] = []  # their page is over, and that is not told yet
        self._sells: dict[str, float] = {}  # a working sell -> when this process first saw it (monotonic)
        self._off: dict[str, BrokerOrder] = {}  # what was known of an order the last list of open orders does not have
        self._held = False  # the last look found lots
        self._no_close: float | None = None  # since when today's close is not known with a trade held (monotonic)
        self._stood: set[str] | None = None  # the ringing latches in force at the start, until they are paged

    def orders(self, open_orders: list[BrokerOrder]) -> None:
        """The list of open orders has just been read; the reads after it may still fail, and with them the view."""
        self._try(lambda: self._listed(open_orders))

    def look(self, *, read: bool) -> None:
        """At the start of a poll, when the broker has just been read (`read`), or could not be. It writes nothing: a
        disk or a pager that hangs must not hold back what this poll sends."""
        self._try(lambda: self._look(read=read))

    def check(self) -> None:
        """At the end of every poll, one that raised too."""
        self._try(lambda: self._look(read=False))
        self._try(self._ends)
        self._try(self._stops)
        self._try(self._close)
        self._try(self._latches)

    def _try(self, step: Callable[[], None]) -> None:
        try:
            step()
        except Exception as e:  # noqa: BLE001 — a page never stands in front of a poll; tried again at the next
            self.gw.log("trade_watch_failed", error=e.__class__.__name__)

    # ---- NO_KNOWN_STOP -----------------------------------------------------------------------------------------------
    def _listed(self, open_orders: list[BrokerOrder]) -> None:
        on = {o.id for o in open_orders}
        self._off = {i: o for i, o in self.gw.oms.s._open.items() if i not in on}
        self._rows = {o.client_order_id: o for o in open_orders}

    def _look(self, *, read: bool) -> None:
        now, held, self._held = self.gw.monotonic(), set(), False
        for t in self.gw.oms.active():
            try:
                on_its_way, unsaid = self._unsaid(t, now)
                lots, stop, sell = self.lots(t), self._known(t, read, stop=True), self._known(t, read, stop=False)
            except Exception as e:  # noqa: BLE001 — not known, which counts; the other trades are looked at
                self.gw.log("trade_watch_failed", error=e.__class__.__name__)
                on_its_way, unsaid, lots, stop, sell = False, True, 1, 0, 0
            if lots <= 0 and not on_its_way:
                continue
            held.add(t.trade_id)
            self._held = self._held or lots > 0
            if stop >= lots and not unsaid:
                self._over(t.trade_id)
            if stop + sell >= lots:
                self._bare[t.trade_id] = now
            else:
                self._bare.setdefault(t.trade_id, now)
        self._sells = {i: at for i, at in self._sells.items() if i in self.gw.oms.s._open}
        for k in (self._bare.keys() | self._entries.keys() | self._told.keys()) - held:
            self._bare.pop(k, None)
            self._entry_over(k)
            self._over(k)

    def _unsaid(self, t: Trade, now: float) -> tuple[bool, bool]:
        """Is the trade's entry on its way with something still to buy, and did nothing since the last look say so?"""
        s = self.gw.oms.s
        leg = s.ob.legs.get(t.entry_cid)
        # refused by the broker: looked up for a while like a lost one (E5), and nothing all the same
        refused = leg is not None and leg.unresolved and leg.reason.startswith("BROKER_REJECTED_")
        if leg is None or refused or not (leg.unresolved or leg.live) or self._bought(t) >= leg.request.qty:
            self._entry_over(t.trade_id)
            return False, False
        was, proof = self._proof.get(t.trade_id), (leg.unresolved, self._row(leg), s._open.get(leg.broker_id or ""))
        self._proof[t.trade_id] = proof
        found = was is not None and was[0] and not proof[0]  # a lookup by our own id, or the stream, found it
        said = found or any(o is not None and (was is None or o is not was[n]) for n, o in enumerate(proof[1:], 1))
        if said or was is None:
            self._entries[t.trade_id] = now
        return True, not said

    def _entry_over(self, trade_id: str) -> None:
        self._entries.pop(trade_id, None)
        self._proof.pop(trade_id, None)

    def _row(self, leg: Leg) -> BrokerOrder | None:
        o = self._rows.get(leg.cid)
        return o if o is not None and leg.request.same_terms(o) else None

    def _over(self, trade_id: str) -> None:
        t = self._told.pop(trade_id, None)
        if t is not None:
            self._ended.append(t)

    def _ends(self) -> None:
        while self._ended:
            end_trade_page(self.gw, self._ended.pop(0), NO_KNOWN_STOP)

    def _stops(self) -> None:
        for k in list(dict.fromkeys([*self._bare, *self._entries])):
            since = [x[k] for x in (self._bare, self._entries) if k in x]
            # a time since then that reads as negative is not "too soon"
            if k in self._told or all(0 <= self.gw.monotonic() - x < BARE_AFTER_S for x in since):
                continue
            t = self.gw.oms.trades[k]
            self._told[k] = t
            page_trade(self.gw, t, NO_KNOWN_STOP)

    def _known(self, t: Trade, read: bool, *, stop: bool) -> int:
        """For how many lots is a stop of the trade known to rest (`stop`), or a sell of it known to work? `read`: what
        is kept of the orders was read after every cancel asked so far."""
        s, lots = self.gw.oms.s, 0
        for i in self._ids(t, stop=stop):
            o = s._open.get(i)
            if o is None or i in s.gone or self._off.get(i) is o or (i in s.cancel_asked and not read):
                continue
            if is_resting_protection(o) if stop else (o.side == "sell" and o.status in RESTING and not self._stuck(i)):
                lots += o.remaining
        return lots

    def _stuck(self, broker_id: str) -> bool:
        """A sell that should have been taken back `SELL_OVER_S` ago and is still there."""
        gw, now = self.gw, self.gw.monotonic()
        limit = gw.oms.cfg.sell_timeout_s + SELL_OVER_S
        if not 0 <= now - self._sells.setdefault(broker_id, now) < limit:
            return True
        cid = gw.oms.s.ob.by_broker_id.get(broker_id)
        return cid is not None and (gw.now() - gw.oms.s.ob.legs[cid].sent_at).total_seconds() >= limit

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
        sold = {i: int(q) for i, (q, _) in t.sells.items()}
        for i in self._ids(t, stop=True) | self._ids(t, stop=False):
            o = s._done.get(i) or s._open.get(i)
            cid = s.ob.by_broker_id.get(i)
            sold[i] = max(sold.get(i, 0), o.filled_qty if o is not None else 0, s.ob.legs[cid].filled_qty if cid else 0)
        return max(self._bought(t) - sum(sold.values()), 0)

    def _bought(self, t: Trade) -> int:
        entry = self.gw.oms.s.ob.legs.get(t.entry_cid)
        row = self._row(entry) if entry is not None else None
        bought = max(t.filled_qty, entry.filled_qty if entry is not None else 0)
        return max(bought, row.filled_qty if row is not None else 0)

    # ---- CLOSE_NOT_KNOWN ---------------------------------------------------------------------------------------------
    def _close(self) -> None:
        gw = self.gw
        if not self._held or gw._close_at() is not None or (gw._days_ok() and gw._session() is None):
            self._no_close = None
            return
        now = gw.monotonic()
        if self._no_close is None:
            self._no_close = now
        if not 0 <= now - self._no_close < NO_CLOSE_AFTER_S:
            gw._condition(CLOSE_NOT_KNOWN)  # paged once a day while it lasts, and resolved when it ends

    # ---- the latches at the start ------------------------------------------------------------------------------------
    def _latches(self) -> None:
        if self._stood is None:
            self._stood = self._ringing()
        if not self._stood or not (self._held or self.gw._holding()):
            return
        for kind in sorted(self._stood & self._ringing()):
            self.gw._page_once(f"LATCH_{kind.upper()}")  # one this process tripped itself is paged already
        self._stood = set()

    def _ringing(self) -> set[str]:
        """The latches in force whose page rings, one whose file cannot be read among them."""
        kinds = {x.split(":")[0] for x in self.gw.latches.active(self.gw.ny_date())}
        return {k for k in kinds if listed(f"LATCH_{k.upper()}")}
