"""What a held trade has at the broker, as far as this process KNOWS: pages only.

NO_KNOWN_STOP: for `BARE_AFTER_S` in a row a trade held more lots than the stops known to rest and the sells known to
work have between them. The gateway's other pages for a trade without a stop each name a cause, and leave out the causes
it is working on (an order whose fate is not known, a rate limit, an exit under way); this one asks only whether every
lot is covered.

Known is what a good read of the broker, or its stream, last said of an order of the trade (`Sender._open`), with no
cancel of ours asked for it since. So:

  * the broker lost while the stop was seen resting: known, and silent, also when the broker ends the stop in the dark.
    The first read that comes back decides;
  * what the last list of open orders says of an order counts, though the positions read after that list failed and the
    gateway has no view to use (`orders`): one that is not on it, or no longer rests there, covers nothing, and one that
    is there for fewer lots covers those. A lookup by id later than the list is believed;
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
So a stop that is put back between two sells of a close is seen. Pages go out at the end only, and what is written goes
last (`finish`): a page has its line in the ledger, a new number of a trade has its save, and the poll owes the broker
its stops and sells first. No save, latch or note is asked before a page, and a poll that raises does not skip it
(`Gateway.poll`). A trade rings once, and again only when its entry was known and stops for every lot were known in
between; the end of a page is told, so that core takes the next one at once. A process tells it once for a trade at its
first look that knows a stop for every lot: the page may be one of the process before it.

The minute is kept in memory, and since when a trade is bare in a small file as well (`bare_times`), for a gateway that
starts again faster than a minute. Delivered stock that is in no trade is counted too (`loose_stock`).

CLOSE_NOT_KNOWN: for `NO_CLOSE_AFTER_S` of this process a trade was held while neither the calendar nor the broker's
clock said when today's session ends, so the gateway cannot close it then. A day the calendar has no session for is
known. CALENDAR_MISSING_TRADE_OPEN tells at once, without sound, that the calendar is missing: the clock may do.

CANNOT_CLOSE: for `NO_SALE_AFTER_S` in a row a trade was held while no sale could have been sent, whoever asks for one: a
poll found that the lease is not ours, or no view of the broker it may act on (after which it raises BROKER_VIEW_STALE),
or ended before it knew. One reason may follow the other. One poll that could sell, or nothing held, ends it. LEASE_LOST
and BROKER_VIEW_STALE tell the same at once, without sound: most losses are short. It says nothing of the stop, which
may rest. Since when is kept beside the time of a bare trade, for a gateway that starts again and again.

A latch whose page rings (`quiet.listed`) and that stood when this process started is paged once more by it while a trade
is held: the page of the process that tripped it may have died in its memory, and the file says nothing of that. A file
that cannot be read is a latch in force. LATCH_UNPROTECTED is about a trade without a stop: a start that knows a stop
for every lot does not page it, and from there the minute of NO_KNOWN_STOP tells what comes.

No order, price, step or time of the gateway depends on anything here, it makes no call to the broker, and a fault in it
never stops a poll."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from quantdesk_execution.broker.statuses import RESTING, is_resting_protection
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.quiet import listed
from quantdesk_execution.risk.bare_times import BARE_AFTER_S, NO_KNOWN_STOP, BareTimes
from quantdesk_execution.risk.loose_stock import LooseStock
from quantdesk_execution.risk.own_flatten import end_trade_page, fault, page_trade
from quantdesk_execution.types import BrokerOrder

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

SELL_OVER_S: Final = 60.0
NO_CLOSE_AFTER_S: Final = 300.0
CLOSE_NOT_KNOWN: Final = "CLOSE_NOT_KNOWN"
NO_SALE_AFTER_S: Final = 300.0
CANNOT_CLOSE: Final = "CANNOT_CLOSE"


class TradeWatch:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self._bare: dict[str, float] = {}  # trade id -> the last look that knew every lot covered, else the first look
        self._heard: set[str] = set()  # the entries something spoke of in this poll
        self._entries: dict[str, float] = {}  # trade id -> the last look at which something said what its entry is
        self._proof: dict[str, tuple[bool, BrokerOrder | None, BrokerOrder | None]] = {}  # and what said it
        self._rows: dict[str, BrokerOrder] = {}  # the last list of open orders, by our own order id
        self._told: dict[str, Trade] = {}  # paged, and no stop known for every lot since
        self._ended: list[Trade] = []  # their page is over, and that is not told yet
        self._sells: dict[str, float] = {}  # a working sell -> when this process first saw it (monotonic)
        # an order known before the last list of open orders, and what that list says of it (None: it is not there)
        self._older: dict[str, tuple[BrokerOrder, BrokerOrder | None]] = {}
        self._settled: set[str] = set()  # this process has seen them covered, or gone: an older page is over
        self._unsaved: list[Trade] = []  # their new number is not saved yet
        self._held = False  # the last look found lots
        self._stops_only = True  # and a known stop for every one of them, with nothing on its way
        self._stopped: dict[str, int] = {}  # how many lots of a symbol have a known stop
        self._now_bare: dict[str, float] = {}  # what it found bare, and since when
        self._no_close: float | None = None  # since when today's close is not known with a trade held (monotonic)
        self._can_sell = False  # this poll found the lease ours and a view it may act on
        self._no_sale: float | None = None  # since when no poll did, with a trade held (monotonic)
        self._could_sell = False  # some poll of this process did
        self._sale_told = False  # and what a process before it paged is told as over
        self._stood: set[str] | None = None  # the ringing latches in force at the start, until they are paged
        self.times = BareTimes(gw)
        self.loose = LooseStock(gw, self.times, self.lots)

    def orders(self, open_orders: list[BrokerOrder]) -> None:
        """The list of open orders has just been read; the reads after it may still fail, and with them the view."""
        self._try(lambda: self._listed(open_orders))

    def look(self, *, read: bool) -> None:
        """At the start of a poll, when the broker has just been read (`read`), or could not be. It writes nothing: a
        disk or a pager that hangs must not hold back what this poll sends."""
        self._try(lambda: self._look(read=read))

    def may_sell(self, yes: bool) -> None:
        """Could this poll send a sale? Asked where it decides that; one that ends before it could not."""
        self._can_sell = yes

    def check(self) -> None:
        """At the end of every poll, one that raised too: the pages. The one that reads a file is the last."""
        self._try(lambda: self._look(read=False))
        self._heard = set()
        self._try(self._stops)
        self._try(self._close)
        self._try(self._sale)
        self._try(self._latches)
        self._try(self.loose.check)

    def finish(self) -> None:
        """Last in the poll: what is told as over, and what is written."""
        self._try(self._ends)
        self._try(self._sale_ends)
        self._try(self._stops)  # a trade whose last page had to end first
        self._try(self.loose.finish)
        self._try(self._saves)
        no_sale = {} if self._no_sale is None else {CANNOT_CLOSE: self._no_sale}
        self._try(lambda: self.times.keep({**self._now_bare, **self.loose.since, **no_sale}))

    def _try(self, step: Callable[[], None]) -> None:
        try:
            step()
        except Exception as e:  # noqa: BLE001 — a page never stands in front of a poll; tried again at the next
            fault(self.gw, "trade_watch_failed", e)

    # ---- NO_KNOWN_STOP -----------------------------------------------------------------------------------------------
    def _listed(self, open_orders: list[BrokerOrder]) -> None:
        on = {o.id: o for o in open_orders}
        self._older = {i: (o, on.get(i)) for i, o in self.gw.oms.s._open.items()}
        self._rows = {o.client_order_id: o for o in open_orders}

    def _look(self, *, read: bool) -> None:
        now, held, self._held = self.gw.monotonic(), set(), False
        self._stops_only, self._stopped, self._now_bare = True, {}, {}
        for t in self.gw.oms.active():
            try:
                on_its_way, unsaid = self._unsaid(t, now)
                lots, stop, sell = self.lots(t), self._known(t, read, stop=True), self._known(t, read, stop=False)
            except Exception as e:  # noqa: BLE001 — not known, which counts; the other trades are looked at
                fault(self.gw, "trade_watch_failed", e)
                on_its_way, unsaid, lots, stop, sell = False, True, 1, 0, 0
            if lots <= 0 and not on_its_way:
                continue
            held.add(t.trade_id)
            self._held = self._held or lots > 0
            self._stopped[t.symbol] = self._stopped.get(t.symbol, 0) + stop
            if stop >= lots and not unsaid:
                self._over(t.trade_id)
            else:
                self._stops_only = False
            if stop + sell >= lots:
                self._bare[t.trade_id] = now
            else:
                self._bare.setdefault(t.trade_id, self.times.start(t.trade_id, now))
            since = [self._bare[t.trade_id]] if stop + sell < lots else []
            since += [self._entries[t.trade_id]] if unsaid and t.trade_id in self._entries else []
            if since:
                self._now_bare[t.trade_id] = min(since)
        self._sells = {i: at for i, at in self._sells.items() if i in self.gw.oms.s._open}
        for k in (self._bare.keys() | self._entries.keys() | self._told.keys()) - held:
            self._bare.pop(k, None)
            self._entry_over(k)
            self._over(k)

    def _unsaid(self, t: Trade, now: float) -> tuple[bool, bool]:
        """Is the trade's entry on its way with something still to buy, and did nothing in this poll say so?"""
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
        if said:
            self._entries[t.trade_id] = now
            self._heard.add(t.trade_id)  # by the first look: the second one of the poll hears nothing new
        elif was is None:
            self._entries[t.trade_id] = self.times.start(t.trade_id, now)
        return True, t.trade_id not in self._heard

    def _entry_over(self, trade_id: str) -> None:
        self._entries.pop(trade_id, None)
        self._proof.pop(trade_id, None)

    def _row(self, leg: Leg) -> BrokerOrder | None:
        o = self._rows.get(leg.cid)
        return o if o is not None and leg.request.same_terms(o) else None

    def _over(self, trade_id: str) -> None:
        told, t = self._told.pop(trade_id, None), self.gw.oms.trades.get(trade_id)
        if told is not None or (trade_id not in self._settled and t is not None and t.page_no):
            self._ended.append(told or t)  # type: ignore[arg-type]  # this process told it, or one before it may have
        self._settled.add(trade_id)

    def _ends(self) -> None:
        while self._ended:
            end_trade_page(self.gw, self._ended.pop(0), NO_KNOWN_STOP)

    def _saves(self) -> None:
        while self._unsaved:
            t = self._unsaved.pop(0)
            with contextlib.suppress(Exception):  # the trade's next save writes it too
                self.gw.oms.save(t)

    def _stops(self) -> None:
        ending = {t.trade_id for t in self._ended}  # core takes their next page only when the last one is over
        for k in list(dict.fromkeys([*self._bare, *self._entries])):
            if k in ending:
                continue
            since = [x[k] for x in (self._bare, self._entries) if k in x]
            # a time since then that reads as negative is not "too soon"
            if k in self._told or all(0 <= self.gw.monotonic() - x < BARE_AFTER_S for x in since):
                continue
            t = self.gw.oms.trades[k]
            try:
                if page_trade(self.gw, t, NO_KNOWN_STOP):
                    self._unsaved.append(t)
                self._told[k] = t  # it went out
            except Exception as e:  # noqa: BLE001 — tried again at the next poll; the other trades have theirs
                fault(self.gw, "trade_watch_failed", e)

    def _known(self, t: Trade, read: bool, *, stop: bool) -> int:
        """For how many lots is a stop of the trade known to rest (`stop`), or a sell of it known to work? `read`: what
        is kept of the orders was read after every cancel asked so far."""
        s, lots = self.gw.oms.s, 0
        for i in self._ids(t, stop=stop):
            o = s._open.get(i)
            if o is None or i in s.gone or (i in s.cancel_asked and not read) or (not stop and self._stuck(i)):
                continue
            lots += min(self._covers(x, stop=stop) for x in (o, self._listed_as(i, o)))
        return lots

    def _listed_as(self, broker_id: str, o: BrokerOrder) -> BrokerOrder | None:
        """What the last list of open orders says of an order, while what is kept of it (`o`) is older than that list."""
        was, row = self._older.get(broker_id, (None, None))
        return row if was is o else o

    @staticmethod
    def _covers(o: BrokerOrder | None, *, stop: bool) -> int:
        if o is None:
            return 0
        works = is_resting_protection(o) if stop else o.side == "sell" and o.status in RESTING
        return o.remaining if works else 0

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
        sold = {i: t.told(i) for i in {*t.sells, *t.unpriced}}
        for i in self._ids(t, stop=True) | self._ids(t, stop=False):
            cid = s.ob.by_broker_id.get(i)
            seen = (s._done.get(i) or s._open.get(i), self._older.get(i, (None, None))[1])
            fills = [o.filled_qty for o in seen if o is not None]
            sold[i] = max(sold.get(i, 0), *fills, s.ob.legs[cid].filled_qty if cid else 0)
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

    # ---- CANNOT_CLOSE ------------------------------------------------------------------------------------------------
    def _sale(self) -> None:
        can, self._can_sell = self._can_sell, False
        self._could_sell = self._could_sell or can
        if can or not self._held:
            self._no_sale = None
            return
        now = self.gw.monotonic()
        if self._no_sale is None:
            self._no_sale = self.times.start(CANNOT_CLOSE, now)
        if not 0 <= now - self._no_sale < NO_SALE_AFTER_S:
            self.gw._condition(CANNOT_CLOSE)  # as CLOSE_NOT_KNOWN

    def _sale_ends(self) -> None:
        """What this process paged ends as any condition does. A page of one before it would hold back the next one for
        the rest of its half hour: told once, with a trade held, whatever is kept (one that died may have taken its time
        out of the file and not told the end)."""
        if self._held and self._could_sell and not self._sale_told and not self.times.first:
            self._sale_told = True
            if self.gw.resolve is not None:
                self.gw.resolve(CANNOT_CLOSE)

    # ---- the latches at the start ------------------------------------------------------------------------------------
    def _latches(self) -> None:
        if self._stood is None:
            self._stood = self._ringing()
        if not self._stood or not (self._held or self.gw._holding()):
            return
        stood = self._stood & self._ringing()
        if self._every_lot_stopped():
            stood.discard("unprotected")
        for kind in sorted(stood):
            self.gw._page_once(f"LATCH_{kind.upper()}")  # one this process tripped itself is paged already
        self._stood = set()

    def _every_lot_stopped(self) -> bool:
        """A known stop for every lot of every trade, and for every position the broker showed."""
        return self._stops_only and all(
            0 <= p.qty <= self._stopped.get(symbol, 0) for symbol, p in self.gw.positions.items()
        )

    def _ringing(self) -> set[str]:
        """The latches in force whose page rings, one whose file cannot be read among them."""
        kinds = {x.split(":")[0] for x in self.gw.latches.active(self.gw.ny_date())}
        return {k for k in kinds if listed(f"LATCH_{k.upper()}")}
