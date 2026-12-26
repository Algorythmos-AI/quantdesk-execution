# Ported from trading-lab-research@96b66c09 src/wt/oms/manager.py (+ multi.py, options.py); changes: one manager for stocks and options driven by intents, OTO entries, H1, option stop re-rest, never adopts, late fills reopen.
"""The order manager: one trade per entry intent, kept protected at the broker until it is flat.

Rules kept from production, whatever is asked:
  * The trade file is saved before an order is sent and after every change; every send has its own client id.
    An entry is never sent without its file. Past that, a file the disk will not take never stops the work that
    protects or closes the lots (F4, `OMS.save`): the trade goes on from memory, paged, and is written again later.
  * One resting protective sell per trade, two only after a lost sell of a part. Every exit runs: cancel each stop -> CONFIRM the cancel (an error
    or a 404 is not a confirmation) -> sell only the trade's own lots -> if the sell does not fill in time, cancel,
    confirm, and re-protect. An exit whose stop cancel cannot be confirmed holds the stop back for `exit_hold_s`
    (DEC-0071) so the next ask sells instead of cancelling a fresh stop. After the hold a close of the gateway's own
    that is still due tries its sell once before a new stop is rested (`StandingStops.ahead`).
  * A raised stop is cancel, confirm, then a new stop (an OTO leg cannot be replaced); a stop is never lowered.
  * The stop goes in before any bookkeeping (#713), and a flat position read while the trade's own fills say it holds
    shares, with no sell of the trade's filled, is a lagging read: the trade is not closed on it (#713, #717).
  * Protection that cannot be rested is paged and the position is closed (C2); the trade is still managed (#635).
  * Nothing exits into a halt (H6). A market order is a flatten's last resort only, never in a halt and never in the
    opening minute.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Protocol

from quantdesk_core.clock import ET, to_utc_iso
from quantdesk_core.ids import CLIENT_ORDER_ID_RE, client_order_id

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.budget import (
    EXIT_CALLS,
    NO_HELD_READS,
    PARTIAL_CALLS,
    RESIZE_CALLS,
    SEND_RESERVE,
    STOP_CALLS,
    TAIL_CALLS,
)
from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.lease.lease import LeaseError
from quantdesk_execution.oms.sender import NOT_SENT, SECOND_STOP_CALLS, SELL_CALLS, Sender
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.outbox.adopt import lost_orders, request_of
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import MIN_LOOKUPS, PROTECT_WINDOW, WINDOW
from quantdesk_execution.outbox.store import Leg, leg_seq
from quantdesk_execution.protect.orders import collared_sell_price, sell_request, stop_request
from quantdesk_execution.protect.stocks import stop_leg
from quantdesk_execution.risk.guard import exit_codes
from quantdesk_execution.types import BrokerOrder, OrderRequest, Position, Quote

FLATTEN_WAIT = dt.timedelta(minutes=5)
MAX_SELL_REFUSALS = 3
LAST_CALL = dt.timedelta(minutes=5)
GIVE_UP_EVERY = dt.timedelta(seconds=60)
# A trade whose sells are blocked (MAX_SELL_REFUSALS) sends no discretionary exit, but a flatten (kill 3, session end,
# expiry, a protection given up) still tries one collared limit sell this often: a block must never let an option
# expire unsold, and a broker that keeps refusing must never make it a loop of sends.
BLOCKED_SELL_EVERY = dt.timedelta(seconds=30)
STOP_LIMIT_GRACE = dt.timedelta(seconds=10)
# How long a stop's cancel that was asked once keeps the trade's held calls while the broker still shows the stop
# resting. Past it the cancel is taken as lost (one fresh read first): held calls are room no other traffic can use,
# and a cancel that never lands must not keep them until the trade closes.
CANCEL_OVERDUE_S = 180.0
LATE_REFUSED_S = dt.timedelta(seconds=30)  # how long a refused cancel of an order shown late is asked at every poll
FOLLOW_AFTER_S = 2.0  # a cancel not seen landed at once is read back with a held call this long after it was asked
READ_REFUSED_S = dt.timedelta(seconds=10)  # how long a read the broker refuses is asked at every poll (`_asked`)
READ_REFUSED_EVERY = dt.timedelta(seconds=30)  # and how far apart after that
# FP-1: a sale whose price is not told for this long is paged, once a trade
FILL_PRICE_WAIT = dt.timedelta(seconds=60)
ENTRY_PRICE_SHOWN = "ENTRY_PRICE_SHOWN"  # FP-2: the entry's price is the position's average, not told by its order yet
# A remembered stop move whose cancel was not taken (refused, a 429, the read before it failing) waits before the
# next try: 5 s, doubled each time, 60 s at most. It is upkeep; it never crowds a flatten out of the budget.
MOVE_BACKOFF_S = 5.0
MOVE_BACKOFF_MAX_S = 60.0
FLATTEN_QUIET_S = 60.0  # no remembered stop move is tried for this long after any flatten was asked
MOVE_NOTE_EVERY_S = 300.0  # a remembered move that waits for the budget is noted again this often
MOVE_PAGE_AFTER_S = 600.0  # and paged once (a warning) when it has waited longer than this, the trade open
DATABASE_LOST = "DATABASE_LOST"  # DB-6: the reason of a close made because the lease store is lost
HELD_DATABASE_LOST = "EXIT_DEFERRED_DATABASE_LOST"  # DB-3: no sell sent, there was no time left to undo it
# DB-3: from a part's last check to its trade back under one stop for every lot, all before the cut-off: the rest's stop,
# the sell, a poll's own reads (4) twice, the sell's cancel, that confirmed, the short stop read, its cancel, that
# confirmed, the full stop. And the sell's own time (10 s) with two waits between polls (4 s each).
# Counted from the first missed renewal
PART_BACK = (16, 18.0, True)
# after an order-list read for entries, the next one not before (the last repeats)
ENTRY_LIST_S = (5.0, 10.0, 20.0, 30.0)
ENTRY_LIST_FRESH_S = 60.0  # and from the start again when none was read for this long
READ_AGAIN = dt.timedelta(seconds=30)  # a sell whose end only the order list told is asked for by its id this often
# an order a closed trade left at the broker is cancelled and looked at again after these (the last repeats)
LEFT_S = (4.0, 4.0, 10.0, 15.0)
GONE_VIEWS_S = 30.0  # a stop the broker took is gone by the views alone: longer than any view is used for
PART_STOPS_TRY_S = 10.0  # a second stop of a trade (a lost sell of a part) is tried this often
RESIZE_SHORT_MAX_S = 15.0  # a stop for fewer lots than held is resized again within this, whatever the tries
# LF-1: a stop's cancel is confirmed, and the broker calls its lots free only some seconds later. The position is read
# again this often, for at most so many looks a try and never for longer than they take with no read counted: 3 s, and
# 8 s at the LONG_TRIES tries after a trade's first. The lots have no stop meanwhile, so a lot that is never called free
# costs the long time twice and not at every try. The long ones may go past the poll's own 5 s.
LOOK_EVERY_S = 0.5
LOOKS, LOOKS_LONG = 6, 16
LONG_TRIES = 2
LOOK_TURN = dt.timedelta(
    seconds=30
)  # a trade that waits for its turn to look past the poll's time, and does not ask again
LOTS_NOT_FREE = "EXIT_LOTS_NOT_FREE"
# VA-1: a close acts on a view for up to 30 s (gateway.py, SNAPSHOT_MAX_AGE_S). After that, with the list of open orders
# gone, nobody follows its sell, calls it back or rests the stop. A stop is taken away only on a view younger than the
# first, and the sell goes out only on one younger than the second.
STOP_VIEW_S = 12.0
SELL_VIEW_S = 12.0
SELL_VIEW_READS = 4  # the reads a close makes between the view and its sell
HELD_BACK_FOR = dt.timedelta(minutes=2)  # that a close was held back for the view's age counts for its next tries
LOT_WAITS_KEPT = 20  # how many of its exits a trade's file remembers (`Trade.lot_waits`)
# F4: the page for a trade file the disk would not take (no space, a read-only volume, an I/O error). A code of its
# own because no other says it: a failed save used to surface, if at all, as the work it stopped (TRADE_SYNC_FAILED,
# FLATTEN_FAILED, a refused exit), and that work no longer stops. A bare code, with no trade number: it is about the
# disk, never about one trade (and it carries no symbol, price or account, AGENTS rule 10). Not in runtime's
# WARN_PAGES or NOTICE_PAGES, so it is urgent like every other page: until the disk has room, what the trades have
# become is held in this process only.
TRADE_FILE_UNWRITABLE = "TRADE_FILE_UNWRITABLE"


def _noted(t: Trade, code: str) -> bool:
    return any(n[1:2] == [code] for n in t.notes)


def _of_today(t: Trade, today: str) -> bool:
    """The trade is open, or was opened or last worked on (closed, say) this New York day."""
    last = dt.datetime.fromisoformat(t.notes[-1][0]).astimezone(ET).date().isoformat() if t.notes else ""
    return t.active or today in (t.date, last)


class QuoteSource(Protocol):
    def quote(self, symbol: str, option: bool) -> Quote | None: ...


class ReadWaits(TransportError):
    """No request was made: the last read of this order was refused, and the next one is not due (`OMS._asked`)."""


@dataclass(frozen=True)
class OmsConfig:
    sell_timeout_s: float = 10.0
    poll_s: float = 0.5
    h1_timer_s: float = 10.0
    exit_hold_s: float = 15.0
    max_rerest: int = 3
    flatten_collars_pct: tuple[Decimal, ...] = (Decimal("0.5"), Decimal(1), Decimal(2))
    collar_stock_pct: Decimal = Decimal("0.5")
    collar_option_pct: Decimal = Decimal(5)


class OMS:
    def __init__(
        self,
        sender: Sender,
        store: TradeStore,
        quotes: QuoteSource,
        *,
        now: Callable[[], dt.datetime],
        page: Callable[[str], None],
        cfg: OmsConfig = OmsConfig(),
        sleep: Callable[[float], None] = time.sleep,
        opening_minute: Callable[[], bool] = lambda: False,
        session_close: Callable[[], dt.datetime | None] = lambda: None,
    ) -> None:
        self.s, self.store, self.quotes, self.now, self.page, self.cfg = sender, store, quotes, now, page, cfg
        self.sleep, self.opening_minute, self.session_close = sleep, opening_minute, session_close
        self.trades: dict[str, Trade] = {t.trade_id: t for t in store.load_all()}
        self._followed: dict[str, tuple[dt.datetime, int]] = {}  # a stop's cancel: when first followed, held reads
        self._asked_at: dict[str, tuple[int, dt.datetime]] = {}  # a stop's cancel: its asks, and when first seen
        self._closing: set[str] = set()  # trades inside flatten(): protect() must not start another one
        self.stop_rate_limited: set[str] = set()  # trades whose stop's last send was refused for the rate limit
        self.deadline: dt.datetime | None = None
        # The last quote used for each trade (its mid and the quote's own time), for the snapshot's mark. Memory
        # only: after a restart a position has no mark until the OMS next reads a quote for it.
        self.marks: dict[str, tuple[Decimal, dt.datetime]] = {}
        self._lost_cancels: set[str] = set()  # stops whose cancel this process took as lost
        self._resize_wait: dict[str, tuple[int, dt.datetime]] = {}  # trade -> (tries, the next not before)
        self._undersized: set[str] = set()  # trades paged STOP_UNDERSIZED and not resolved yet
        self.resolve: Callable[[str], None] | None = None  # ends a page that is a condition (the gateway wires it)
        # inside today's session and before its close: a blocked trade's flatten tries a sell only then (A1). Not
        # known: no (the gateway wires it)
        self.in_session: Callable[[], bool] = lambda: False
        self._flatten_at: dt.datetime | None = None  # the last time a flatten was asked, of any trade
        self._flatten_asked: set[str] = set()  # the engines' flatten intents this process has run at least once
        self._views_agree: dict[str, int] = {}  # trade -> fresh views in a row that show its lost order never arrived
        self._no_stop_paged: set[str] = set()  # trades paged NO_STOP_ORDER_UNKNOWN by this process
        self._unsaved: set[str] = set()  # F4: trades whose file is behind this process's memory (`save`)
        # FF-1: the trades this process started with, until the broker's own order list has been read (`find_lost`)
        self._no_list: set[str] = set()
        self._list_due: set[str] = set()  # those trades, until it has been read, held for it or not any more (FX-4)
        self._list_since: dt.datetime | None = None  # the first time it was asked for with the lease held
        self._asks_failed = 0  # how many times it, or an entry's own stop, got no answer
        self._list_asked = False  # it has been asked for since the start, whatever came of it
        # FX-1: the stock trades it started with, until what the entry's own stop filled is booked (`_read_own_stop`)
        self._no_own_stop: set[str] = set()
        self._late_refused: dict[
            str, tuple[dt.datetime, dt.datetime]
        ] = {}  # broker id -> refused first, last (`_late_due`)
        self._shown_late: set[str] = set()  # FX-3: orders given back and not settled yet (`_settle_shown`)
        self._asked_again: set[str] = set()  # broker ids whose lost cancel was asked again (`_ask_once_more`)
        self._stops_refused: dict[str, int] = {}  # by trade: stops refused to this process for lots not free
        # an order's read that was refused: the first time, the last, and the deadline of the poll it was in (`_asked`)
        self._reads_refused: dict[str, tuple[dt.datetime, dt.datetime, dt.datetime | None]] = {}
        self._unread_why: set[tuple[str, str]] = set()  # trade and error, logged by `_read_own_stop`
        self.page_once = page  # once a day, and
        self.log: Callable[..., None] = lambda event, **fields: None  # the service's log (the gateway wires both)
        self._own_asked: set[str] = set()  # asked for since the last `find_lost`: not again before the next one
        # a trade whose protection was given up: risk/standing.py wires its latch, before the sell; never raises
        self.unprotected: Callable[[Trade], None] = lambda t: None
        self._fresh = False  # this poll read the account, the open orders and the positions whole
        # trade -> polls in a row its entry could not be looked up; our order id -> the same for a sell
        self._unanswered: dict[str, tuple[int, int]] = {}
        self._list: tuple[int, list[BrokerOrder] | None] = (-1, None)  # the round of the last order-list read, its rows
        self._list_tries, self._list_misses = 0, 0
        self._list_at: dt.datetime | None = None
        self._positions: Mapping[str, Position] = {}  # this poll's
        self._orders: list[BrokerOrder] = []  # and its open orders
        self._told: set[str] = set()  # sells whose end only the order list told
        self._read_again: dict[str, dt.datetime] = {}  # and those not read by their id since -> not before (LO-8)
        self._no_end: dict[str, int] = {}  # reads of the list in a row that showed a sell without its end
        # a stop's order id -> the fresh views in a row that show it gone, and when the first of them was read
        self._gone_views: dict[str, tuple[int, dt.datetime]] = {}
        # for each stop: the lots no trade owns in the fresh views of the last GONE_VIEWS_S that still showed it
        self._ownerless: dict[str, list[tuple[dt.datetime, int]]] = {}
        self._gap_since: dict[str, dt.datetime] = {}  # LO-6: a trade in one of the gaps of `watch_gaps` -> since when
        # LO-7: a closed trade with an order left -> since when, how many tries, and the last of them
        self._left: dict[str, tuple[dt.datetime, int, dt.datetime]] = {}
        self._left_paged: set[str] = set()
        self._ended: set[str] = set()  # orders of closed trades that ended as far as `_end_stops` can tell
        # LO-16: a stop whose end is not known -> when a sell beside it was last refused because the lots are held
        self._holds_lots: dict[str, dt.datetime] = {}
        self._price_asked: dict[
            str, tuple[int, dt.datetime]
        ] = {}  # an order -> how often its price was asked, last when
        self._missed: dict[str, str] = {}  # trade -> the stop last counted in `rerests` as missing
        self._unknown_since: dict[str, dt.datetime] = {}
        self._said_gone: set[str] = set()  # stops whose own lookup answered 404: an answer, if not one that decides
        self._part_tried: dict[str, dt.datetime] = {}  # trade -> the last try of `_part_stops`
        self._long_look: dt.datetime | None = None  # the deadline of the poll whose time a trade last looked past
        # VA-1: the age of the view a close acts on, and how long the slowest of its reads took (the gateway's own)
        self.view_age: Callable[[], tuple[float, float]] = lambda: (0.0, 0.0)
        self._aged: dict[str, dt.datetime] = {}  # VA-1: trade -> when its close was last held back for the view's age
        self._look_turns: dict[str, dt.datetime] = {}  # LF-1: trades that wait to do so, first come first, last asked
        sender.past_deadline = self.past_deadline
        sender.clock = lambda: self.now().timestamp()
        sender.answered = lambda cid: self._heard(cid, True)
        sender.stop_owner = self.stop_owner
        sender.ob.on_replayed = self._replayed

    def _relink(self, trades: Iterable[Trade] | None = None) -> None:
        """T2: a sell or a stop is in the outbox before it is sent, and in its trade's file only after the answer. A
        process that died in between left an order no trade names: give it back to its trade. Memory only: nothing is
        written, sent or looked up here (a job builds this too), and a later start finds the same legs again."""
        for t in self.active() if trades is None else trades:
            named = {*t.exit_cids, *t.protect_cids}
            for leg in self.s.ob.for_intent(t.trade_id):
                if leg.cid in named:
                    continue
                if leg.kind in ("protect", "exit", "flatten"):
                    t.relinked.append(leg.cid)
                if (
                    leg.kind != "entry"
                    and leg.unresolved
                    and leg.pending_since is None
                    and leg.sent_at <= self.now()  # a send time ahead of the clock proves nothing: first lookup
                ):
                    # the resolver's window is time for the broker to show an order it took: it runs from the send,
                    # not from this process's first lookup, or lots whose stop is gone would wait it out twice
                    leg.pending_since = leg.sent_at
                if leg.kind == "protect":
                    t.protect_cids.append(leg.cid)
                    if not leg.terminal and leg.state is not S.ABSENT and not self._stays(t, leg):
                        # the old stop had ended before this one was sent: this is the trade's stop now
                        t.stop_cid, t.stop_broker_id, t.stop_is_leg = leg.cid, leg.broker_id or "", False
                elif leg.kind in ("exit", "flatten"):
                    t.exit_cids.append(leg.cid)
                    t.exit_sent_at = to_utc_iso(leg.sent_at)
            self._raised(t)

    def _stays(self, t: Trade, found: Leg) -> bool:
        """FX-3: does the trade keep the stop it has, though `found`, another stop of it, has just been given back? Yes
        when that one is newer than `found` and has not ended, and when it is the entry's own and rests in this poll's
        open orders. Put over it, an older one would leave the stop that rests to nobody. With two stops
        (`_part_stops`) the newer one can be the second: the broker has it and it has not ended, so both stay. Told by
        its leg, as the trade's own is: a start reads the order list before any open orders."""
        if t.stop_cid:
            second = any(x.broker_id and leg_seq(x.cid) > leg_seq(found.cid) for x in self._stop_legs(t))
            return self._stop_tied(t) and (second or leg_seq(t.stop_cid) > leg_seq(found.cid))
        return self._rests(t.stop_broker_id)

    def _rests(self, broker_id: str) -> bool:
        """Is this order a stop that rests, by this poll's open orders or a later read?"""
        o = self.s._open.get(broker_id) if broker_id else None
        return o is not None and statuses.is_resting_protection(o)

    def _raised(self, t: Trade) -> None:
        """FF-5: a stop is never lowered, by a restart either. The file can be older than the last raise, so the
        trade's level is that of its newest stop (the journal's, or the broker's own order, `find_lost`) that was not
        refused, when that is over the file's (after a refused raise the old level went back, `move_stop`). An order
        sits on the tick at or above the level that was asked: the same tick is the same level, and the file's own
        figure stays. A remembered raise (`stop_deferred`) that this shows was made has ended. Memory only, as
        `_relink`."""
        sent = [
            x
            for x in self.s.ob.for_intent(t.trade_id)
            if x.kind == "protect" and x.state not in (S.REFUSED, S.REJECTED)
        ]
        newest = max(sent, key=lambda x: leg_seq(x.cid), default=None)
        level = newest.request.stop_price if newest is not None else None
        if level is None or level <= to_tick(t.stop_price, t.asset_class, "up"):
            return
        t.stop_price = level
        if t.stop_deferred is not None and to_tick(t.stop_deferred, t.asset_class, "up") <= level:
            t.stop_deferred, t.stop_move_tries, t.stop_move_retry_at = None, 0, ""
            self._moves_ended(t, "MOVED")

    def _replayed(self) -> None:
        """The journal's legs are back: the trades open now are the ones an earlier process may have sent for."""
        self._no_list = {t.trade_id for t in self.active()}
        self._no_own_stop = {t.trade_id for t in self.active() if not t.option and t.entry_cid}
        self._list_due = set(self._no_list)
        self._relink()

    @property
    def unread(self) -> set[str]:
        """The trades of the process before that are held: nothing is sold, cancelled or rested for them (`find_lost`)."""
        return self._no_list | self._no_own_stop

    def find_lost(self) -> bool:
        """FF-1: give back to its trade every order an earlier process sent and could write down nowhere (the whole
        disk was full: neither the journal nor the trade's file has it). True once that is done, or when this process
        started with no trade open.

        One read of the broker's own order list, from the start of the New York day the oldest open trade is from (a
        stop rests until it is cancelled, so one can be days old). What counts as a trade's own order is
        `outbox/adopt.py`: our client order id, the trade's contract, the side of its kind. Each is journalled, tied
        to its trade as a journalled leg is (`_relink`), and what it filled is booked here, before anything can be
        sized by the trade's lots.

        Until the list has been read, a sell or a stop of these trades may be at the broker unknown to us. So for them
        nothing is sold, cancelled or rested (`exit`, `_flatten`, `move_stop`, `protect`, kill 2's cancel of the
        exits): the stops and sells that are out stay out. False says so, the gateway pages it and asks again at its
        next poll. A read that failed is never "nothing there".

        FX-1: then, for each stock trade, what the stop made with its entry filled (`_read_own_stop`): no leg of ours
        is that order, so neither the journal nor the list above gives it back. A trade the broker does not answer for
        stays held in the same way. An option entry has no such stop, and an entry not filled yet nothing it could
        have sold: that trade is asked for when it opens (`_list_unread`).

        It raises LeaseError, before anything is read, while this process may send nothing (`assert_may_reduce`):
        until the lease of the process before has run out that one can still send, and a list read earlier would say
        nothing of it. The trades stay held."""
        self._own_asked.clear()
        self._no_own_stop &= {t.trade_id for t in self.active()}
        opened = [t for t in self.active() if t.trade_id in self._no_own_stop and t.state in ("open", "exiting")]
        if not self._list_due and not opened:
            return True
        self._list_asked = True
        self.s.lease.assert_may_reduce()
        self._list_since = self._list_since or self.now()
        read = not self._list_due or self._read_list()
        for t in opened:
            if t.active:
                self._read_own_stop(t)
        done = read and not any(t.active and t.trade_id in self._no_own_stop for t in opened)
        self._asks_failed += not done
        return done

    def _read_list(self) -> bool:
        """The broker's order list, for `find_lost`. False: it could not be read, and nothing is known."""
        mine = {t.trade_id: t for t in self.active() if t.trade_id in self._list_due}
        if mine:
            day = min(dt.date.fromisoformat(t.date) for t in mine.values())
            try:
                orders = self.s.b.orders_since(dt.datetime.combine(day, dt.time(), ET))
                lost = lost_orders(orders, {i: t.symbol for i, t in mine.items()}, self._known())
                for trade_id, kind, o in lost:
                    self._give_back(mine[trade_id], kind, o)
            except Exception:  # noqa: BLE001 — not read, or not understood: nothing is known, and it is asked again
                return False
            self._relink()
            for trade_id, kind, o in lost:
                self.note(mine[trade_id], "ORDER_FOUND_AT_BROKER", kind, o.client_order_id)
                if kind != "entry":  # a stop of the trade may rest beside it, rested when nobody knew of it
                    self._shown_late.add(o.client_order_id)
            for t in mine.values():
                self._shown_before(t)
                self._book_known(t)
        self._no_list, self._list_due = set(), set()
        return True

    def adopt_shown(self, open_orders: list[BrokerOrder]) -> None:
        """FX-3: called every poll with its fresh open orders. A sell or a stop there that is an active trade's own
        (`outbox/adopt.py`: our client order id, the trade's contract, the side) and that the outbox lacks is one the
        order list did not show yet when it was read (`find_lost`): it is given back to its trade in the same way. An
        order of this process is never one of them, however late its answer is: its leg is in the outbox before it is
        sent (`Outbox.sent`), also when the journal takes nothing. A buy is not adopted here: an entry nobody knows is
        cancelled (`reconcile`). Nothing is taken without the lease, as at the start. Then `_settle_shown`."""
        mine = {t.trade_id: t for t in self.active()}
        lost = lost_orders(open_orders, {i: t.symbol for i, t in mine.items()}, self._known())
        lost = [x for x in lost if x[1] != "entry"]
        if lost and self._may_send():
            for trade_id, kind, o in lost:
                t = mine[trade_id]
                self._give_back(t, kind, o)
                self._shown_late.add(o.client_order_id)
                self._relink([t])
                self.note(t, "ORDER_FOUND_AT_BROKER", kind, o.client_order_id)
        for cid in sorted(self._shown_late):
            self._settle_shown(self.s.ob.legs[cid])

    def _settle_shown(self, leg: Leg) -> None:
        """An order given back can work beside a stop that was rested for the same lots when nobody knew of it. The
        stop stays and the order found late is cancelled, confirmed and booked: a lot is never left under two orders,
        nor under none. A sell with no stop beside it is followed as any sell of the trade (`_working_sell`). When its
        fills closed the trade, the stop beside it goes. Looked at in every poll until it is so; a cancel
        that never landed is asked again. Its end is waited for only in the poll that asks (FX-8)."""
        t = self.trades[leg.intent_id]
        if t.trade_id in self.unread:
            return  # nothing is cancelled for a trade that is held
        if t.state in ("entering", "absent"):
            return  # what it bought is not booked yet (`_sync_entry`): holding nothing does not mean all is sold
        alone = not (t.stop_cid or t.stop_broker_id) and leg.kind != "protect"  # a stop alone: `_protect` takes it
        if t.active and (t.stop_cid == leg.cid or alone):
            self._shown_late.discard(leg.cid)
            return
        beside = t.stop_broker_id if t.stop_broker_id != leg.broker_id and self._rests(t.stop_broker_id) else ""
        # every stop of the trade: a second one can rest since a sell of a part was lost (`_part_stops`)
        stops = [o for o in self.stops_resting(t, list(self.s._open.values())) if o.id != leg.broker_id]
        # FF-5: one sent before a raise is not kept, whatever it covers: its lots would stay at the old level, for a move
        # to the level the trade has is refused. An order sits on the tick at or above its level: no rounding here
        under = leg.kind == "protect" and (leg.request.stop_price or Decimal(0)) < t.stop_price
        if beside and t.active and not leg.terminal and not under:
            # by the whole orders, not by what is left of them: a fill of this poll is not booked yet
            out = {o.id: o.qty for o in stops} | {leg.broker_id or "": leg.request.qty}
            if leg.kind == "protect":  # and every sell of the trade that may be working
                sells = (self.s.ob.legs.get(c) for c in t.exit_cids)
                out |= {
                    x.broker_id or x.cid: x.request.qty
                    for x in sells
                    if x is not None and not x.terminal and x.state is not S.ABSENT
                }
            if sum(out.values()) <= t.held + sum(t.told(x) for x in out):
                # a partial exit's sell, and the stop of the lots that stay: each lot is under one order. So with a
                # stop that an earlier start gave back (`_shown_before`) and a newer one for other lots (`_part_stops`)
                if leg.kind == "protect":
                    self._shown_late.discard(leg.cid)
                return
        if not leg.terminal and leg.broker_id and (beside or not t.active):
            asks = self._late_due(leg.broker_id)
            sent = asks and self._cancel_beside(t, leg.broker_id, own=t.active and leg.kind == "protect")
            if sent:
                self.s.confirm_terminal(leg.broker_id, priority=True)
            else:  # FX-8: a cancel that is stuck costs no read while the open orders show the order, and then one a poll
                if asks:
                    self._late_not_taken(leg.broker_id)
                with contextlib.suppress(TransportError):
                    self.s.view(leg.broker_id, priority=True)
        if t.active and leg.broker_id:
            self._book_leg(t, leg.broker_id)
            if t.held <= 0:
                self._closed(t, t.exit_reason or "exit")
        if stops and not t.active:
            for o in stops:
                if self._late_due(o.id) and not self.s.cancel(o.id):
                    self._late_not_taken(o.id)
            return  # looked at again by the next poll
        if leg.terminal:
            self._shown_late.discard(leg.cid)

    def _late_due(self, broker_id: str) -> bool:
        """Is the cancel of an order too many to be asked in this poll? The first time, and again once it counts as lost
        (`_cancel_overdue`). Not while the open orders show it as being cancelled: that cancel is on its way, and the
        broker takes no other. One it refuses is asked at every poll for LATE_REFUSED_S, then that far apart: at
        every poll for minutes it would take the calls another trade's stop or close needs (FX-8)."""
        due = not self._cancel_asked(broker_id) or self._cancel_overdue(broker_id)  # counted from the first look
        o, refused, now = self.s._open.get(broker_id), self._late_refused.get(broker_id), self.now()
        if not due or (o is not None and o.status == "pending_cancel"):
            return False
        return refused is None or now - refused[0] < LATE_REFUSED_S or now - refused[1] >= LATE_REFUSED_S

    def _late_not_taken(self, broker_id: str) -> None:
        now = self.now()
        self._late_refused[broker_id] = (self._late_refused.get(broker_id, (now, now))[0], now)

    def _settling(self, t: Trade, stops: list[BrokerOrder]) -> list[BrokerOrder]:
        """Those of these stops, beside the one that rests as the trade's, that `_settle_shown` is ending. None where
        that waits itself: the trade is held, its entry still fills, or no stop of its own rests by the open orders."""
        if t.trade_id in self.unread or t.state in ("entering", "absent") or not self._rests(t.stop_broker_id):
            return []
        return [o for o in stops if self.s.ob.by_broker_id.get(o.id) in self._shown_late]

    def _ask_once_more(self, t: Trade, broker_id: str) -> None:
        """The first cancel of a stop shown late was taken PART_STOPS_TRY_S ago and the stop still rests: it was lost,
        and is asked again as a second stop's is. Once an order, whatever comes of it, and with no read: from then on
        it is lost only after CANCEL_OVERDUE_S (`_settle_shown`). Asked every ten seconds it would take the calls
        another trade needs to be closed (FX-8). With no call free above those held it waits."""
        asks, since = self._asked_at.get(broker_id, (0, self.now()))
        if broker_id in self._asked_again or asks != self.s.cancel_asks.get(broker_id):
            return
        if (self.now() - since).total_seconds() >= PART_STOPS_TRY_S and self._room_beside(t):
            self._asked_again.add(broker_id)
            self._cancel_beside(t, broker_id)

    def _shown_before(self, t: Trade) -> None:
        """A stop that a process before this one gave back late (its note) and that has not ended is still one to end
        here. Was its cancel asked already (the journal), the first ask of this process is the one more there is."""
        for note in t.notes:
            leg = self.s.ob.legs.get(note[3]) if note[1:3] == ["ORDER_FOUND_AT_BROKER", "protect"] else None
            if leg is None or leg.terminal or leg.state is S.ABSENT or leg.cid == t.stop_cid:
                continue
            self._shown_late.add(leg.cid)
            if leg.broker_id and "cancel_requested" in leg.history:
                self._asked_again.add(leg.broker_id)

    def _room_beside(self, t: Trade) -> bool:
        """Are the calls free that `_cancel_beside` holds? Those that any trade holds are not."""
        had = self.s.holding(t.trade_id)
        try:
            return self.s.reserve(t.trade_id, max(RESIZE_CALLS, had + 1))
        finally:
            self.s.release(t.trade_id, had)

    def _cancel_beside(self, t: Trade, broker_id: str, *, own: bool = True) -> bool:
        """Ask for the cancel of a stop too many of `t`, one its own stop rests beside. P-BUD: a stop of an active trade
        (`own`, `stop_owner`) is cancelled only with the calls held, as `reconcile` does it; with none free nothing is
        asked. What the trade held before, for its own way back, it holds afterwards: none of it is used, and
        nothing more is held, for the stop beside it rests on."""
        if not own:
            return self.s.cancel(broker_id)
        had = self.s.holding(t.trade_id)
        if not self.s.reserve(t.trade_id, max(RESIZE_CALLS, had + 1)):
            return False
        try:
            with self.s.spending(t.trade_id, RESIZE_CALLS):
                return self.s.cancel(broker_id)
        finally:
            self.s.release(t.trade_id, had)

    def _asked(self, order: str, read: Callable[[], BrokerOrder | None], *, aloud: bool = True) -> BrokerOrder | None:
        """`read`, a lookup of `order`. One the broker REFUSED (`BrokerRejected`: a 401, 403, 422) is no answer, so it
        raises TransportError as a lost one does, and is paged by its code. It is asked once a poll for READ_REFUSED_S,
        then once in READ_REFUSED_EVERY: at every poll for ever, a few such orders would take the calls another trade's
        stop or close needs (as FX-8). A lost answer is asked again at every poll, as before."""
        now, refused = self.now(), self._reads_refused.get(order)
        if refused is not None:
            first, last, poll = refused
            if now - last < READ_REFUSED_EVERY and (now - first >= READ_REFUSED_S or (poll and poll == self.deadline)):
                raise ReadWaits("READ_REFUSED")
        try:
            o = read()
        except (BrokerRejected, TransportError) as e:
            no = e if isinstance(e, BrokerRejected) else e.__cause__  # `Sender.read_id` hands a refusal on as no answer
            if not isinstance(no, BrokerRejected):
                raise
            self._reads_refused[order] = (refused[0] if refused else now, now, self.deadline)
            if aloud:
                self.page_once(getattr(no, "code", "BROKER_REJECTED"))
            raise TransportError("READ_REFUSED") from no
        self._reads_refused.pop(order, None)
        return o

    def _say_refused(self, e: TransportError) -> None:
        """A read of a buy that the broker refused is paged by its code, once a day. It is a routine read: asked at
        every poll it takes no protective call."""
        if isinstance(e.__cause__, BrokerRejected):
            self.page_once(getattr(e.__cause__, "code", "BROKER_REJECTED"))

    def _viewed(self, broker_id: str, *, aloud: bool = True) -> BrokerOrder | None:
        """`Sender.view` of a trade's stop or sell; a lookup it needs goes by `_asked`. What this poll knows already
        costs no call."""
        if broker_id in self.s._done or broker_id in self.s._open:
            return self.s.view(broker_id, priority=True)
        return self._asked(broker_id, lambda: self.s.read_id(broker_id, priority=True), aloud=aloud)

    def _known(self) -> set[str]:
        """The client order ids the outbox has an order for. Not those of a sell or a stop the broker refused: what its
        list shows under such an id is another order of ours, one no record has, and it is why the id was refused."""
        return {x.cid for x in self.s.ob.legs.values() if x.kind == "entry" or x.state is not S.REFUSED}

    def _give_back(self, t: Trade, kind: str, o: BrokerOrder) -> None:
        self.s.ob.adopt(kind, t.trade_id, t.engine, request_of(o, t.asset_class), o)
        for cids in (t.exit_cids, t.protect_cids):
            if o.client_order_id in cids:  # the refused one's: `_relink` ties the order there is
                cids.remove(o.client_order_id)
        if kind in ("exit", "flatten") and (n := self._stops_refused.pop(t.trade_id, 0)):
            # it held the lots those stops were for, and nobody knew: they use up none of the trade's tries
            t.rerests = max(t.rerests - n, 0)
            t.protect_given_up = t.protect_given_up and t.rerests > self.cfg.max_rerest

    def _read_own_stop(self, t: Trade) -> None:
        """FX-1: book what the stop the broker made with this stock trade's entry (its OTO leg) has filled, by value,
        whatever stop the trade has now, and end the hold on the trade for it. The file can be older than those fills,
        and once a later order took the stop's place nothing else would ever ask for them: the lots would be sold
        again. While it is the trade's stop its own order says it (in the open orders of this poll, so no read more);
        otherwise the entry is read, with its stop in it, once. No answer, or one that does not say: the trade stays
        held and is asked for again by the next poll; after a refused read not by every one (`_asked`)."""
        self._own_asked.add(t.trade_id)
        followed = t.stop_is_leg and t.stop_broker_id and not t.stop_cid
        try:
            sl = (  # no page of its own: a trade that is held is paged by who asks `find_lost`
                self._viewed(t.stop_broker_id, aloud=False)
                if followed
                else self._asked(t.entry_cid, lambda: self._entry_s_stop(t), aloud=False)
            )
        except ReadWaits:
            return
        except Exception as e:  # noqa: BLE001 — no answer, or not understood: it never ends the poll of the others
            why = (e.__cause__ or e).__class__.__name__  # never its text, which can hold an address
            if (t.trade_id, why) not in self._unread_why:
                self._unread_why.add((t.trade_id, why))
                self.log("own_stop_unread", error=why)
            return
        if self._book_entry(t):  # FX-10: that read ended the buy's leg, so `_late_entry_fills` never asks for it again
            self.note(t, "ENTRY_FILL_AFTER_OPEN", t.filled_qty)
        if sl is None:  # the lots it sold count without their price, which may never come (FX-11)
            return
        if sl.id != t.stop_broker_id:
            t.group_id = t.group_id or sl.group_id or ""
            # one that has ended is booked and never made the trade's stop here: after a partial fill (H1) it was not.
            # Nor is one that is `held` (FX-7): it waits for the rest of the buy and protects nothing. Taken as the
            # stop it would block every other stop and sell until the buy ends; if the buy completes, E16 takes it.
            # Beside a buy that is filled `held` is only shown late (FX-10): taken here, for E16 looks no more
            entry = self.s.ob.legs.get(t.entry_cid)
            waits = sl.status == "held" and not (entry is not None and entry.state is S.FILLED)
            if not waits and statuses.can_fill(sl.status) and not self._own_stop(t, sl):
                return  # a later stop is the trade's and this one can still sell the same lots: not the end of it
        self._no_own_stop.discard(t.trade_id)
        if self._book_sell(t, sl) and not followed:
            self.note(t, "SELL_FILL_BOOKED", "protect", sl.filled_qty)
        if t.held <= 0:
            self._closed(t, t.exit_reason or "stop")

    def _entry_s_stop(self, t: Trade) -> BrokerOrder | None:
        """The stop leg of the trade's entry, from a read of the entry with its legs (None: the broker shows none)."""
        leg = self.s.ob.legs.get(t.entry_cid)
        entry_id = leg.broker_id if leg is not None else None
        if not entry_id:  # its answer was never written down either
            entry = self.s.b.get_by_client_id(t.entry_cid, priority=True)
            entry_id = entry.id if entry is not None else None
        parent = self.s.read_id(entry_id, priority=True) if entry_id else None
        return stop_leg(parent) if parent is not None else None

    def _book_known(self, t: Trade) -> None:
        """Book what the outbox already knows this open trade's stops and sells filled. Nothing is asked of the
        broker: `_book_sell_legs` follows the ones that still work, at every poll."""
        if t.state not in ("open", "exiting"):
            return
        self._book_told(t)
        if t.held <= 0:
            self._closed(t, t.exit_reason or "exit")

    def _book_told(self, t: Trade) -> None:
        """DB-8, the rule: before a sell or a stop of a trade is decided, what the outbox knows its orders sold is booked.
        The stream, a lookup or a send's own answer reaches the outbox at once, the trade only when it is booked. The
        functions that send one (`_exit`, `_protect`) begin with this, and `_cancel_stop`, the step between them that can
        learn more, ends with it. It closes nothing: whoever works on the trade does that, and is not left with a trade
        that was closed under it."""
        if t.state not in ("open", "exiting"):
            return
        for cid in (*t.exit_cids, *t.protect_cids):
            leg = self.s.ob.legs.get(cid)
            if leg is None or not leg.broker_id or not leg.filled_qty:
                continue
            if t.book_sell(leg.broker_id, leg.filled_qty, leg.avg_price):
                self.note(t, "SELL_FILL_BOOKED", leg.kind, leg.filled_qty)

    def sold_out(self, t: Trade) -> bool:
        """`_book_told`, and an open trade that then holds nothing is closed: True, there is nothing left to sell."""
        self._book_told(t)
        if t.state in ("open", "exiting") and t.held <= 0:
            self._closed(t, "stop")  # a sell of ours that filled has left its own reason on the trade
        return t.state == "closed"

    def _may_send(self) -> bool:
        """Does this process hold the lease, by the store, now?"""
        try:
            self.s.lease.assert_may_reduce()
        except LeaseError:
            return False
        return True

    def _list_unread(self, t: Trade) -> bool:
        """Is this trade held for the broker's order list, or for what its entry's own stop filled? Asked at every way
        to a sell, a stop or a stop's cancel. The gateway reads the list before any of them; should one be reached first
        all the same, it is read here."""
        if t.trade_id in self.unread and not self._list_asked:
            with contextlib.suppress(LeaseError):  # nothing can be sent yet: the trade stays held
                self.find_lost()
        elif t.trade_id in self._no_own_stop and t.trade_id not in self._own_asked and self._may_send():
            self._read_own_stop(t)  # it has opened since the last `find_lost`
        return t.trade_id in self.unread

    def settle_lost(
        self, t: Trade, fresh: bool, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> None:
        """An order a crash left untied, or a sell whose send timed out, keeps every other stop and sell of its trade back while
        its outcome is unknown, and the position has no stop. When its lookups get no answer the wait is bounded all the same: once its own
        window has passed since the send, two fresh views in a row that show every lot still held and free, and no sell
        working on it, settle it as never arrived (after a look in the order history) and the stop rests again. One that
        shows up later is reopened and booked, as any other. With no such view nothing is sent, and the owner is paged
        once a trade. Called every poll, after the lookups and before the trades are worked.

        FX-4: a trade held because the broker's order list cannot be read (`find_lost`) waits for an order of the same
        kind, one nobody knows. So the same window, from the first time the list was asked for with the lease held (no
        earlier process can have sent after that), and the same two views end that hold. The list is asked for on, and
        what it shows once it is read is booked. They say nothing of what the entry's own stop filled (other lots of
        the symbol would hide it), so while the broker does not answer for that the hold stays. A held trade is paged
        only while no stop of it rests."""
        self._fresh = fresh
        self._watch_stops(t, fresh, positions, open_orders)
        for c in t.exit_cids:  # a sell whose send timed out in this process is lost just the same
            if c not in t.relinked and (x := self.s.ob.legs.get(c)) is not None and self.s.resolver.overdue(x):
                t.relinked.append(c)
        legs = [
            x
            for c in (*t.exit_cids, *t.protect_cids)
            if c in t.relinked and (x := self.s.ob.legs.get(c)) is not None and self.s.resolver.overdue(x)
        ]
        unlisted = (
            t.trade_id in self.unread
            and self._list_since is not None
            and self._asks_failed >= MIN_LOOKUPS
            and self.now() - self._list_since >= WINDOW
        )
        if not (legs or unlisted) or t.held <= 0:
            self._views_agree.pop(t.trade_id, None)
            return
        p = positions.get(t.symbol) if fresh else None
        if fresh and (p is None or p.qty <= 0):
            self._views_agree.pop(t.trade_id, None)
            return  # nothing is held at the broker: the order may have sold, and there is nothing to protect
        lots = sum(x.held for x in self.active() if x.symbol == t.symbol)
        # the trade's own stop (the rest's, of a lost partial) is known and holds its lots. Not so while an order nobody
        # knows may be out (`unlisted`): then its own stop speaks against it too, and what is held stays held
        own = 0 if unlisted else sum(o.remaining for o in self.stops_resting(t, open_orders))
        known = [x for x in self.active() if not (unlisted and x is t)]
        stops = {o.id for x in known for o in self.stops_resting(x, open_orders)}
        if (
            p is None
            or p.qty < lots
            or p.qty_available < t.held - own  # a sell the open-orders list does not show would hold them
            or self._resting_sells(t.symbol, [o for o in open_orders if o.id not in stops])
            or (unlisted and t.trade_id in self._no_own_stop)
        ):
            self._views_agree.pop(t.trade_id, None)
            if legs or not self._rests(t.stop_broker_id):
                self._no_stop(t)
            return
        self._views_agree[t.trade_id] = self._views_agree.get(t.trade_id, 0) + 1
        if self._views_agree[t.trade_id] >= 2:
            for leg in legs:
                self.s.resolver.never_arrived(leg)
            if any(self.s.resolver.unread(x) >= 2 for x in legs):  # it lasts: one failed look is asked again first
                self._no_stop(t)
            if any(x.state is S.ABSENT for x in legs):  # not one the history has just shown
                self.note(t, "LOST_ORDER_SETTLED")
            if unlisted:
                self._no_list.discard(t.trade_id)
                self.note(t, "ORDER_LIST_UNREAD_SETTLED")

    # ---- a lost sell of a part: a second stop, never a cancel -----------------------------------------------------
    def stops_resting(self, t: Trade, open_orders: list[BrokerOrder]) -> list[BrokerOrder]:
        """Every stop of the trade that rests in `open_orders`: its own first, then any other its protect legs name.
        There is another only after a sell of a part was lost in a crash (`_part_stops`)."""
        ids = {t.stop_broker_id} | {
            x.broker_id for c in t.protect_cids if (x := self.s.ob.legs.get(c)) is not None and not x.terminal
        }
        found = [o for o in open_orders if o.id and o.id in ids and o.id not in self.s.gone]
        return sorted((o for o in found if statuses.is_resting_protection(o)), key=lambda o: o.id != t.stop_broker_id)

    def _lost_part(self, t: Trade) -> bool:
        """The trade's last sell was lost in a crash, then settled as never arrived (also if it showed up later). Once
        another sell has gone out the stops it cancelled are gone, and the trade is as any other. The same for a sell
        whose end only the order list told (V3-6): no lookup would confirm the cancel of the other lots' stop."""
        if t.exit_cids and t.exit_cids[-1] in self._told:
            return True
        last = self.s.ob.legs.get(t.exit_cids[-1]) if t.exit_cids and t.exit_cids[-1] in t.relinked else None
        return last is not None and (last.state is S.ABSENT or last.reopened)

    def watch_gaps(self, open_orders: list[BrokerOrder]) -> None:
        """LO-6: a trade that holds lots is paged once when, for longer than PROTECT_WINDOW, one of these lasts and no
        sell of ours works on it: the cancel of its own stop is out and unconfirmed; its purchase filled in part and
        nothing tells whether the rest has ended, so no stop may rest yet; its only sell cannot fill any more in this
        session (V3-9). Only a page, on what the last view showed: no order is sent or cancelled from here. Called at
        the end of every poll, with or without a view, under a kill and a flatten too."""
        now, seen = self.s.resolver.steady(), set()
        for t in self.active():
            if t.held <= 0:
                continue
            sell = self._working_sell(t)
            asleep = sell is not None and sell.status in statuses.DORMANT
            entry = self.s.ob.legs.get(t.entry_cid)
            part = entry is not None and not entry.terminal  # a sell is on offer for seconds at a time then
            if sell is not None and not asleep and not part:
                continue
            first = self._open_end(t)
            asked = bool(t.stop_broker_id) and self._cancel_asked(t.stop_broker_id)
            asked = asked or (first is not None and first.cid in self._holds_lots)  # no view shows it (LO-16)
            if not asked and ((not asleep and not part) or self.stops_resting(t, open_orders)):
                continue
            seen.add(t.trade_id)
            if now - self._gap_since.setdefault(t.trade_id, now) >= PROTECT_WINDOW:
                self._no_stop(t)
        for k in set(self._gap_since) - seen:
            del self._gap_since[k]

    def _no_stop(self, t: Trade) -> None:
        """Lots of the trade have no stop and nothing can be sent for them: paged once a trade."""
        if t.trade_id not in self._no_stop_paged:
            self._no_stop_paged.add(t.trade_id)
            self._tpage(t, "NO_STOP_ORDER_UNKNOWN")

    def _part_stops(
        self,
        t: Trade,
        cur: BrokerOrder | None,
        target: int,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
    ) -> bool:
        """The stop of a trade whose sell of a part was lost covers the other lots only. It is not raised: that starts
        with its cancel, and lookups that fail before it is confirmed (one answered a moment ago proves nothing) would
        leave every lot without a stop, not some. A second stop rests for the lots without one, on a fresh view that
        shows them held and free, and both rest until an exit, a flatten or a stop move cancels them. True: nothing
        more to do for this trade's stop in this poll."""
        if cur is None or not statuses.is_resting_protection(cur) or self._cancel_asked(cur.id):
            return False
        extra = [o for o in self.stops_resting(t, open_orders) if o.id != cur.id]
        if not extra and (cur.remaining >= target or not self._lost_part(t)):
            return False
        covered = cur.remaining + sum(o.remaining for o in extra)
        last, now = self._part_tried.get(t.trade_id), self.s.resolver.steady()
        due = last is None or (now - last).total_seconds() >= PART_STOPS_TRY_S
        if covered == target:
            self._resized(t)
            if t.trade_id in self._no_stop_paged:  # every lot is under a stop again: a later loss is paged anew
                self._no_stop_paged.discard(t.trade_id)
                if self.resolve is not None:
                    self.resolve(f"NO_STOP_ORDER_UNKNOWN_T{t.page_no}")
            if not any(self._cancel_asked(o.id) for o in extra):
                self._stop_is_back(t)  # as for one stop: what the trade still holds goes back
            self._protection_seen(t, cur)
            self._stop_limit_watch(t, cur, positions, open_orders)
            return True
        if covered > target:  # lots were sold beside them (the lost sell showed up and filled): the second one goes
            if late := self._settling(t, extra):
                # given back late: `_settle_shown` ends it, and asks and reads for it alone, but for this
                for o in late:
                    self._ask_once_more(t, o.id)
                return True
            if due:
                self._part_tried[t.trade_id] = now
                self._end_stops(t, [o.id for o in extra])
            return True
        p, need = positions.get(t.symbol), target - covered
        lots = sum(x.held for x in self.active() if x.symbol == t.symbol)
        free = 0 if p is None else min(p.qty_available, p.qty - self._resting_sells(t.symbol, open_orders))
        seen = {cur.id, *(o.id for o in extra)}
        # sent, not in the list, and its end not known
        out = [x for x in self._stop_legs(t) if x.broker_id not in seen and not self._lots_free(x)]
        if out and not due:
            return True  # just sent: the next list shows it
        if due and self._fresh and p is not None and p.qty >= lots and free >= need and not out:
            self._part_tried[t.trade_id] = now
            req = stop_request(self._cid(t, "protect"), t.symbol, need, t.asset_class, t.stop_price, t.stop_limit)
            leg = self.s.send("protect", t.trade_id, t.engine, req, entry=False)
            t.protect_cids.append(leg.cid)
            if leg.state is not S.REFUSED:
                self.note(t, "PART_STOP_RESTED", need)
                return True
            self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)
        self._no_stop(t)
        return True

    # ---- every stop of a trade: known, and confirmed ended by its own order (LO-1) ---------------------------------
    def _stop_legs(self, t: Trade) -> list[Leg]:
        """Every stop this gateway sent for the trade whose end is not known: resting, or its outcome unknown. From
        its own records, so a list that does not show one hides nothing. One settled as never arrived is not one."""
        legs = (self.s.ob.legs.get(c) for c in t.protect_cids)
        return [x for x in legs if x is not None and not x.terminal and x.state is not S.ABSENT]

    def _watch_stops(
        self, t: Trade, fresh: bool, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> None:
        """Counts, for each such stop, the fresh views in a row that show it gone: it is not in the open orders, the
        account holds every lot of its trades, and it counts as held for orders only what the listed sells hold. So
        for each order a closed trade left; the account may hold none of its lots any more.
        A stop that filled looks the same when the account also holds a lot no trade owns: that lot then stands in for
        the one sold. So the lots no trade owns must be no fewer than while the stop was still shown. One the broker
        took that this process never saw listed is not gone by the views while the account holds such lots."""
        p = positions.get(t.symbol) if fresh else None
        lots = sum(x.held for x in self.active() if x.symbol == t.symbol)
        free = p is not None and p.qty >= lots and p.qty_available >= p.qty - self._resting_sells(t.symbol, open_orders)
        if not t.active:
            free = free or (fresh and p is None and not lots)
        listed, now = {o.client_order_id for o in open_orders}, self.s.resolver.steady()
        others = (p.qty if p is not None else 0) - lots
        for x in self._stop_legs(t) if t.active else self._left_legs(t):
            seen = self._ownerless.get(x.cid, [])
            if fresh and x.cid in listed:
                self._holds_lots.pop(x.cid, None)
            if fresh and (x.cid in listed or (not seen and not x.broker_id)):
                seen = [s for s in seen if (now - s[0]).total_seconds() <= GONE_VIEWS_S] + [(now, others)]
                self._ownerless[x.cid] = seen
            may_have_filled = t.active and (others < max(n for _, n in seen) if seen else others > 0)
            if free and x.cid not in listed and not may_have_filled:
                n, since = self._gone_views.get(x.cid, (0, now))
                self._gone_views[x.cid] = n + 1, since
            else:
                self._gone_views.pop(x.cid, None)

    def _heard(self, cid: str, there: bool) -> None:
        """Its own lookup answered: the order, or a 404."""
        if there:
            self._said_gone.discard(cid)
            self._gone_views.pop(cid, None)  # the views that showed it gone were wrong: they count anew
            self._holds_lots.pop(cid, None)
        else:
            self._said_gone.add(cid)

    def _open_end(self, t: Trade) -> Leg | None:
        """A stop of the trade that may rest though nothing shows it: its end is not known, or it is the last one that
        went out and was settled as never arrived."""
        legs = [x for c in reversed(t.protect_cids) if (x := self.s.ob.legs.get(c)) and x.state is not S.REFUSED]
        live = next((x for x in legs if not x.terminal and x.state is not S.ABSENT), None)
        return live or (legs[0] if legs and legs[0].state is S.ABSENT else None)

    def _held_by_a_stop(self, t: Trade, refused: Leg) -> bool:
        """LO-16: the broker refused a stop or a sell because its lots are not free, and a stop of the trade has no
        known end: that one holds them. It is the trade's stop again, what said it was gone counts no more, and
        nothing is sent beside it for GONE_VIEWS_S. The refusal is no failed protection and blocks no sell. With no
        such stop something else holds the lots, and the refusal counts as any other."""
        first = self._open_end(t) if refused.cid in self.s.held_refusals else None
        if first is None:
            return False
        self._heard(first.cid, True)
        self.s.cancel_answered.discard(first.broker_id or "")
        self._holds_lots[first.cid] = self.s.resolver.steady()
        if self._missed.pop(t.trade_id, None) == first.cid:
            t.rerests -= 1  # it was not missing
        if first.state is not S.ABSENT:
            t.stop_cid, t.stop_broker_id = first.cid, first.broker_id or ""
        self.note(t, "LOTS_HELD_BY_A_STOP", first.cid)
        return True

    def _just_refused(self, leg: Leg) -> bool:
        at = self._holds_lots.get(leg.cid)
        return at is not None and (self.s.resolver.steady() - at).total_seconds() < GONE_VIEWS_S

    def awaited_stop_ended(self, t: Trade) -> bool:
        """The stop that an exit asked away, for a sell that has not gone out, is known to have ended, by what
        `_end_stops` asks before a sell: its own order's answer, or views that show its lots free. A 404 or a missing
        row says nothing. Never while the lease store is lost: its own rule decides then."""
        stop = t.stop_broker_id
        if not stop or t.exit_hold_stop != stop or self.s.outage.lost():
            return False
        leg = self.s.ob.legs.get(self.s.ob.by_broker_id.get(stop, ""))
        if leg is not None and (leg.terminal or self._lots_free(leg)):
            return True
        try:
            cur = self.s.view(stop, priority=True)
        except TransportError:
            return False
        return cur is not None and statuses.is_terminal(cur.status)

    def _lots_free(self, leg: Leg) -> bool:
        """Two fresh views in a row show the stop gone and its lots free. Asked only when no lookup of it is answered
        with its own state. One whose send was not answered may still be on its way: not before its window is over.
        One the broker took was there. With no cancel of ours that the broker answered (one whose answer was lost may
        never have arrived, LO-15), and with no answer to its own lookup, not even a 404, nothing but the views speaks
        for its end, and views of a while ago look just the same: they agree for GONE_VIEWS_S first."""
        if leg.cid not in self._gone_views or self._gone_views[leg.cid][0] < 2 or self._just_refused(leg):
            return False
        if leg.broker_id:
            agreed = (self.s.resolver.steady() - self._gone_views[leg.cid][1]).total_seconds()
            taken = leg.broker_id in self.s.cancel_answered
            return taken or leg.cid in self._said_gone or agreed >= GONE_VIEWS_S
        return self.now() - leg.sent_at >= PROTECT_WINDOW

    def _unseen(self, t: Trade, open_orders: list[BrokerOrder]) -> int:
        """Lots that stops of the trade may still hold though `open_orders` does not show them."""
        listed = {o.client_order_id for o in open_orders}
        legs = (x for x in self._stop_legs(t) if x.cid not in listed and not self._lots_free(x))
        return sum(x.request.qty - x.filled_qty for x in legs)

    def _end_stops(self, t: Trade, ids: list[str]) -> bool:
        """Cancel and confirm the trade's stops `ids`. True: each is confirmed ended by its own order's answer, or, when
        no lookup of it tells, by two fresh views that show its lots free (`_lots_free`). A 404 or a missing row
        confirms nothing. Each is read before any is cancelled, one after the other is ended, and none is cancelled
        without the calls held that end them all and rest the lots again."""
        going: list[str] = []
        for i in ids:
            leg = self.s.ob.legs.get(self.s.ob.by_broker_id.get(i, ""))
            if leg is not None and leg.terminal:  # its own answer is on record already
                self._book_leg(t, i)
                self._forget_stop(t, i)
                continue
            free = leg is not None and self._lots_free(leg)
            try:
                o = self.s.read_id(i, priority=True)
            except TransportError:
                if not free:
                    return False
                o = None
            if o is not None:
                self._book_sell(t, o)
            if (o is None and free) or (o is not None and statuses.is_terminal(o.status)):
                self._forget_stop(t, i)
            else:
                going.append(i)
        # its own alone: whoever asks holds the calls already; a closed trade has no lots to rest again
        if t.active and any(i != t.stop_broker_id for i in going):
            asked = self._cancel_asked(going[0]) and self.s.holding(t.trade_id) >= 2  # the read-back and a stop again
            if not self.s.reserve(t.trade_id, len(going) + RESIZE_CALLS - 1) and not asked:
                return False
        for i in going:
            if not self.s.cancel(i) and not self._cancel_asked(i):
                return False  # no cancel of ours is on its way (refused, or not sent): nothing to wait for or to read
            # what a closed trade left is looked at once a try (`LEFT_S`): the other trades need the calls and the poll
            ok, o = self.s.confirm_terminal(i, priority=True, looks=None if t.active else 1)
            if o is not None:
                self._book_sell(t, o)
            if not ok:
                return False
            if self._forget_stop(t, i):
                t.stop_is_leg = False
                self.save(t)
        return True

    def _left_legs(self, t: Trade) -> list[Leg]:
        """Every sell and stop of a closed trade whose end is not known."""
        legs = (self.s.ob.legs.get(c) for c in (*t.protect_cids, *t.exit_cids) if c not in self._ended)
        return [x for x in legs if x is not None and not x.terminal and x.state is not S.ABSENT]

    def end_left(self, fresh: bool, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """LO-7: a closed trade holds nothing, so an order of it that still works would sell lots nobody holds: a sell
        settled as lost arrived after all and filled beside the stop that rests again, or beside a later sell. Each is
        cancelled and confirmed ended as any stop is (`_end_stops`), again until it is, and paged once a trade while it
        lasts longer than PROTECT_WINDOW. Called every poll, after the open trades are worked."""
        listed = {o.id for o in open_orders if statuses.can_fill(o.status)}
        self._ended -= {o.client_order_id for o in open_orders}  # one that is listed after all has not ended
        for t in self.trades.values():
            if t.active or t.state != "closed":
                continue
            legs = self._left_legs(t)
            own = [t.stop_broker_id] if t.stop_is_leg and t.stop_broker_id in listed else []
            if not legs and not own:
                self._left.pop(t.trade_id, None)
                if t.trade_id in self._left_paged and self.resolve is not None:
                    self._left_paged.discard(t.trade_id)
                    self.resolve(f"ORDER_LEFT_BY_CLOSED_TRADE_T{t.page_no}")
                continue
            self._watch_stops(t, fresh, positions, open_orders)
            now = self.s.resolver.steady()
            since, tries, last = self._left.get(t.trade_id, (now, 0, now))
            if tries and (now - last).total_seconds() < LEFT_S[min(tries, len(LEFT_S)) - 1]:
                continue
            self._left[t.trade_id] = (since, tries + 1, now)
            left = [i for i in own if not self._end_stops(t, [i])]
            for x in legs:  # one without an id yet is the resolver's to find
                if x.broker_id and self._end_stops(t, [x.broker_id]):
                    self._ended.add(x.cid)
                else:
                    left.append(x.cid)
            if left and now - since >= PROTECT_WINDOW and t.trade_id not in self._left_paged:
                self._left_paged.add(t.trade_id)
                self._tpage(t, "ORDER_LEFT_BY_CLOSED_TRADE")

    def _forget_stop(self, t: Trade, broker_id: str) -> bool:
        """The stop has ended: when it was the trade's own, the trade has none now."""
        if broker_id != t.stop_broker_id:
            return False
        t.stop_broker_id, t.stop_cid = "", ""
        return True

    # ---- plumbing ----------------------------------------------------------------------------------------------
    def save(self, t: Trade, *, strict: bool = False) -> None:
        """Write the trade's file. F4: a write the disk refuses (an OSError: no space left, a read-only volume, an
        I/O error) is not raised into the work that asked for it.

        Why. Every step of an exit, a flatten and a stop that goes back saves the trade, and a save that raised
        stopped the step where it stood: after the stop's cancel and before the sell (lots with neither), before
        the stop that goes back under a refused or unfilled sell, or as a refusal to the engine for an exit whose
        sell was out. Skipping one such save helps nothing: on a full disk the next one fails too. So the rule is
        here, at the one place every save of a trade passes (`note`, `_tpage`, and the gateway's own saves too).

        What happens instead. The trade stays as it is in memory, which is what every decision in this process is
        made on (the files are read once, when the process starts: `OMS.__init__`). Its id is kept in `_unsaved`,
        the owner is paged TRADE_FILE_UNWRITABLE once for the episode (the first failed save while none is
        unsaved), and the whole file is written again by the trade's next save and by every poll (`save_again`).

        What a restart loses while a trade is unsaved, and why no second sell can follow, is in
        docs/state-machine.md ("A trade file that could not be written"). In short: a sell or a stop is in the
        journal before it is sent (oms/sender.py), a new process gives those legs back to their trade (`_relink`),
        a trade with a working sell sends no other (`_exit`, `_working_sell`), fills are booked from the legs again
        (`_book_sell_legs`), and a sell is never larger than what the trade and the account's fresh position still
        hold. An order the journal could not take either is found again at the broker (`find_lost`).

        The page is an event: fired at the first failed save of an episode, not again while that episode lasts
        (however long, and across a midnight), and never resolved. A later episode is fired again; core's pager sends
        it unless it sent the same page in the same half hour.

        `strict`: the error is raised after it is noted and paged. For the two saves where going on would be the
        unsafe choice: the save before an entry is sent (`open_trade`: no file, no entry) and the gateway's
        slippage count (`_count_slips`: a count that cannot be kept is a latch fault, as before; with no arming held it
        is paged and there is nothing to disarm).

        Anything but an OSError (a trade that cannot be written as JSON is a defect) is raised as before."""
        try:
            self.store.save(t)
        except OSError:
            first = not self._unsaved
            self._unsaved.add(t.trade_id)
            if first:
                self.page(TRADE_FILE_UNWRITABLE)
            if strict:
                raise
            return
        self._unsaved.discard(t.trade_id)

    def save_again(self) -> None:
        """F4: write again the file of every trade whose last save failed. Called every poll (the gateway's
        `_watch_conditions`), so a file catches up as soon as the disk has room, and the file of a trade that has
        closed since (which nothing else would save again) does too. A write that fails again is kept for the
        next poll and is not paged again."""
        for tid in sorted(self._unsaved):
            t = self.trades.get(tid)
            if t is None:
                self._unsaved.discard(tid)
            else:
                self.save(t)

    def note(self, t: Trade, *what: object) -> None:
        t.notes.append([to_utc_iso(self.now()), *[str(w) for w in what]])
        self.save(t)

    def _cid(self, t: Trade, kind: str) -> str:
        seq = self.s.ob.next_seq(t.trade_id, kind)
        return client_order_id(t.trade_id, kind, seq)

    def _quote(self, t: Trade) -> Quote | None:
        try:
            q = self.quotes.quote(t.symbol, t.option)
        except Exception:  # noqa: BLE001 — no quote is a deferral, never a crash of the exit path
            return None
        if q is not None and q.bid.is_finite() and q.bid > 0:  # with no bid the middle of the quote is no price
            self.marks[t.trade_id] = (q.mid, q.ts)
        return q

    def stop_owner(self, broker_id: str) -> str | None:
        """The active trade whose resting stop `broker_id` is (None: not a trade's stop)."""
        cid = self.s.ob.by_broker_id.get(broker_id)
        return next(
            (
                t.trade_id
                for t in self.trades.values()
                if t.active and (t.stop_broker_id == broker_id or (cid is not None and cid in t.protect_cids))
            ),
            None,
        )

    def active(self, engine: str | None = None) -> list[Trade]:
        return [t for t in self.trades.values() if t.active and (engine is None or t.engine == engine)]

    def find(self, engine: str, symbol: str) -> Trade | None:
        for t in self.active(engine):
            if t.symbol == symbol:
                return t
        return None

    def _collar(self, t: Trade) -> Decimal:
        return self.cfg.collar_option_pct if t.option else self.cfg.collar_stock_pct

    def _resting_sells(self, symbol: str, open_orders: list[BrokerOrder]) -> int:
        return sum(
            o.remaining
            for o in open_orders
            if o.symbol == symbol
            and o.side == "sell"
            and statuses.can_fill(o.status)
            and o.status != "held"
            and o.id not in self.s.gone
        )

    # ---- entry -------------------------------------------------------------------------------------------------
    def open_trade(self, t: Trade, req: OrderRequest) -> Trade:
        """Save the trade with its entry id, then send the entry (already checked by the guard). That save is
        strict (F4): with no file for the trade the error is raised and nothing is sent, as before."""
        self.trades[t.trade_id] = t
        self.save(t, strict=True)
        leg = self.s.send("entry", t.trade_id, t.engine, req, entry=True)
        if leg.state is S.REFUSED:
            t.state = "aborted"
            self.note(t, "ENTRY_REFUSED")
        else:
            self.save(t)
        return t

    def _book_entry(self, t: Trade) -> bool:
        leg = self.s.ob.legs.get(t.entry_cid)
        if leg is None or leg.filled_qty <= t.filled_qty:
            return False
        t.filled_qty, t.avg_entry = leg.filled_qty, leg.avg_price
        self.save(t)
        return True

    # ---- per poll ----------------------------------------------------------------------------------------------
    def sync(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        self._positions, self._orders = positions, open_orders
        if t.state in ("entering", "absent"):
            self._sync_entry(t)
        if t.state in ("open", "exiting"):
            failed: Exception | None = None
            for step in (self._late_entry_fills, self._book_sell_legs, self._judge_sells):
                try:
                    step(t)
                except Exception as e:  # noqa: BLE001 — raised below, once the trade has its stop (LO-2)
                    failed = failed or e
            if self._list_unread(t):
                if failed is not None:
                    raise failed
                return  # what is out stays out, and only what it fills is booked (`find_lost`)
            if self._working_sell(t) is not None:
                self._resume_exit(t, positions, open_orders)
            if t.state in ("open", "exiting"):
                self.protect(t, positions, open_orders)
            if failed is not None:
                raise failed
            self._move_remembered(t, positions, open_orders)

    def _sync_entry(self, t: Trade) -> None:
        leg = self.s.ob.legs.get(t.entry_cid)
        if leg is None:
            t.state = "aborted"
            self.note(t, "ENTRY_NOT_IN_OUTBOX")
            return
        if leg.unresolved and not self._entry_from_list(t, leg, self.s.resolver.unanswered(leg)):
            return  # the resolver settles it; nothing else is sent for this intent meanwhile (C1)
        if leg.state is S.ABSENT and leg.filled_qty == 0:
            if t.state != "absent":
                t.state = "absent"
                self.note(t, "ENTRY_ABSENT_AFTER_WINDOW")
            return
        if t.state == "absent":
            t.state = "entering"
            self.note(t, "ENTRY_LATE_EVIDENCE")
            self._tpage(t, "LATE_FILL_AFTER_ABSENT")
        try:
            parent = self.s.view(leg.broker_id) if leg.broker_id else self.s.read(leg)
            self._unanswered.pop(t.trade_id, None)
        except TransportError as e:
            self._say_refused(e)
            # an option's entry whose end and fill are known already needs no lookup, nor the list (LO-2): its stop's
            # level comes from the intent, and a price that is missing is asked for by `price_fills` (LO-19)
            known = t.option and leg.terminal
            if not known and not self._entry_from_list(t, leg):
                return
            parent = None  # an option's entry has no stop of its own at the broker
        self._book_entry(t)
        if leg.group_id and not t.group_id:
            t.group_id = leg.group_id
            self.save(t)
        if leg.state is S.FILLED and t.filled_qty >= t.qty:
            if not t.option and parent is not None:
                sl = stop_leg(parent)
                if sl is not None:
                    t.group_id = sl.group_id or ""
                    self._own_stop(t, sl)  # what it filled when it is not taken: `_read_own_stop`, before any send
            t.state = "open"
            self.note(t, "ENTRY_FILLED", t.filled_qty)
            return
        if t.filled_qty > 0:
            self._partial(t, leg.broker_id or "")
            return
        if leg.terminal:
            t.state = "aborted"
            self.note(t, "ENTRY_ENDED_UNFILLED", leg.status or leg.state)
            return
        if t.ttl_s is not None and leg.live:
            sent = dt.datetime.fromisoformat(t.entry_sent_at)
            if self.now() - sent >= dt.timedelta(seconds=t.ttl_s) and leg.broker_id:
                self.s.cancel(leg.broker_id, protective=False)  # an entry's cancel and its lookups are routine
                ok, _ = self.s.confirm_terminal(leg.broker_id)
                self._book_entry(t)
                if ok and t.filled_qty == 0:
                    t.state = "aborted"
                    self.note(t, "ENTRY_TTL_EXPIRED")
                elif t.filled_qty > 0:
                    self._partial(t, leg.broker_id)

    def _entry_from_list(self, t: Trade, leg: Any, failed: int | None = None) -> bool:
        """An option's entry that could not be looked up, two polls (or `failed` lookups) in a row, is looked for in the
        broker's order list (night B, case 3): its fill would otherwise never be known and its lots never have a stop.
        True: the list shows it, by our own order id with the same terms, and the broker's status, quantity and price
        are applied as a lookup's answer would be. Nothing is taken from a position. A list that cannot be read says
        nothing. A stock's entry is left alone: its stop is a leg of it, which the list does not tie to it, and it
        already rests once the entry has filled."""
        if not t.option:
            return False
        if failed is None:
            failed = self._polls_unanswered(t.trade_id)
        if failed < 2:
            return False
        rows = self._entry_list(leg)
        before = (leg.state, leg.filled_qty)
        if rows is not None and self.s.from_list(leg, rows):
            if (leg.state, leg.filled_qty) != before:
                self.note(t, "ENTRY_FROM_ORDER_LIST", leg.filled_qty)
            return True
        p = self._positions.get(t.symbol)
        lots = sum(x.held for x in self.active() if x.symbol == t.symbol)
        if self._list_misses >= 2 and ((t.held > 0 and not t.stop_broker_id) or (p is not None and p.qty > lots)):
            self._no_stop(t)
        return False

    def _polls_unanswered(self, key: str) -> int:
        """Counts this poll, once, as one more in a row in which this order could not be looked up."""
        n, rnd = self._unanswered.get(key, (0, -1))
        if rnd != self.s.turns.round:
            self._unanswered[key] = (n + 1, self.s.turns.round)
        return self._unanswered[key][0]

    def _sell_from_list(self, t: Trade, leg: Any) -> bool:
        """A sell of the trade that has left the open orders and could not be looked up, two polls in a row, is looked
        for in the order list as an entry is (V3-6): until its end is known its lots have neither a sell nor a
        stop. True: the list shows it. While neither tells its end and lots are without a stop, that is paged."""
        if self._polls_unanswered(leg.cid) < 2:
            return False
        rows = self._entry_list(leg)
        shown = rows is not None and self.s.from_list(leg, rows)
        if leg.terminal:
            self._told.add(leg.cid)
            self._read_again[leg.cid] = self.s.resolver.steady() + READ_AGAIN
            return True
        if shown:  # one such read may only be behind the open orders
            self._no_end[leg.cid] = self._no_end.get(leg.cid, 0) + 1
            self._gone_views.pop(leg.cid, None)  # it says the order works: the views that show it gone count anew
        covered = sum(o.remaining for o in self.stops_resting(t, self._orders))
        if covered < t.held and (
            (rows is not None and not shown) or self._list_misses >= 2 or self._no_end.get(leg.cid, 0) >= 2
        ):
            self._no_stop(t)
        return shown

    def _entry_list(self, asked: Leg) -> list[BrokerOrder] | None:
        """The order list for `asked` and every other such order: read at most once a round, and not again for 5, 10,
        20, then 30 s, so at most four times in any minute whatever the number of trades. None: not read now, or it
        could not be read, whatever the reason."""
        rnd, now = self.s.turns.round, self.s.resolver.steady()
        if rnd and self._list[0] == rnd:
            return self._list[1]
        if self._list_at is not None:
            since = (now - self._list_at).total_seconds()
            if since >= ENTRY_LIST_FRESH_S:
                self._list_tries = 0
            elif since < ENTRY_LIST_S[min(self._list_tries, len(ENTRY_LIST_S)) - 1]:
                return None
        legs = [x for t in self.active() if (x := self.s.ob.legs.get(t.entry_cid)) is not None and not x.terminal]
        legs += [x for c in self._unanswered if (x := self.s.ob.legs.get(c)) is not None and not x.terminal]
        legs.append(asked)  # its own end may be known already: then neither line above has it (LO-2)
        rows: list[BrokerOrder] | None = None
        try:
            rows = self.s.b.orders_since(min(self.s.resolver.history_from(x) for x in legs), priority=True)
            self._list_misses, sent = 0, True
        except Exception as e:  # noqa: BLE001 — a list not read, never a poll that ends here (LO-2)
            self._list_misses, sent = self._list_misses + 1, e.args[:1] not in NOT_SENT
        if sent:  # one that was refused before it was sent is tried again at the next poll
            self._list_tries, self._list_at = self._list_tries + 1, now
        self._list = (rnd, rows)
        return rows

    def _book_sell_legs(self, t: Trade) -> None:
        """E1: every exit, flatten and protect leg of the trade is followed to its terminal state, and its fills
        reduce the trade, whenever they land (an exit whose cancel was unconfirmed can fill a poll later)."""
        for cid in [*t.exit_cids, *t.protect_cids]:
            leg = self.s.ob.legs.get(cid)
            if leg is None or not leg.broker_id:
                continue
            if not leg.terminal:
                try:
                    answered = self._viewed(leg.broker_id) is not None
                    self._heard(cid, answered)
                except TransportError:
                    answered = False
                if answered:
                    self._unanswered.pop(cid, None)
                elif not self._sell_from_list(t, leg):  # a 404 for an order the broker took is no answer either
                    continue
            elif cid in self._read_again:
                self._read_once_more(leg)
            if t.book_sell(leg.broker_id, leg.filled_qty, leg.avg_price):
                self.note(t, "SELL_FILL_BOOKED", leg.kind, leg.filled_qty)
        if t.held <= 0:
            self._closed(t, t.exit_reason or "exit")

    def _read_once_more(self, leg: Leg) -> None:
        """LO-8: only the order list told this end, and its row may lack a fill. The order is read by its id until one
        answer comes, READ_AGAIN apart, as routine traffic; what it says is applied, and the caller books it."""
        now, due = self.s.resolver.steady(), self._read_again[leg.cid]
        if leg.broker_id is None or now < due:
            return
        self._read_again[leg.cid] = now + READ_AGAIN
        with contextlib.suppress(TransportError):
            if self.s.read_id(leg.broker_id) is not None:
                del self._read_again[leg.cid]

    def price_fills(self, today: str) -> None:
        """LO-19: a fill the broker told without its price is asked for until it has one, in two polls and then every
        GONE_VIEWS_S: by the order's id, and when that got no answer twice in the order list. The lots of a sale without a
        price are sold (`Trade.held`), but the sale is not booked, and a trade without its entry's price counts nothing in
        the loss limits either; so the trades of the day that closed are asked about too, and on later days those that sold
        lots without a price (FP-1).

        No read while any trade holds a lot (FP-2): one that gets no answer takes 13 s, and with one such call in the
        last 120 s the rule for a lost lease store has no time left to close anything (risk/database_lost.py)."""
        holds = self._any_lots()
        for t in self.trades.values():
            start = self.s.resolver.steady()
            overdue = start - self._unknown_since.get(t.trade_id, start) >= FILL_PRICE_WAIT and not t.price_overdue
            if not t.active and t.date != today and not t.unpriced:
                continue
            for cid in (t.entry_cid, *t.exit_cids, *t.protect_cids):
                leg = self.s.ob.legs.get(cid)
                if leg is None or not leg.broker_id or not leg.filled_qty or leg.avg_price is not None:
                    if leg is not None and leg.broker_id in t.unpriced:
                        self._book_leg(t, leg.broker_id)  # the stream told the price when the trade was closed (FP-1)
                    continue
                if holds:
                    continue
                key, now = f"price:{cid}", self.s.resolver.steady()
                tries, last = self._price_asked.get(cid, (0, now))
                if tries >= 2 and (now - last).total_seconds() < GONE_VIEWS_S and not overdue:
                    continue  # once more right before it is paged
                self._price_asked[cid] = tries + 1, now
                try:
                    self.s.read_id(leg.broker_id)
                    self._unanswered.pop(key, None)
                except TransportError:
                    if self._polls_unanswered(key) >= 2 and (rows := self._entry_list(leg)) is not None:
                        self.s.from_list(leg, rows)
                if cid != t.entry_cid:
                    self._book_leg(t, leg.broker_id)  # a closed trade is worked no more: its price is booked here
            # the stop the broker made with a stock's entry is an order of the trade that no leg here is (FP-1)
            for made in [i for i in t.unpriced if i not in self.s.ob.by_broker_id]:
                known = self.s.known(made)  # what the stream told of it, with no call
                if known is not None and known.filled_avg_price and known.filled_qty >= t.unpriced[made]:
                    self._book_sell(t, known)
                    continue
                if holds:
                    continue
                tries, last = self._price_asked.get(made, (0, start))
                if tries < 2 or (start - last).total_seconds() >= GONE_VIEWS_S or overdue:
                    self._price_asked[made] = tries + 1, start
                    with contextlib.suppress(TransportError):
                        if (o := self.s.read_id(made)) is not None:
                            self._book_sell(t, o)
            entry = self.s.ob.legs.get(t.entry_cid)
            own = entry.avg_price if entry is not None and t.filled_qty else None
            if own not in (None, t.avg_entry) and (t.avg_entry is None or _noted(t, ENTRY_PRICE_SHOWN)):
                t.avg_entry = own
                self.save(t)
                self.note(t, "ENTRY_PRICE_LATE", t.avg_entry)
            if not t.result_unknown:
                self._unknown_since.pop(t.trade_id, None)
            elif overdue:
                self.note_once(t, "FILL_PRICE_MISSING")
            else:
                self._unknown_since.setdefault(t.trade_id, start)

    def _any_lots(self) -> bool:
        """A trade holds a lot, or its entry can still fill, or is told as filled and that is not booked yet. An entry
        that has ended without a fill, or that the broker is found never to have had (`absent`), is none of these."""
        legs = self.s.ob.legs
        return any(
            t.held > 0
            or t.state == "entering"
            or ((e := legs.get(t.entry_cid)) is not None and e.filled_qty > t.filled_qty)
            for t in self.active()
        )

    def entry_prices_shown(self, positions: Mapping[str, Position], today: str) -> None:
        """FP-2: an engine works its trade only with the entry's price. While the order has not told it, it is the
        average of the position in this poll's own view (`positions`), with no call: only of a row that is exactly
        this trade's lots, none of them sold, on a symbol no other trade has or had today (a late row would lend its
        price). `price_fills` puts the order's own price in its place. A figure: no stop, sell or size here uses it."""
        for t in self.active():
            row = positions.get(t.symbol)
            if t.avg_entry is not None or t.held <= 0 or t.sells or t.unpriced or row is None:
                continue
            exact = row.qty == t.held and row.broker_qty in (None, row.qty) and row.avg_entry_price > 0
            others = (x for x in self.trades.values() if x is not t and x.symbol == t.symbol)
            if exact and not any(_of_today(x, today) for x in others):
                t.avg_entry = row.avg_entry_price
                self.note(t, ENTRY_PRICE_SHOWN, t.avg_entry)

    def _late_entry_fills(self, t: Trade) -> None:
        """An open trade whose entry is not known terminal (the H1 timer ran out before the cancel was confirmed):
        keep cancelling it and keep booking its fills, so a late fill is protected, never an unknown position."""
        leg = self.s.ob.legs.get(t.entry_cid)
        if leg is None or not leg.broker_id:
            return
        if leg.terminal and leg.filled_qty <= t.filled_qty:
            return  # its end is known, and so is every fill: the stream may have told some the trade does not have
        if not leg.terminal:
            try:
                self.s.read_id(leg.broker_id)
                self._unanswered.pop(t.trade_id, None)
            except TransportError as e:
                self._say_refused(e)
                if not self._entry_from_list(t, leg):
                    return
        if not leg.terminal:
            self.s.cancel(leg.broker_id, protective=False)
        # E16: the parent completed after the H1 timer: its OTO leg is live and is this trade's stop. Read before the
        # fills are booked: when that fails, both are tried again at the next poll, and no second stop goes out
        done = leg.state is S.FILLED and not t.option and not t.stop_broker_id
        parent = self.s.read_id(leg.broker_id) if done else None
        if self._book_entry(t):
            self.note(t, "ENTRY_FILL_AFTER_OPEN", t.filled_qty)
        if parent is not None:
            sl = stop_leg(parent)
            if sl is not None and statuses.can_fill(sl.status) and self._own_stop(t, sl):
                t.group_id = sl.group_id or t.group_id
                self.note(t, "OTO_LEG_ADOPTED")

    def _stop_tied(self, t: Trade) -> bool:
        """A stop of ours (`-p<n>`) is tied to the trade and is not known to have ended (its outcome may be unknown)."""
        leg = self.s.ob.legs.get(t.stop_cid) if t.stop_cid else None
        return leg is not None and not leg.terminal and leg.state is not S.ABSENT

    def _own_stop(self, t: Trade, sl: BrokerOrder) -> bool:
        """FX-2: `sl` is the stop the broker made with this trade's filled entry (its OTO leg). Make it the trade's
        stop, unless a stop or a sell of ours came after it. A later stop that is tied and has not ended stays: the
        entry's own one ended before that was sent, and put over it would leave the one that rests to nobody. With no
        such stop it is taken while it can still fill. One that has ended is taken only by a trade that never sent
        another order: then its fill is the trade's close, or it is missing and paged (`_protect`). Is it the trade's
        stop now?"""
        if self._stop_tied(t) or (not statuses.can_fill(sl.status) and (t.protect_cids or t.exit_cids)):
            return False
        t.stop_cid, t.stop_broker_id, t.stop_is_leg = "", sl.id, True
        return True

    def _partial(self, t: Trade, entry_broker_id: str) -> None:
        """H1: a partial fill is not protected by the OTO leg. Cancel the rest, CONFIRM, then a standalone stop."""
        if not t.h1_started_at:
            t.h1_started_at = to_utc_iso(self.now())
            self.note(t, "H1_PARTIAL_FILL", t.filled_qty, t.qty)
        leg = self.s.ob.legs[t.entry_cid]
        if not leg.terminal:
            if leg.state is not S.CANCEL_REQUESTED:
                self.s.cancel(entry_broker_id)
            # H1 protects lots already filled: the cancel and its confirmation come before their stop can rest
            ok, parent = self.s.confirm_terminal(entry_broker_id, priority=True)
            self._book_entry(t)
            if not ok and not self._rest_ended(t, leg):
                self._h1_timer(t)
                return
            if parent is not None:  # the held leg is cancelled with its parent; it must be terminal too
                sl = stop_leg(self.s.read_id(entry_broker_id) or parent)
                if sl is not None and not statuses.is_terminal(sl.status):
                    ok2, _ = self.s.confirm_terminal(sl.id, priority=True)
                    if not ok2:
                        self._h1_timer(t)
                        return
        self._book_entry(t)
        t.state = "open"
        if not self._stop_tied(t):  # FX-2: after a restart one can rest already, for these lots
            t.stop_broker_id, t.stop_is_leg = "", False
        self.note(t, "H1_PARENT_CANCEL_CONFIRMED", t.filled_qty)

    def _rest_ended(self, t: Trade, leg: Leg) -> bool:
        """LO-6 (c): no lookup confirms that the rest of a part-filled purchase has ended (a 404 included), two polls
        in a row: the broker's order list may. Only an end it shows counts, never a missing row: the rest may still fill."""
        if not t.option or self._polls_unanswered(f"{t.trade_id} rest") < 2:
            return False
        rows = self._entry_list(leg)
        return rows is not None and self.s.from_list(leg, rows) and leg.terminal

    def _h1_timer(self, t: Trade) -> None:
        started = dt.datetime.fromisoformat(t.h1_started_at)
        if self.now() - started >= dt.timedelta(seconds=self.cfg.h1_timer_s):
            self.note(t, "H1_TIMER_EXPIRED")
            self._tpage(t, "H1_PROTECTION_TIMEOUT")
            t.state = "open"
            t.protect_given_up = True
            self.save(t)

    def _hold_active(self, t: Trade) -> bool:
        if self.s.outage.late():
            return False  # DB-3: no sell follows any more, so no stop is held back for one
        return bool(t.exit_hold_until) and self.now() < dt.datetime.fromisoformat(t.exit_hold_until)

    def _book_sell(self, t: Trade, o: BrokerOrder) -> int:
        told = t.told(o.id)
        n = t.book_sell(o.id, o.filled_qty, o.filled_avg_price)
        if t.told(o.id) != told and not n:
            self.save(t)  # sold, its price is still to come: no other record has it for a stop the broker made
        if n:
            self.save(t)
            if not CLIENT_ORDER_ID_RE.fullmatch(o.client_order_id or "") and (
                o.id == t.stop_broker_id or (t.group_id and o.group_id == t.group_id)
            ):
                # H4: the broker-made stop leg of this trade's OTO entry filled. Its fills are booked only here, so
                # the journal has its row only from here: the broker's order (its filled_at) under the trade's id
                if not t.protected_at:
                    # it filled before any poll saw it resting: it rested from the broker's own submitted_at, which
                    # `raw` carries. The trade is `protected` first, then the fill, so R1 never reads it as unknown
                    self.s.ob.protection("protected", t.trade_id, t.engine, order=o, keep_order=True)  # never raises
                    at = o.submitted_at or self.now()
                    t.protected_at = to_utc_iso(at)
                    with contextlib.suppress(Exception):
                        self.save(t)
                ev = "fill" if o.filled_qty >= o.qty else "partial_fill"
                self.s.ob.protection(ev, t.trade_id, t.engine, order=o, filled=True)  # never raises
        return n

    def protect(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """Keep one resting stop for the trade's lots (#716). Called every poll. Never under a working sell: the stop
        goes back once that sell has ended (review B b). Its protective calls use the calls the trade holds."""
        if self._list_unread(t):
            return  # a sell of these lots may be out, unknown to us: no stop is sent, moved or cancelled (`find_lost`)
        # What the stop's read-back may leave of the calls the trade holds. A stop this gateway cancelled (or none
        # at all) is followed by one call, the stop that rests again. A stop that still rests may turn out to be
        # the wrong size (a partial's remainder after its sell was refused): cancel, confirm and rest follow, and
        # the read never eats into those three.
        gone = not t.stop_broker_id or self._cancel_asked(t.stop_broker_id)
        with self.s.spending(t.trade_id, self.s.outage.stop_calls() if gone else RESIZE_CALLS):
            self._protect(t, positions, open_orders)

    def _protect(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        self._book_told(t)
        if self._working_sell(t) is not None:
            return
        if not t.stop_cid and not t.stop_broker_id:
            # A2: a stop of this trade settled ABSENT that the broker reports later (its lookups lagged) rests at the
            # broker and holds the lots: it is the trade's stop again, never left beside a second one no exit cancels
            late = next(
                (
                    x
                    for c in reversed(t.protect_cids)
                    if (x := self.s.ob.legs.get(c)) and x.live and (x.reopened or x.cid in self._shown_late)
                ),
                None,
            )
            if late is not None and late.broker_id:
                t.stop_cid, t.stop_broker_id = late.cid, late.broker_id
                self.note(t, "STOP_FOUND_LATE")
            elif (first := self._open_end(t)) is not None and self._just_refused(first):
                return  # settled as never arrived, and the broker says its lots are held (LO-16)
        if t.stop_cid and not t.stop_broker_id:
            sleg = self.s.ob.legs.get(t.stop_cid)
            if sleg is not None and sleg.broker_id:
                t.stop_broker_id = sleg.broker_id
            elif sleg is not None and sleg.unresolved:
                if self.s.resolver.overdue(sleg) and self._lots_free(sleg):
                    # no lookup by our id is answered, and the views show its lots free: settled as a lost sell is
                    # (`settle_lost`), unless the order history has it or cannot be read (LO-3)
                    self.s.resolver.never_arrived(sleg)
                if sleg.state is not S.ABSENT:
                    return  # its outcome is not known yet: never a second stop on top
        cur: BrokerOrder | None = None
        if t.stop_broker_id:
            own, answered = self.s.ob.legs.get(self.s.ob.by_broker_id.get(t.stop_broker_id, "")), True
            try:
                cur = self._viewed(t.stop_broker_id)
            except TransportError:
                answered = False
            if cur is not None:
                self._book_sell(t, cur)
            elif own is None:  # a leg of a stock's entry: no order of its own in the outbox, a 404 is all there is
                if not answered:
                    return
            elif not (own.terminal or self._lots_free(own)):
                return  # no answer, or a 404: not known to have ended, and never a second stop on top (LO-1)
        if t.held <= 0:
            self._closed(t, "stop")
            return
        if cur is None or statuses.is_terminal(cur.status):
            left = [o for o in self.stops_resting(t, open_orders) if o.id != t.stop_broker_id]
            if left and (cid := self.s.ob.by_broker_id.get(left[0].id)) is not None:
                # its own stop ended (or never arrived) and another of its stops rests: that one is its stop now
                t.stop_cid, t.stop_broker_id, t.stop_is_leg = cid, left[0].id, False
                self.note(t, "PART_STOP_IS_THE_STOP")
                cur = left[0]
        if (
            cur is not None
            and t.stop_move_cancel == cur.id
            and cur.id in self._lost_cancels
            and statuses.is_resting_protection(cur)
            and not self._cancel_asked(cur.id)
        ):
            # read resting again, a poll after its cancel was taken as lost and with no new one asked: the mark
            # goes. A stop that ends from here on was not ended by this gateway, and is a missing stop.
            self._lost_cancels.discard(cur.id)
            t.stop_move_cancel = ""
            self.save(t)
        if cur is not None and statuses.is_resting_protection(cur) and self._cancel_overdue(cur.id):
            try:
                cur = self.s.read_id(cur.id, priority=True)  # not the snapshot: the broker's answer now
            except TransportError:
                return
            if cur is not None and statuses.is_resting_protection(cur):
                # asked CANCEL_OVERDUE_S ago, not asked again since, and the broker still shows it resting with no
                # cancel pending: that cancel is taken as lost. The stop is the trade's stop again and what the
                # trade held for the time after it goes back (below, or when a resize finds room). It is never
                # cancelled again on a guess; an exit or a remembered stop move that still wants it gone asks
                # anew, with its calls held.
                self.s.cancel_asked.discard(cur.id)
                self.s.cancel_answered.discard(cur.id)
                self._asked_at.pop(cur.id, None)
                self._followed.pop(cur.id, None)
                self._lost_cancels.add(cur.id)
                self.note(t, "STOP_CANCEL_NOT_LANDED", cur.id)
            elif cur is not None:
                self._book_sell(t, cur)
                if t.held <= 0:
                    self._closed(t, "stop")
                    return
        pos_now = positions.get(t.symbol)
        target = min(t.held, pos_now.qty) if pos_now is not None and pos_now.qty > 0 else t.held
        if self._part_stops(t, cur, target, positions, open_orders):
            return
        if cur is not None and statuses.is_resting_protection(cur) and cur.remaining == target:
            self._resized(t)
            if not self._cancel_asked(cur.id):
                # every lot is under its stop and this gateway never asked for its cancel: what the trade still
                # holds (a partial that sold, an exit that stopped before its cancel) goes back to the windows
                self._stop_is_back(t)
            self._protection_seen(t, cur)
            self._stop_limit_watch(t, cur, positions, open_orders)
            if t.protect_given_up and t.given_up_stop == t.stop_cid != "" and not self.s.outage.way_back():
                self._give_up(t, positions, open_orders)  # the lease store is back: the close goes on
            return  # protected at the broker
        if cur is not None and cur.status == "held":
            return  # an OTO leg before the parent completes: H1 handles it, never counted as protection
        if cur is not None and statuses.can_fill(cur.status) and not statuses.is_resting_protection(cur):
            return  # being cancelled or replaced: wait for it to end
        if self._hold_active(t):
            return
        if cur is not None and statuses.is_resting_protection(cur):  # the wrong size: cancel, confirm, rest anew
            wait, had = self._resize_wait.get(t.trade_id), self.s.holding(t.trade_id)
            if wait is not None and self.now() < wait[1] and not self._cancel_asked(cur.id):
                return  # its last cancel was not taken: the next try waits its time
            if not self.s.reserve(t.trade_id, RESIZE_CALLS):
                if self._cancel_asked(cur.id) and self.s.holding(t.trade_id) >= RESIZE_CALLS - 1:
                    return  # its cancel is asked, and the read and the stop that follow are held: wait for it
                if t.notes[-1][1:2] != ["STOP_RESIZE_DEFERRED_BUDGET"]:
                    self.note(t, "STOP_RESIZE_DEFERRED_BUDGET")
                return  # the stop that rests stays: it is never cancelled on a guess that the new one will go out
            if not self.s.cancel(cur.id) and not self._cancel_asked(cur.id):
                # no cancel of ours is on its way (refused, or not sent): nothing to read for one. The stop rests
                # on, what was held for the resize goes back, and the next try waits, longer each time
                self._resize_waits(t, wait[0] if wait is not None else 0, short=cur.remaining < target)
                if not had:
                    self.s.release(t.trade_id)
                return
            lost = self.s.outage.way_back() > 0
            with self.s.spending(t.trade_id, self.s.outage.stop_calls()) if lost else contextlib.nullcontext():
                ok, o = self.s.confirm_terminal(cur.id, priority=True)
            if o is not None:
                self._book_sell(t, o)
            if not ok:
                self.note(t, "STOP_RESIZE_DEFERRED")
                return
            if t.held <= 0:
                self._closed(t, "stop")
                return
        elif (
            (t.stop_broker_id or t.stop_cid)
            # a stop a move asked to cancel is gone, not missing, however late that cancel lands; a move that
            # was only held back (no cancel asked) hides nothing: the broker ended that stop, not this gateway
            and not (t.stop_move_cancel and t.stop_move_cancel == t.stop_broker_id)
            and not self._rate_limited(t.stop_cid)
            and not self._cancel_asked(t.stop_broker_id)  # a stop this gateway cancelled is gone, not missing
            and not self._never_arrived(t)
        ):
            if not self.s.outage.keeps_trying(t.trade_id):  # not counted then, so nothing to take back (LO-16)
                self._missed[t.trade_id] = self.s.ob.by_broker_id.get(t.stop_broker_id, t.stop_cid)
                t.rerests += 1
            t.rerest_due = True
            self.note(t, "PROTECT_MISSING", t.rerests)
            self._tpage(t, "PROTECT_MISSING")
            self.s.ob.protection(  # H4 evidence, after the note and the page; it never raises
                "protect_missing",
                t.trade_id,
                t.engine,
                client_order_id=t.stop_cid,
                broker_order_id=t.stop_broker_id,
                reason_code="PROTECT_MISSING",
            )
        keep = self.s.outage.keeps_trying(t.trade_id)
        if keep and t.trade_id in self.s.outage.refused:
            return  # the broker refused it earlier in this poll
        if keep and not self.s.outage.was_given_up(t.trade_id):
            t.protect_given_up = False  # given up earlier in this outage: no sell may go, so the stop is tried again
        if keep and t.protect_given_up and not self.s.reserve(t.trade_id, self.s.outage.stop_calls()):
            return  # given up before it: its tries never take the last calls, the other trades may need them
        t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False
        if t.protect_given_up and not keep:
            self._give_up(t, positions, open_orders)
            return
        if not keep and t.rerests > self.cfg.max_rerest:
            t.protect_given_up = True
            self.note(t, "PROTECT_GIVEN_UP")
            self._give_up(t, positions, open_orders)
            return
        pos = positions.get(t.symbol)
        if pos is None or pos.qty <= 0:
            self.note(t, "FLAT_READ_LAGGING")  # our fills say we hold: a lagging read, not a close (#713/#717)
            return
        others = self._resting_sells(
            t.symbol, [o for o in open_orders if o.id not in (t.stop_broker_id, cur.id if cur else "")]
        ) + self._unseen(t, open_orders)
        # E1/E20: protect what is actually there. Never more than the position less other resting sells (no short),
        # and the broker's own qty_available, when larger, is allowed (our own count can lag a cancel).
        room = max(pos.qty - others, min(pos.qty_available, pos.qty))
        qty = min(t.held, room)
        if qty <= 0:
            self.note(t, "STOP_NO_ROOM", pos.qty, others)
            self._tpage(t, "UNPROTECTED_NO_ROOM")
            return
        if qty < t.held:
            self._tpage(t, "PROTECTED_SHORTFALL")
        codes = exit_codes("sell", qty, pos.qty, pos.qty - room)
        if codes:
            self.note(t, "STOP_REFUSED_BY_GUARD", *codes)
            return
        if t.stop_deferred is not None and self._passed(t, t.stop_deferred):
            self._drop_level(t)  # the market is at or under it: the stop goes back where it was
        price = max(t.stop_price, t.stop_deferred or Decimal(0))
        req = stop_request(self._cid(t, "protect"), t.symbol, qty, t.asset_class, price, t.stop_limit)
        leg = self.s.send("protect", t.trade_id, t.engine, req, entry=False)
        t.protect_cids.append(leg.cid)
        self.stop_rate_limited.discard(t.trade_id)
        if leg.state is S.REFUSED:
            if keep and t.stop_deferred is None:
                self.s.outage.refused.add(t.trade_id)
            if leg.reason == "BROKER_RATE_LIMITED":  # transient: tried again next poll, never a reason to give up
                self.note(t, "STOP_RATE_LIMITED")
                self.stop_rate_limited.add(t.trade_id)  # the gateway pages it, as one condition for every trade
                return
            if self._held_by_a_stop(t, leg):
                return
            if t.stop_deferred is not None:
                # a remembered level the broker does not take is tried once: it is dropped, and the stop rests
                # at its own price in this same poll. Never the way to a give-up.
                self._drop_level(t)
                self._protect(t, positions, open_orders)
                return
            t.rerests += 0 if keep else 1
            if not keep and leg.reason == "BROKER_REJECTED_403":  # what an order nobody knows of these lots causes
                self._stops_refused[t.trade_id] = self._stops_refused.get(t.trade_id, 0) + 1  # `_give_back`
            self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)
            if not keep and t.rerests > self.cfg.max_rerest:
                t.protect_given_up = True
                self._give_up(t, positions, open_orders)
            return
        if t.stop_deferred is not None:
            t.stop_price, t.stop_deferred = price, None
            self._moves_ended(t, "MOVED")
        t.stop_move_cancel = ""
        t.stop_move_tries, t.stop_move_retry_at = 0, ""
        t.stop_cid, t.stop_broker_id = leg.cid, leg.broker_id or ""
        t.given_up_stop = leg.cid if t.protect_given_up else ""
        self._stop_is_back(t)  # the stop rests again: what the trade still held goes back to the window
        self.note(t, "PROTECTED", t.held)

    def _stop_is_back(self, t: Trade) -> None:
        """What the trade held goes back; past the cut-off (DB-3) all but the read of each of its stops at the broker."""
        stops = 1 + self.second_stop_calls(t) // SECOND_STOP_CALLS
        self.s.release(t.trade_id, keep=(self.s.outage.stop_calls() - 1) * stops if self.s.outage.late() else 0)

    def _never_arrived(self, t: Trade) -> bool:
        """The trade's stop was given back to it after a crash (`_relink`) and the broker never had it: no stop was
        lost, so it uses up none of the trade's tries. A crash at every start would otherwise end in a give-up."""
        leg = self.s.ob.legs.get(t.stop_cid)
        return leg is not None and leg.cid in t.relinked and leg.state is S.ABSENT and not leg.broker_id

    def _resize_waits(self, t: Trade, tries: int, *, short: bool) -> None:
        """The cancel of a wrong-size stop was not taken: the resize is tried again after 5 s, then twice as long
        each time, 60 s at most (kept in this process only: a new one tries at its first poll). Noted once. A
        stop for fewer lots than held (`short`) waits RESIZE_SHORT_MAX_S at most, and is paged while it waits
        (STOP_UNDERSIZED, a warning: once, resolved by `_resized`)."""
        wait = min(MOVE_BACKOFF_S * 2**tries, RESIZE_SHORT_MAX_S if short else MOVE_BACKOFF_MAX_S)
        self._resize_wait[t.trade_id] = (tries + 1, self.now() + dt.timedelta(seconds=wait))
        if t.notes[-1][1:2] != ["STOP_RESIZE_DEFERRED"]:
            self.note(t, "STOP_RESIZE_DEFERRED")
        if short and t.trade_id not in self._undersized:
            self._undersized.add(t.trade_id)
            self._tpage(t, "STOP_UNDERSIZED")

    def _resized(self, t: Trade) -> None:
        """The trade's stop reads at the right size, or the trade has closed: the wait of a resize starts from
        5 s again, and a STOP_UNDERSIZED page still open is resolved."""
        self._resize_wait.pop(t.trade_id, None)
        if t.trade_id in self._undersized:
            self._undersized.discard(t.trade_id)
            if self.resolve is not None:
                self.resolve(f"STOP_UNDERSIZED_T{t.page_no}")

    def _move_remembered(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """Every poll: make the stop move that was held back (`STOP_MOVE_DEFERRED`), at the highest level asked.
        It goes through `move_stop` itself, so through the same room check and the same held calls as a move the
        engine asks (an open trade only): with no room the stop rests on and nothing is held. Only while the old
        stop still rests with no cancel out; a stop whose cancel is out is rested at the level when the cancel lands
        (`_protect`)."""
        if t.stop_deferred is None or self._hold_active(t):
            return  # an exit holds this stop back: it is not cancelled under the hold, the level waits
        if not t.stop_broker_id or self._cancel_asked(t.stop_broker_id):
            return
        now = self.now()
        if t.stop_move_retry_at and now < dt.datetime.fromisoformat(t.stop_move_retry_at):
            return  # its last cancel was not taken: it waits its time
        if self._flatten_at is not None and (now - self._flatten_at).total_seconds() < FLATTEN_QUIET_S:
            return  # a flatten is being asked: nothing of the budget goes to a stop move
        try:
            self.s.lease.assert_may_reduce()
        except Exception:  # noqa: BLE001 — no writer's right: the cancel would be refused, so nothing is read for it
            return
        if self._passed(t, t.stop_deferred):
            self._drop_level(t)  # a stop there would be refused: the resting one is not cancelled for it
            return
        if self.move_stop(t, t.stop_deferred, positions, open_orders, again=True) == "STOP_MOVE_DEFERRED":
            self._still_waits(t)

    def _wait_starts(self, t: Trade) -> None:
        """A level is about to be remembered: with none remembered yet, its wait starts now."""
        if t.stop_deferred is None:
            t.stop_move_since, t.stop_move_paged = to_utc_iso(self.now()), False

    def _noted_ago(self, t: Trade, code: str) -> float:
        """Seconds since the trade's last note `code` (never noted: for ever)."""
        at = next((n[0] for n in reversed(t.notes) if n[1:2] == [code]), None)
        return float("inf") if at is None else (self.now() - dt.datetime.fromisoformat(at)).total_seconds()

    def _still_waits(self, t: Trade) -> None:
        """A poll tried the remembered move of an open trade and it still waits. Over MOVE_PAGE_AFTER_S after the
        level was first held back that is paged, once a wait (a warning: the stop rests at its old price all
        the while). The start of the wait and the page are kept with the trade."""
        now = self.now()
        if not t.stop_move_since:  # a file from before the start was kept: counted from here
            t.stop_move_since = to_utc_iso(now)
            self.save(t)
            return
        waited = (now - dt.datetime.fromisoformat(t.stop_move_since)).total_seconds()
        if not t.stop_move_paged and waited > MOVE_PAGE_AFTER_S:
            t.stop_move_paged = True
            self.note(t, "STOP_MOVE_WAITING")
            self._tpage(t, "STOP_MOVE_WAITING")

    def _passed(self, t: Trade, level: Decimal) -> bool:
        """The market is at or under `level`: the bid, or with no bid the last price this gateway had for the
        trade. With no price known at all, it is not known to have passed."""
        q = self._quote(t)
        if q is not None and q.bid.is_finite() and q.bid > 0:
            return level >= q.bid
        last = self.marks.get(t.trade_id)
        return last is not None and level >= last[0]

    def _drop_level(self, t: Trade) -> None:
        """Give up a remembered stop level, as a move the broker refused: the stop keeps its own price."""
        level, t.stop_deferred = t.stop_deferred, None
        t.stop_move_tries, t.stop_move_retry_at = 0, ""
        self._moves_ended(t, "STOP_MOVE_REFUSED")
        self.note(t, "STOP_MOVE_REFUSED", level)

    def _moves_ended(self, t: Trade, how: str) -> None:
        """The protect intents that were answered STOP_MOVE_DEFERRED and still wait now have their end, which the
        engine reads on its intent (`Gateway.intent_view`): MOVED, or STOP_MOVE_REFUSED."""
        for iid, end in t.stop_moves.items():
            if not end:
                t.stop_moves[iid] = how

    def _cancel_asked(self, broker_id: str) -> bool:
        """This gateway asked the broker to cancel the stop `broker_id` (and was not refused). The order may read as
        resting for as long as the broker takes: the cancel can still land, so the trade keeps the calls that rest
        its stop again until the cancel is taken as lost (`_cancel_overdue`)."""
        return broker_id in self.s.cancel_asked

    def follow_cancel(self, t: Trade) -> None:
        """LO-4: a stop's cancel is out and this poll has no view, so nobody else would learn that it landed. The stop
        is read by its id FOLLOW_AFTER_S after the first such poll, when the exit's hold ends, and as often again after
        that. The first two may use a call the trade holds for it, never the stop's own. What follows (the stop again, or the sell) is `sync`'s and the exit's, as ever."""
        sid = t.stop_broker_id
        if t.state not in ("open", "exiting") or not sid or not self._cancel_asked(sid):
            return
        if self._working_sell(t) is not None or self.s.outage.follows(t.trade_id):
            return  # with the lease store lost the rule reads it, once a poll (DB-3): what is held is for its way back
        known = self.s.known(sid)
        if known is not None and statuses.is_terminal(known.status):
            return  # its end is known, its fills with it: what follows is `sync`'s, on a view one more read would age
        at, reads = self._followed.setdefault(sid, (self.now(), 0))
        if (self.now() - at).total_seconds() < (FOLLOW_AFTER_S if not reads else reads * self.cfg.exit_hold_s):
            return
        self._followed[sid] = (at, reads + 1)
        with self.s.spending(t.trade_id, 1 if reads < 2 else NO_HELD_READS), contextlib.suppress(TransportError):
            self.s.read_id(sid, priority=True)

    def _still_asks(self, t: Trade) -> None:
        """An exit asked again was held from its stop's cancel only by the rate budget (its position read found
        no call): the wait of a cancel already out starts again (`_cancel_overdue`). An exit that reaches the
        cancel asks it again itself. One stopped for any other reason (a halt, no price, a read that failed at
        the broker, lots the account does not show) starts nothing again: the cancel is taken as lost in its
        time, and what the trade holds goes back."""
        if t.stop_broker_id and self._cancel_asked(t.stop_broker_id):
            self._asked_at.pop(t.stop_broker_id, None)

    def _cancel_overdue(self, broker_id: str) -> bool:
        """The stop's cancel was asked CANCEL_OVERDUE_S ago or more and has not been asked again since. Counted
        from the poll that first saw the ask; every new ask starts the wait again, and so does an exit asked again
        that is held from the cancel by the rate budget alone (`_still_asks`)."""
        if broker_id not in self.s.cancel_asked:
            return False
        asks, now = self.s.cancel_asks.get(broker_id, 0), self.now()
        seen = self._asked_at.get(broker_id)
        if seen is None or seen[0] != asks:
            self._asked_at[broker_id] = (asks, now)
            return False
        return (now - seen[1]).total_seconds() >= CANCEL_OVERDUE_S

    def _stop_limit_watch(
        self, t: Trade, cur: BrokerOrder, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> None:
        """E13 (re-review B e): a stop-limit whose stop has TRADED through (a print at or below the stop, not a bid
        dipping in a wide spread) and which has not filled within 10 s is no protection: it is replaced by a PLAIN
        stop (cancel, confirm, rest). Never a collared limit or a market order."""
        if cur.type != "stop_limit" or cur.stop_price is None:
            return
        q = self._quote(t)
        crossed = q is not None and not q.halted and q.last_trade is not None and q.last_trade <= cur.stop_price
        if not crossed:
            if t.stop_crossed_at:
                t.stop_crossed_at = ""
                self.save(t)
            return
        if not t.stop_crossed_at:
            t.stop_crossed_at = to_utc_iso(self.now())
            self.save(t)
            return
        if self.now() - dt.datetime.fromisoformat(t.stop_crossed_at) >= STOP_LIMIT_GRACE:
            self.note(t, "STOP_LIMIT_UNFILLED")
            self._tpage(t, "STOP_LIMIT_UNFILLED")
            if not self.s.reserve(t.trade_id, RESIZE_CALLS):
                if t.notes[-1][1:2] != ["STOP_REPLACE_DEFERRED_BUDGET"]:
                    self.note(t, "STOP_REPLACE_DEFERRED_BUDGET")
                return
            if self._cancel_stop(t):
                t.stop_limit, t.stop_crossed_at = None, ""  # from now on a plain stop protects this trade
                self.save(t)
                self.protect(t, positions, open_orders)

    def _tpage(self, t: Trade, code: str) -> None:
        """A page about one trade: the code plus the trade's number that day, so one trade's page never silences
        another's under the pager's day key (E2). QP: the page does not wait for the disk: a new number is saved after
        it, and what called this goes on when that fails."""
        new = t.number(self.trades.values())
        self.page(f"{code}_T{t.page_no}")
        if new:
            with contextlib.suppress(Exception):  # the page goes out though its number could not be saved
                self.save(t)

    def note_once(self, t: Trade, code: str, *, note_every: bool = False) -> None:
        """Journal `code` on the trade and page it the first time only (a page a trade, not a poll). With
        `note_every` the note is written each time; otherwise only the first time too."""
        first = not any(n[1:2] == [code] for n in t.notes)
        if first or note_every:
            self.note(t, code)
        if first:
            self._tpage(t, code)

    def _protection_seen(self, t: Trade, cur: BrokerOrder) -> None:
        """H4: a stop rests for everything the trade holds. The first time is `protected`; the first time after a
        stop was found missing is `rerested`. Once each, remembered on the trade across restarts. Never raises: it
        runs before the stop-limit watch, which must run whatever happens to this evidence."""
        if t.protected_at and not t.rerest_due:
            return
        event = "rerested" if t.protected_at else "protected"
        self.s.ob.protection(event, t.trade_id, t.engine, order=cur)  # never raises
        # appended (or left in the journal's backlog on a journal failure) before the trade remembers it: a crash
        # between the two writes it again at the next poll, so the report takes a trade's first `protected`. Not
        # retried: an append that failed for any other reason, or a backlog a restart drops, loses the event, and the
        # report reads that trade's R1 as unknown, never as passed
        t.protected_at = t.protected_at or to_utc_iso(self.now())
        t.rerest_due = False
        with contextlib.suppress(Exception):  # the trade file is saved again by the protective steps that follow
            self.save(t)

    def past_deadline(self) -> bool:
        """The poll's lock budget (5 s) has run out: a loop stops and the next poll carries on (re-review B f)."""
        return self.deadline is not None and self.now() >= self.deadline

    def _rate_limited(self, cid: str) -> bool:
        """The last stop's send met a 429 and was never found: a rate limit, not a broker that keeps ending stops."""
        leg = self.s.ob.legs.get(cid) if cid else None
        return leg is not None and leg.state is S.ABSENT and leg.reason.startswith("HTTP 429")

    def _give_up(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """Protection cannot be rested: page and close (C2), and keep managing the trade until it is flat (#635)."""
        if t.trade_id in self._closing:
            self.unprotected(t)  # a flatten of it is under way: the latch all the same, before any entry
            return
        self._tpage(t, "PROTECT_FAILED_CLOSING")
        self.unprotected(t)
        last = dt.datetime.fromisoformat(t.give_up_at) if t.give_up_at else None
        if last is not None and self.now() - last < GIVE_UP_EVERY:
            return  # one collared close a minute, never a loop of sends (E10)
        t.give_up_at = to_utc_iso(self.now())
        self.save(t)
        self.flatten(t, "PROTECT_FAILED", positions, open_orders)

    def _closed(self, t: Trade, reason: str) -> None:
        self.s.release(t.trade_id)
        t.stop_deferred, t.stop_move_cancel = None, ""  # a closed trade has no stop to raise
        t.stop_move_tries, t.stop_move_retry_at = 0, ""
        self._resized(t)
        if t.state != "closed":
            t.state, t.exit_reason = "closed", t.exit_reason or reason
            self.note(t, "CLOSED", t.exit_reason)

    # ---- exits ---------------------------------------------------------------------------------------------------
    def _cancel_stop(self, t: Trade) -> bool:
        """Cancel every stop of the trade and confirm. True when none of them rests any more (`_end_stops`)."""
        for leg in self._stop_legs(t):
            if leg.unresolved and not leg.broker_id:  # it may rest: nobody knows its broker id, so nobody can cancel it
                self.s.resolver.resolve(leg)
                if leg.unresolved and not leg.broker_id and not self._lots_free(leg):
                    return False
        others = [x.broker_id for x in self._stop_legs(t) if x.broker_id and x.broker_id != t.stop_broker_id]
        ok = self._end_stops(t, [*others, *([t.stop_broker_id] if t.stop_broker_id else [])])
        if ok:
            t.stop_cid = ""
        self._book_told(t)  # a stop whose send had no answer may be found filled here
        return ok

    def exit(
        self,
        t: Trade,
        qty: int,
        limit: Decimal | None,
        reason: str,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
        *,
        kind: str = "exit",
        market: bool = False,
        requester: str | None = None,
        halt_unknown_ok: bool = False,
    ) -> bool:
        """`_exit`, with the trade's protective calls using the calls it holds (broker/budget.py). Held while the
        broker's order list has not been read since the start (`find_lost`)."""
        if self._list_unread(t):
            if not t.stop_broker_id:
                self.s.lease.assert_may_reduce()  # refused without the lease, as its send would be. With a stop that
                # rests nothing is said: the stop's cancel would be refused, and it rests on
            self.note(t, "EXIT_DEFERRED_ORDER_LIST_UNREAD")
            return False
        # not the calls of a second stop: they are for its read, its cancel and that one's confirmation, in this exit
        with self.s.spending(t.trade_id, self._calls_after(t) - self._second_held(t)):
            return self._exit(
                t,
                qty,
                limit,
                reason,
                positions,
                open_orders,
                kind=kind,
                market=market,
                requester=requester,
                halt_unknown_ok=halt_unknown_ok,
            )

    def _stop_going(self, t: Trade) -> bool:
        """DB-3: the lease store is lost, and the cancel of the trade's stop is out and not known to have landed: its
        exit spends nothing before that is known (`DatabaseLost._ask_stop` reads it, once a poll). A cancel that was
        lost, the stop reading as resting, is asked again with a call that nobody holds."""
        stop = t.stop_broker_id
        if not (self.s.outage.lost() and stop and self._cancel_asked(stop)):
            return False
        cur = self.s.known(stop)
        if cur is not None and statuses.is_terminal(cur.status):
            return False
        if cur is not None and statuses.is_resting_protection(cur):
            with self.s.spending("", 0):
                self.s.cancel(stop)
        return True

    def _calls_after(self, t: Trade, part: bool = False) -> int:
        """What a trade holds once its stop's cancel is asked: for a fresh position, the sell and the stop rested
        again, for a part's stop made whole, and with the lease store lost for taking the sell back (DB-3)."""
        lost = self.s.outage.way_back()
        if lost:
            lost += self.second_stop_calls(t) + self.s.outage.more_reads(t.trade_id)
        return TAIL_CALLS + (PARTIAL_CALLS if part else 0) + lost

    def second_stop_calls(self, t: Trade, but: str = "") -> int:
        """DB-3, the one place that counts them: the calls of every stop the trade has besides its own (or besides
        `but`), its end not known. A trade has one stop, unless the sell of a part was lost in a crash."""
        own = {but} if but else {t.stop_broker_id, t.stop_cid}
        others = [x for x in self._stop_legs(t) if x.broker_id and own.isdisjoint((x.broker_id, x.cid))]
        return SECOND_STOP_CALLS * len(others)

    def _second_held(self, t: Trade) -> int:
        """The part of `_calls_after` that is for a second stop: none while the lease renews."""
        return self.second_stop_calls(t) if self.s.outage.way_back() else 0

    def sell_calls(self, t: Trade) -> int:
        """DB-3: the calls from an exit's first check to its sell."""
        return (SELL_CALLS if t.stop_broker_id else 0) + self.second_stop_calls(t)

    def _view_too_old(self, t: Trade, limit_s: float) -> bool:
        """VA-1: whether the trade's close is held back for the age of the view it acts on, with its note. Not twice
        while the broker answers: once a newer view than the one it was held back on has come, it goes on at any age.
        Else a slow broker, or other trades that close first in every poll, would hold it back for good."""
        age, now, last = self.view_age()[0], self.now(), self._aged.get(t.trade_id)
        if age <= limit_s:
            return False
        if last is not None and last < now - dt.timedelta(seconds=age) and now - last < HELD_BACK_FOR:
            return False
        self._aged[t.trade_id] = now
        self.note(t, "EXIT_DEFERRED_VIEW_AGE")
        return True

    def _exit(
        self,
        t: Trade,
        qty: int,
        limit: Decimal | None,
        reason: str,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
        *,
        kind: str,
        market: bool,
        requester: str | None,
        halt_unknown_ok: bool,
    ) -> bool:
        """Sell up to `qty` of the trade's lots. True once the trade is flat.

        Order of work (review B): every check that could stop the sell runs BEFORE the stop is cancelled (halt state,
        a price, the send budget, the repeated-refusal block); then the stop is cancelled and confirmed; then ONE fresh
        positions read sizes the sell (never above the broker's `qty_available`, never on a stale view); then the
        sell. It waits for a fill only until the poll's deadline: a sell still working then is followed by the next
        polls, and its stop goes back only once it has ended."""
        if t.state not in ("open", "exiting"):
            return t.state == "closed"
        if self._working_sell(t) is not None:
            return self._resume_exit(t, positions, open_orders)
        self._judge_sells(t)
        if self.sold_out(t):
            return True
        if self.sell_waits(t, qty):
            self._note_late(t, requester)
            return False
        if self._stop_going(t):
            self.note(t, "EXIT_DEFERRED_STOP_UNCONFIRMED", t.stop_broker_id)
            return False
        if t.held <= 0:
            self._closed(t, "stop")
            return True
        rests = t.stop_broker_id and not self._cancel_asked(t.stop_broker_id)  # one asked away: see it end, put it back
        if rests and self._view_too_old(t, STOP_VIEW_S):  # VA-1: the sell could outlive the view
            return False
        if t.sell_blocked:
            at = t.blocked_try_at or t.exit_sent_at  # the last try, or the last refused sell before any
            last = dt.datetime.fromisoformat(at) if at else None
            if (
                kind != "flatten"
                or not self.in_session()
                or (last is not None and self.now() - last < BLOCKED_SELL_EVERY)
            ):
                self.note(t, "SELL_BLOCKED")
                return False
            t.blocked_try_at = to_utc_iso(self.now())  # every try counts, sent or stopped short of the send
            self.save(t)
        q = self._quote(t)
        if halt_unknown_ok and q is not None and q.halt_state == "unknown":
            # F1: a flatten whose 5-minute bound on an unknown halt state has run out may sell (a limit only: the
            # market check below still wants `trading`); a positive halt is never passed
            q = replace(q, halted=False)
        if q is not None and q.halted:
            self.note(t, "EXIT_DEFERRED_HALT")  # nothing exits into a halt or an unknown halt state (H6)
            return False
        if market and (q is None or q.halt_state != "trading" or self.opening_minute()):
            self.note(t, "MARKET_REFUSED")  # a market order only on a symbol positively trading (review B b)
            return False
        px = limit
        if px is None and not market:
            if q is None:
                self.note(t, "EXIT_NO_QUOTE")
                return False
            if not q.bid.is_finite() or q.bid <= 0:
                self.note_once(t, "EXIT_NO_BID", note_every=True)  # no bid: nothing to collar off, nothing is sent
                return False
            px = collared_sell_price(q, self._collar(t), t.asset_class)
        # An early, advisory check, so that nothing is read for an exit that plainly cannot go on: the two position
        # reads, the stop's read-back, its cancel and the confirmation, the sell and a stop rested again should fit
        # (EXIT_CALLS). It holds nothing and promises nothing: other traffic may take that room before the next line.
        # What guarantees the stop is the `reserve` before its cancel, below. A trade that already holds its calls
        # (its stop's cancel was asked in an earlier poll) goes on with those.
        landed = False
        if self.s.holding(t.trade_id):
            # with room: this poll's two reads before the tail, too. Without it, and with a stop that still rests
            # and was never asked to go (a partial's remainder after its sell was refused), what the trade holds is
            # for putting every lot back under one stop: this exit's reads never eat into it, and it waits.
            topped = self.s.reserve(t.trade_id, self._calls_after(t) + 2)
            if not topped and t.stop_broker_id and not self._cancel_asked(t.stop_broker_id):
                self.note(t, "EXIT_DEFERRED_BUDGET")
                return False
            if not topped and t.stop_broker_id and not self.s.budget_room(1):
                # its cancel is out and only the calls the trade holds are left: they are for the read that shows it
                # landed and for what follows, never for asking all over again at every post (LO-4)
                own = self.s.ob.legs.get(self.s.ob.by_broker_id.get(t.stop_broker_id, ""))
                landed = own is not None and own.terminal and self.s.holding(t.trade_id) >= TAIL_CALLS
                if not landed:
                    seen = positions.get(t.symbol)
                    if seen is not None and seen.qty >= t.held:  # else its lots, not the budget, would stop it
                        self._still_asks(t)
                    self.note(t, "EXIT_DEFERRED_BUDGET")
                    return False
        elif not self.s.budget_room(EXIT_CALLS + self.s.outage.way_back()):
            self.note(t, "EXIT_DEFERRED_BUDGET")
            return False
        # DB-3: no stop rests, so there is none to keep: the calls held are for the read that sizes the sell, below
        bare = not t.stop_broker_id and self.s.outage.way_back() > 0
        try:
            # review B d: the account still holds the lots before the stop goes. A cancel known to have landed is past
            # that, and may have no call for it: the fresh read below sizes the sell
            pre = None if bare else positions.get(t.symbol) if landed else self.s.b.position(t.symbol)
        except TransportError as e:
            if e.args[:1] == ("RATE_BUDGET",):
                self._still_asks(t)  # the budget's own refusal: the exit would have gone on to its stop's cancel
            self.note(t, "EXIT_DEFERRED_NO_FRESH_POSITION")
            return False
        if (pre is None or pre.qty < t.held) and t.stop_broker_id:
            # the stop may have filled since the last poll booked it: its fills first, then judge the shortfall
            try:
                cur = self.s.read_id(t.stop_broker_id, priority=True)
            except TransportError:
                cur = None
            if cur is not None:
                self._book_sell(t, cur)
                if statuses.is_terminal(cur.status):
                    t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False
                    self.save(t)
            if t.held <= 0:
                self._closed(t, "stop")
                return True
        if not bare and (pre is None or pre.qty < t.held):
            # less than the trade's own lots (taken by hand, or a fill the view has not shown yet): the stop stays,
            # nothing is sold, and the next poll looks again; no cancel and re-rest churn on every poll
            self._tpage(t, "EXIT_POSITION_SHORTFALL")
            self.note(t, "EXIT_POSITION_SHORTFALL")
            return False
        n = self.second_stop_calls(t) // SECOND_STOP_CALLS
        stop_id = t.stop_broker_id or next((x.cid for x in self._stop_legs(t)), "")
        # P-BUD: a stop is never cancelled unless the calls to sell or to rest it again are already held. They are
        # held here, before the cancel is asked, all or none and counted as made: for each stop its read, its cancel
        # and the read that shows it landed (LO-4), then the fresh position read, the sell, the stop rested again,
        # and a partial's three more. What is not used goes back.
        partial = qty < t.held
        # With the lease store lost what takes the sell back is held too (`_calls_after`, which counts the calls of a
        # second stop itself then, once).
        after = self._calls_after(t, partial)
        need = STOP_CALLS * (n + (1 if t.stop_broker_id else 0)) + after - self._second_held(t)
        asked_before, had = bool(stop_id) and t.exit_hold_stop == stop_id, t.stop_broker_id
        if not self.s.reserve(t.trade_id, need) and not (asked_before and self.s.holding(t.trade_id) >= 2):
            self.note(t, "EXIT_DEFERRED_BUDGET")
            return False
        gone = self._cancel_stop(t)
        # what follows stays held, with one more read for a cancel that has not landed yet. The rest is free again,
        # but with the lease store lost: the way back may need every read, for a sell's cancel that lands late (DB-3)
        if not self.s.outage.way_back():
            self.s.release(t.trade_id, keep=after + (0 if gone else 1))
        if not gone:
            if t.exit_hold_stop != stop_id:  # the hold starts once per stop and is never extended (DEC-0071)
                t.exit_hold_stop = stop_id
                t.exit_hold_until = to_utc_iso(self.now() + dt.timedelta(seconds=self.cfg.exit_hold_s))
            elif not t.exit_wait_paged and self.now() >= dt.datetime.fromisoformat(t.exit_hold_until):
                t.exit_wait_paged = True  # the exit waits, and says so once a trade (LO-1)
                self._tpage(t, "EXIT_STOP_UNCONFIRMED")
            self.note(t, "EXIT_DEFERRED_STOP_UNCONFIRMED", stop_id)
            return False
        t.exit_hold_until, t.exit_hold_stop = "", ""
        if t.held <= 0:
            self._closed(t, "stop")
            return True
        start = self.now()
        fresh = self._fresh_lots(t, positions, open_orders)  # review B d: a fresh read before any sell
        if fresh is not None:
            fresh = self._lots_waited_for(t, fresh, start, had, positions, open_orders)
        if fresh is None:
            return False
        # VA-1: the cancel and the looks took their time, too
        if had and self._view_too_old(t, SELL_VIEW_S + SELL_VIEW_READS * self.view_age()[1]):
            self.protect(t, positions, open_orders)
            return False
        self._aged.pop(t.trade_id, None)
        free = fresh.qty_available
        qty = min(qty, t.held, free)
        if qty <= 0:
            self.note(t, "EXIT_NOTHING_AVAILABLE")
            if t.lot_tries >= 2:
                self.note_once(t, LOTS_NOT_FREE)
            self.protect(t, positions, open_orders)
            return False
        if self.s.outage.late() or (qty < t.held and (self.s.outage.closing() or self.s.outage.late(*PART_BACK))):
            self._note_late(t, requester)  # DB-3: the stop's cancel took too long: no sell, the stop goes back
            self.protect(t, positions, open_orders)
            return False
        partial = qty < t.held
        if (partial or self.s.outage.way_back()) and not self.s.reserve(t.trade_id, self._calls_after(t, partial) - 1):
            # a partial goes on only while the trade holds all that follows: the remainder's stop, the sell, and the
            # three calls that put every lot back under one stop when the sell is refused. Earlier polls' reads may
            # have used some of what it held, or the broker makes it a partial only now (fewer lots available than
            # held): without them the whole stop goes back and the sell waits. With the lease store lost the same for a
            # whole close: no sell without the calls that take it back.
            self.note(t, "EXIT_DEFERRED_BUDGET")
            self.protect(t, positions, open_orders)
            return False
        t.state, t.exit_reason = "exiting", reason
        self.save(t)
        # a partial: the remainder's stop rests before the sell goes out (multi.partial_exit); never for more than the
        # broker counts as free beside the sell: what else is held, some order holds (LO-1)
        rem = min(t.held, free) - qty
        if rem > 0:
            req = stop_request(self._cid(t, "protect"), t.symbol, rem, t.asset_class, t.stop_price, t.stop_limit)
            sleg = self.s.send("protect", t.trade_id, t.engine, req, entry=False, requested_by=requester)
            t.protect_cids.append(sleg.cid)
            if sleg.state is S.REFUSED:
                t.state = "open"
                self.note(t, "PARTIAL_REMAINDER_STOP_REFUSED")
                self.protect(t, positions, open_orders)
                return False
            t.stop_cid, t.stop_broker_id = sleg.cid, sleg.broker_id or ""
        if market:
            req = sell_request(self._cid(t, kind), t.symbol, qty, t.asset_class, None, "market")
        else:
            assert px is not None
            req = sell_request(self._cid(t, kind), t.symbol, qty, t.asset_class, px)
        leg = self.s.send(kind, t.trade_id, t.engine, req, entry=False, requested_by=requester)
        t.exit_cids.append(leg.cid)
        if leg.broker_id:
            t.lot_tries = 0  # LF-1: the broker took a sell
        t.exit_sent_at = to_utc_iso(self.now())
        self.save(t)
        # not for a part of the trade: the stop that rests for the remainder holds the other lots, not these
        if leg.state is S.REFUSED and rem <= 0 and self._held_by_a_stop(t, leg):
            t.state = "open"  # the exit is asked again; until then the lots are under the stop that holds them
            self.save(t)
            return False
        if leg.state is S.REFUSED:
            t.sell_refusals += 1
            if leg.reason != "BROKER_RATE_LIMITED":  # the local budget's: the broker was never asked
                t.broker_sell_refusals += 1
                self._sell_refused(t)
            self.note(t, "EXIT_REFUSED_BY_BROKER", leg.reason)
            if t.sell_refusals >= MAX_SELL_REFUSALS and not t.sell_blocked:
                t.sell_blocked = True  # page once and stop looping: the owner decides (review B b)
                self._tpage(t, "SELL_REFUSED_REPEATEDLY")
            t.state = "open"
            self.protect(t, positions, open_orders)
            return False
        if leg.broker_id and (t.sell_refusals or t.sell_blocked):
            # the broker took a sell: its refusals so far are no longer "repeated", and the block ends with them
            if t.sell_blocked:
                self.note(t, "SELL_UNBLOCKED")
            t.sell_refusals, t.sell_blocked, t.blocked_try_at = 0, False, ""
            self.save(t)
        self._judge_sells(t)
        return self._resume_exit(t, positions, open_orders)

    def _fresh_lots(
        self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder], *, again: bool = False
    ) -> Position | None:
        """The position as the broker has it now, to size a sell. None: it could not be read, or it has fewer lots than
        the trade holds: paged, nothing is sold, and the stop goes back. Read `again` it takes none of the calls that
        the trade holds for its sell and its stop."""
        try:
            with self.s.spending("", 0) if again else contextlib.nullcontext():
                fresh = self.s.b.position(t.symbol)
        except TransportError:
            self._tpage(t, "SELL_NO_FRESH_POSITION")
            self.protect(t, positions, open_orders)
            return None
        if fresh is None or fresh.qty < t.held:
            # the account holds less than the trade's own lots: never sell what is not ours (lot taken by hand)
            self._tpage(t, "EXIT_POSITION_SHORTFALL")
            self.note(t, "EXIT_POSITION_SHORTFALL")
            self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)
            return None
        return fresh

    def _lots_waited_for(
        self,
        t: Trade,
        fresh: Position,
        start: dt.datetime,
        stop: str,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
    ) -> Position | None:
        """LF-1: the stop of the trade is gone and the broker calls none of its lots free (`fresh`, asked for at
        `start`). While nothing we know of holds them the position is read again, until a lot is free or the time for it
        is up (LOOKS). The sell still waits for the broker to call it free. Each look passes the checks of the first
        read, and takes a call that nobody holds and that leaves the last ones for a sell and a stop (SEND_RESERVE).
        None: a look failed those checks. What it took is kept on the trade (`lot_waits`) with the save that follows."""

        def since() -> float:
            return (self.now() - start).total_seconds()

        looks, slowest, missed = 0, since(), False
        if fresh.qty_available <= 0 and self._nothing_holds(t, stop, open_orders):
            due = 0 < t.lot_tries <= LONG_TRIES
            again = due and self._looks_past_the_poll(t)
            missed = due and not again
            most = LOOKS_LONG if again else LOOKS
            while (
                fresh.qty_available <= 0
                and looks < most
                and since() + LOOK_EVERY_S + slowest <= most * LOOK_EVERY_S
                and (again or not self.past_deadline())
                and self.s.budget_room(1 + SEND_RESERVE)
                and not self.s.outage.late(1, LOOK_EVERY_S)  # DB-3: the sell would be too late after this look
            ):
                self.sleep(LOOK_EVERY_S)
                at = since()
                seen = self._fresh_lots(t, positions, open_orders, again=True)
                if seen is None:
                    return None
                fresh, looks, slowest = seen, looks + 1, max(slowest, since() - at)
        free = fresh.qty_available > 0
        if not free:  # the count ends with a sell that the broker took (`_exit`), not with the stop that goes back
            # one that only waited for its turn does not use up the last long try
            t.lot_tries = min(t.lot_tries + 1, LONG_TRIES) if missed else t.lot_tries + 1
        took: float | str = round(since(), 2) if free else "not free"
        t.lot_waits = [*t.lot_waits, [to_utc_iso(self.now()), took, looks]][-LOT_WAITS_KEPT:]
        with contextlib.suppress(Exception):  # evidence only: the sell goes on
            self.log("exit_lots_free", trade_id=t.trade_id, seconds=took, looks=looks)
        return fresh

    def _nothing_holds(self, t: Trade, stop: str, open_orders: list[BrokerOrder]) -> bool:
        """This try took the trade's `stop` away, every stop of the trade has ended by its own order's answer, not by the
        views (`_lots_free`), and no other order that we know of works on its symbol: its lots will be called free. With
        no stop taken away nothing is waited for: the next poll reads the position anyway, and no stop took them again."""
        leg = self.s.ob.legs.get(self.s.ob.by_broker_id.get(stop, ""))
        ended = stop in self.s.gone or (leg is not None and leg.terminal)
        if not stop or not ended or self._open_end(t) is not None:
            return False
        ours = (x for x in self.s.ob.legs.values() if x.request.symbol == t.symbol)
        return not any(x.live or x.unresolved for x in ours) and not any(
            o.symbol == t.symbol and statuses.can_fill(o.status) and o.id not in self.s.gone for o in open_orders
        )

    def _looks_past_the_poll(self, t: Trade) -> bool:
        """One trade a poll may look for longer than the poll's own 5 s, or four of them would hold it up for half a
        minute. The others look within it, and have their turn at the next polls, first come first."""
        now, turns = self.now(), self._look_turns
        for i in [i for i, at in turns.items() if now - at > LOOK_TURN]:
            del turns[i]  # it did not ask again
        taken = self.deadline is not None and self._long_look == self.deadline
        if taken or next(iter(turns), t.trade_id) != t.trade_id:
            turns[t.trade_id] = now  # one that waits already keeps its place
            return False
        turns.pop(t.trade_id, None)
        self._long_look = self.deadline
        return True

    def _sell_refused(self, t: Trade) -> None:
        """The third refusal in a row is a fault of the trade from here on (risk/standing.py), however the trade ends
        before the next poll: no entry is taken until that poll has tripped the latch. Saved with the note."""
        if t.broker_sell_refusals == MAX_SELL_REFUSALS:
            t.latched["sell_refused"] = False

    def _judge_sells(self, t: Trade) -> None:
        """Count how each sell of the trade the broker took has ended, once each, for the sell_refused stop: one it
        then ended as `rejected`, nothing sold, is a refusal like any other; any other end is a sell that was taken,
        and ends the count. The block after repeated refusals (`sell_refusals`) knows nothing of this."""
        new = t.exit_cids[t.exit_cids.index(t.sell_judged) + 1 :] if t.sell_judged in t.exit_cids else t.exit_cids
        for cid in list(new):
            leg = self.s.ob.legs.get(cid)
            if leg is None or leg.state is S.ABSENT or leg.state is S.REFUSED:
                continue  # refused at the send: counted there
            if not leg.terminal:
                return
            t.sell_judged = cid
            if leg.state is S.REJECTED and not leg.filled_qty:
                t.broker_sell_refusals += 1
                self._sell_refused(t)
                self.note(t, "SELL_REJECTED_BY_BROKER")
                continue
            t.broker_sell_refusals = 0
            self.save(t)

    def sell_waits(self, t: Trade, qty: int) -> bool:
        """DB-3: the lease store is lost, and no sell of `qty` lots may begin now."""
        part = qty < t.held
        return self._too_late(t, part) or (part and self.s.outage.closing())

    def _too_late(self, t: Trade, part: bool = False) -> bool:
        """DB-3: the lease store is lost and an exit begun now could not be undone in time. A part's way back is
        longer: its stop is for the rest only, and is made whole by one more cancel and one more stop."""
        calls, wait_s, at_once = PART_BACK if part else (0, 0.0, False)
        return self.s.outage.late(calls + self.sell_calls(t), wait_s, at_once)

    def _note_late(self, t: Trade, requester: str | None) -> None:
        """Every time for an engine's exit (it is why that one is held, `Gateway._hold`), else once in a row."""
        if requester is not None or t.notes[-1][1:2] != [HELD_DATABASE_LOST]:
            self.note(t, HELD_DATABASE_LOST)

    def _working_sell(self, t: Trade) -> Any:
        for cid in reversed(t.exit_cids):
            leg = self.s.ob.legs.get(cid)
            if leg is not None and not leg.terminal and leg.state is not S.ABSENT:
                return leg
        return None

    def _resume_exit(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> bool:
        """Follow the working sell until it fills, its time runs out (then cancel, confirm, re-protect), or the
        poll's deadline comes (then the next poll goes on). The stop is never put back under a working sell. DB-3: with
        the lease store lost and the cut-off come, its time has run out at once."""
        leg = self._working_sell(t)
        if leg is None:
            if t.exit_cids:  # DB-7: a sell's own answer may say what it filled, and a second closer come in this poll
                self._book_known(t)
            return t.held <= 0
        sent = dt.datetime.fromisoformat(t.exit_sent_at) if t.exit_sent_at else self.now()
        while True:
            late = self.s.outage.late()
            if late:
                sent = dt.datetime.fromtimestamp(0, dt.UTC)
            if leg.unresolved:
                self.s.resolver.resolve(leg)
            elif leg.broker_id and not late:
                lost = self.s.outage.way_back() > 0  # maybe since this exit began: no read takes a call held for it
                try:
                    with self.s.spending(t.trade_id, self._calls_after(t)) if lost else contextlib.nullcontext():
                        self.s.read_id(leg.broker_id, priority=True)
                except TransportError:
                    pass
            if leg.terminal or leg.state is S.ABSENT:
                break
            if self.now() - sent >= dt.timedelta(seconds=self.cfg.sell_timeout_s):
                if leg.broker_id and not self._take_back(t, leg.broker_id):
                    self.note(t, "EXIT_CANCEL_UNCONFIRMED")
                    self._book_leg(t, leg.broker_id)
                    return False  # the next poll follows it again
                break
            if self.past_deadline():
                self.note(t, "EXIT_WORKING")
                return False
            self.sleep(self.cfg.poll_s)
        if leg.broker_id:
            self._book_leg(t, leg.broker_id)
        self._judge_sells(t)
        if t.held <= 0:
            self._closed(t, t.exit_reason or "exit")
            return True
        t.state = "open"
        if t.exit_reason == DATABASE_LOST:
            t.exit_reason = ""  # DB-6: this close did not happen; what closes the trade later gives its own reason
        self.save(t)
        self.protect(t, positions, open_orders)
        return False

    def _take_back(self, t: Trade, sell_id: str) -> bool:
        """Cancel the working sell and confirm. With the lease store lost the calls held for this are used: the first
        cancel, and one read that leaves what the stop needs; asked again, the cancel uses a free call only and a read
        may take the one that would show the new stop resting: the stop goes before its proof (`asking`). A first
        cancel that our own budget refused is then not on its way: one read (it may have filled), and on."""
        asked, lost = self._cancel_asked(sell_id), self.s.outage.way_back() > 0
        after = self.s.outage.stop_calls() + (2 if t.stop_broker_id else 0)  # a part's stop goes first: two more
        with self.s.outage.asking(t.trade_id, sell_id, after - asked) if lost else contextlib.nullcontext():
            with self.s.spending("", 0) if lost and asked else contextlib.nullcontext():
                self.s.cancel(sell_id)
            once = self.s.no_call and lost and not asked
            return self.s.confirm_terminal(sell_id, priority=True, looks=1 if once else None)[0]

    def _book_leg(self, t: Trade, broker_id: str) -> None:
        cid = self.s.ob.by_broker_id.get(broker_id)
        leg = self.s.ob.legs.get(cid) if cid else None
        if leg is not None and leg.filled_qty:
            t.book_sell(broker_id, leg.filled_qty, leg.avg_price)
            self.save(t)

    def flatten(
        self,
        t: Trade,
        reason: str,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
        requester: str | None = None,
    ) -> bool:
        """Close everything the trade holds, ONE collared sell per poll (review B f): the collar widens poll by poll;
        a market order only after every collar, only on a stock, and only while the symbol is positively trading. A
        flatten an engine asked for (`requester`) is posted again by it while held: its collar widens sell by sell."""
        asked_at, sent = self._flatten_at, len(t.exit_cids)
        self._flatten_at = self.now()
        if t.trade_id in self._closing:
            return False
        self._closing.add(t.trade_id)
        try:
            return self._flatten(t, reason, positions, open_orders, requester)
        finally:
            self._closing.discard(t.trade_id)
            if requester is not None:
                again = requester in self._flatten_asked or requester in t.held_exits  # also before a restart
                if again and len(t.exit_cids) == sent:
                    # posted again while held, and nothing sent: other trades' stop moves wait on its first ask only
                    self._flatten_at = asked_at
                self._flatten_asked.add(requester)

    def flatten_isolated(
        self, t: Trade, reason: str, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> bool:
        """`flatten` for the gateway's loops over many trades (kill 3, session end, expiry, F2): a failure in one
        trade is journalled on it and paged (a fixed code, no detail), and the loop goes on to the next trade, so the
        poll still reconciles, checks latches and writes its health."""
        try:
            return self.flatten(t, reason, positions, open_orders)
        except Exception as e:  # noqa: BLE001 — isolation per trade; the trade is tried again on the next poll
            c = getattr(e, "code", None)
            code = c if isinstance(c, str) and c else "FLATTEN_FAILED"  # the cause (LEASE_NOT_HELD, ...) when known
            with contextlib.suppress(Exception):  # an unwritable note must not stop the page or the loop
                self.note(t, "FLATTEN_FAILED", code)
            try:
                self._tpage(t, code)
            except Exception:  # noqa: BLE001 — the trade's page number could not be saved: the bare code pages
                self.page(code)
            return False

    def _flatten(
        self,
        t: Trade,
        reason: str,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
        requester: str | None,
    ) -> bool:
        if t.state in ("entering", "absent"):
            leg = self.s.ob.legs.get(t.entry_cid)
            if leg is not None and leg.broker_id and not leg.terminal:
                self.s.cancel(leg.broker_id)
                self.s.confirm_terminal(leg.broker_id, priority=True)
            self._sync_entry(t)
            if t.state == "entering" and t.filled_qty > 0:
                self._partial(t, leg.broker_id if leg is not None and leg.broker_id else "")
            if t.state != "open":
                return t.state in ("aborted", "closed")
        if self._list_unread(t) and (self._may_send() or self._working_sell(t) is not None):
            self.note(t, "FLATTEN_DEFERRED", "ORDER_LIST_UNREAD")  # `find_lost`; no try of the collars is used up
            return False
        # Unread for want of the lease: the ladder goes on, as in any restart. Nothing is sent: `exit` holds the trade
        if self._working_sell(t) is not None:
            return self._resume_exit(t, positions, open_orders)
        if self._too_late(t):
            self._note_late(t, requester)
            return False
        q = self._quote(t)
        if reason == DATABASE_LOST and not self.s.outage.fresh(q, t.option):
            # DB-4: no price for the sell in hand: the stop is left alone, and the next poll asks again
            if t.notes[-1][1:2] != ["EXIT_NO_QUOTE"]:
                self.note(t, "EXIT_NO_QUOTE")
            return False
        if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 0):
            # F2 (review 2026-12-06): no bid is no quote. Nothing is sold off it; journalled and paged once a trade.
            # A confirmed halt (often shown with a zero bid) stays a halt: it never counts toward the unknown bound
            self.note_once(t, "FLATTEN_NO_BID")
            q = None
        unknown = q is None or q.halt_state == "unknown"
        if not unknown and t.halt_unknown_since:
            t.halt_unknown_since = ""  # a confirmed halt or a `trading` reading ends the unknown episode (F1)
            self.save(t)
        elif unknown and not t.halt_unknown_since:
            t.halt_unknown_since = to_utc_iso(self.now())
            self.save(t)
        halt_unknown_ok = False
        if q is None or q.halted:
            # E6: page at once and wait while the halt state is not `trading`. A positive halt waits for the
            # resumption. Only unknown (no quote, no bid, or a quote whose halt state is `unknown`, F1) is bounded,
            # from the start of the unknown episode: after 5 minutes, or at the close - 5, collared limits (no quote:
            # on the broker's mark), never a market order
            first = not t.flatten_deferred_since
            if first:
                t.flatten_deferred_since = to_utc_iso(self.now())
                self.save(t)
            if first or requester is None:  # an engine posts its held flatten again at every poll: paged once a trade
                self._tpage(t, "FLATTEN_DEFERRED")
            close = self.session_close()
            since = dt.datetime.fromisoformat(t.halt_unknown_since) if unknown else None
            late = since is not None and (
                self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)
            )
            if not late:
                self.note(
                    t, "FLATTEN_DEFERRED", ("HALT_UNKNOWN" if unknown else "HALT") if q is not None else "NO_QUOTE"
                )
                return False
            if q is not None:
                self.note(t, "FLATTEN_HALT_UNKNOWN_EXPIRED")  # F1: the bound ran out; the ladder below, off the bid
                halt_unknown_ok = True
        if q is None:
            try:
                fresh = self.s.b.position(t.symbol)
            except TransportError:
                fresh = None
            mark = fresh.current_price if fresh is not None else None
            if mark is None or mark <= 0:
                self.note(t, "FLATTEN_NO_PRICE")
                return False
            self.note(t, "FLATTEN_ON_BROKER_MARK")
            px = collared_sell_price(
                Quote(t.symbol, mark, mark, self.now(), "broker"), self.cfg.flatten_collars_pct[-1], t.asset_class
            )
            # only an unknown episode reaches here (a confirmed halt waits above): exit()'s own re-read may show the
            # same unknown state with no bid, which the bound has already allowed (F1); a positive halt still stops it
            return self.exit(
                t,
                t.held,
                px,
                reason,
                positions,
                open_orders,
                kind="flatten",
                requester=requester,
                halt_unknown_ok=True,
            )
        collars = self.cfg.flatten_collars_pct
        n = t.flatten_attempts
        sent = len(t.exit_cids)
        if requester is None:
            t.flatten_attempts += 1
            self.save(t)
        if n >= len(collars) and halt_unknown_ok and not t.option:
            # F1: past the collars while the halt state is still unknown: no market order (that needs `trading`);
            # the widest collar again, re-priced off this poll's bid, and one page a trade
            self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=True)
        # a trade whose sells are blocked stays on the collars: never a market order after repeated refusals
        if n < len(collars) or t.option or halt_unknown_ok or t.sell_blocked:
            px = collared_sell_price(q, collars[min(n, len(collars) - 1)], t.asset_class)
            done = self.exit(
                t,
                t.held,
                px,
                reason,
                positions,
                open_orders,
                kind="flatten",
                requester=requester,
                halt_unknown_ok=halt_unknown_ok,
            )
        else:
            done = self.exit(
                t, t.held, None, reason, positions, open_orders, kind="flatten", market=True, requester=requester
            )
        if requester is not None and len(t.exit_cids) > sent:  # T1: an engine's held flatten uses up no collar
            t.flatten_attempts += 1
            self.save(t)
        return done

    def move_stop(
        self,
        t: Trade,
        new_stop: Decimal,
        positions: Mapping[str, Position],
        open_orders: list[BrokerOrder],
        requester: str | None = None,
        *,
        again: bool = False,
    ) -> str:
        """Raise the trade's stop. Never lowers it. Returns a reason code ("" when the new stop rests).

        `STOP_MOVE_DEFERRED` is a promise: the level is remembered (the highest asked), and a later poll makes the
        move (`_move_remembered`, `again`) or rests the stop at it once the old one's cancel has landed."""
        if t.state != "open":
            return "NOT_OPEN"
        if new_stop <= t.stop_price:
            return "STOP_NOT_RAISED"
        if self._list_unread(t):
            self.s.lease.assert_may_reduce()
            self._waits(t, requester)  # remembered, as for a move the budget holds back: made once the list is read
            self._wait_starts(t)
            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))
            self.note(t, "STOP_MOVE_DEFERRED", "ORDER_LIST_UNREAD")
            return "STOP_MOVE_DEFERRED"
        # P-BUD: the stop is cancelled only with its cancel, the read that learns it landed and the new stop held
        # (as a resize does). Without them it is not touched: it rests on at its old price, and the engine asks again.
        stop_id, had = t.stop_broker_id, self.s.holding(t.trade_id)
        # The whole move should fit first, as for an exit (EXIT_CALLS): the read before the cancel and the reads
        # that confirm it too, so that the lots are not left without a stop from one poll to the next.
        fresh = bool(stop_id) and not self._cancel_asked(stop_id)
        # A poll's own try of a remembered move yields to every flatten: it goes only when, after it, the budget
        # still has room to close each active trade.
        room = EXIT_CALLS * (1 + len(self.active())) if again else EXIT_CALLS
        if fresh and not (self.s.budget_room(room) and self.s.reserve(t.trade_id, RESIZE_CALLS)):
            self._waits(t, requester)
            if not again:
                self._wait_starts(t)
                t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))
                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)
            elif self._noted_ago(t, "STOP_MOVE_DEFERRED_BUDGET") >= MOVE_NOTE_EVERY_S:
                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", t.stop_deferred)  # it still waits: said again
            return "STOP_MOVE_DEFERRED"
        with self.s.spending(t.trade_id, RESIZE_CALLS):  # the read before the cancel never uses those three
            cancelled = self._cancel_stop(t)
        if self.sold_out(t):
            return "NOT_OPEN"  # the stop had filled: there is nothing left to raise one for
        if not cancelled and not had and not self._cancel_asked(stop_id):
            self.s.release(t.trade_id)  # no cancel went out: the stop rests on, and what was held goes back
        if not cancelled:
            self._wait_starts(t)
            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))
            if self._cancel_asked(stop_id):
                t.stop_move_cancel = stop_id  # kept with the trade: the ask itself is forgotten after 180 s
            else:  # the cancel was not taken: the next try waits, longer each time
                t.stop_move_tries += 1
                wait = min(MOVE_BACKOFF_S * 2 ** (t.stop_move_tries - 1), MOVE_BACKOFF_MAX_S)
                t.stop_move_retry_at = to_utc_iso(self.now() + dt.timedelta(seconds=wait))
            self._waits(t, requester)
            self.save(t)
            if not again:
                self.note(t, "STOP_MOVE_DEFERRED", new_stop)
            return "STOP_MOVE_DEFERRED"
        old = t.stop_price
        t.stop_price, t.stop_deferred = new_stop, None
        self.save(t)
        self.protect(t, positions, open_orders)
        first = self._open_end(t)
        if (not t.stop_broker_id and not t.stop_cid) or (first is not None and self._just_refused(first)):
            t.stop_price = old
            self._moves_ended(t, "STOP_MOVE_REFUSED")
            self.note(t, "STOP_MOVE_REFUSED", new_stop)
            self.protect(t, positions, open_orders)
            return "STOP_MOVE_REFUSED"
        self._moves_ended(t, "MOVED")
        self.save(t)
        return ""

    def _waits(self, t: Trade, requester: str | None) -> None:
        """The protect intent `requester` was answered STOP_MOVE_DEFERRED: its end is kept with the trade."""
        if requester:
            t.stop_moves.setdefault(requester, "")
