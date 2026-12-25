# Ported from trading-lab-research@96b66c09 src/wt/oms/manager.py (+ multi.py, options.py); changes: one manager for stocks and options driven by intents, OTO entries, H1, option stop re-rest, never adopts, late fills reopen.
"""The order manager: one trade per entry intent, kept protected at the broker until it is flat.

Rules kept from production, whatever is asked:
  * The trade file is saved before an order is sent and after every change; every send has its own client id.
  * One resting protective sell per trade, two only after a lost sell of a part. Every exit runs: cancel each stop -> CONFIRM the cancel (an error
    or a 404 is not a confirmation) -> sell only the trade's own lots -> if the sell does not fill in time, cancel,
    confirm, and re-protect. An exit whose stop cancel cannot be confirmed holds the stop back for `exit_hold_s`
    (DEC-0071) so the next ask sells instead of cancelling a fresh stop.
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
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Protocol

from quantdesk_core.clock import to_utc_iso
from quantdesk_core.ids import CLIENT_ORDER_ID_RE, client_order_id

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import (
    EXIT_CALLS,
    NO_HELD_READS,
    PARTIAL_CALLS,
    RESIZE_CALLS,
    STOP_CALLS,
    TAIL_CALLS,
)
from quantdesk_execution.oms.sender import NOT_SENT, Sender
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import PROTECT_WINDOW
from quantdesk_execution.outbox.store import Leg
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
FOLLOW_AFTER_S = 2.0  # a cancel not seen landed at once is read back with a held call this long after it was asked
# A remembered stop move whose cancel was not taken (refused, a 429, the read before it failing) waits before the
# next try: 5 s, doubled each time, 60 s at most. It is upkeep; it never crowds a flatten out of the budget.
MOVE_BACKOFF_S = 5.0
MOVE_BACKOFF_MAX_S = 60.0
FLATTEN_QUIET_S = 60.0  # no remembered stop move is tried for this long after any flatten was asked
MOVE_NOTE_EVERY_S = 300.0  # a remembered move that waits for the budget is noted again this often
MOVE_PAGE_AFTER_S = 600.0  # and paged once (a warning) when it has waited longer than this, the trade open
# after an order-list read for entries, the next one not before (the last repeats)
ENTRY_LIST_S = (5.0, 10.0, 20.0, 30.0)
ENTRY_LIST_FRESH_S = 60.0  # and from the start again when none was read for this long
READ_AGAIN = dt.timedelta(seconds=30)  # a sell whose end only the order list told is asked for by its id this often
# an order a closed trade left at the broker is cancelled and looked at again after these (the last repeats)
LEFT_S = (4.0, 4.0, 10.0, 15.0)
GONE_VIEWS_S = 30.0  # a stop the broker took is gone by the views alone: longer than any view is used for
PART_STOPS_TRY_S = 10.0  # a second stop of a trade (a lost sell of a part) is tried this often
RESIZE_SHORT_MAX_S = 15.0  # a stop for fewer lots than held is resized again within this, whatever the tries


class QuoteSource(Protocol):
    def quote(self, symbol: str, option: bool) -> Quote | None: ...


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
        self._fresh = False  # this poll read the account, the open orders and the positions whole
        # trade -> polls in a row its entry could not be looked up; our order id -> the same for a sell
        self._unanswered: dict[str, tuple[int, int]] = {}
        self._list: tuple[int, list[BrokerOrder] | None] = (-1, None)  # the round of the last order-list read, its rows
        self._list_tries, self._list_unread = 0, 0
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
        self._said_gone: set[str] = set()  # stops whose own lookup answered 404: an answer, if not one that decides
        self._part_tried: dict[str, dt.datetime] = {}  # trade -> the last try of `_part_stops`
        sender.past_deadline = self.past_deadline
        sender.answered = lambda cid: self._heard(cid, True)
        sender.stop_owner = self.stop_owner
        sender.ob.on_replayed = self._relink

    def _relink(self) -> None:
        """T2: a sell or a stop is in the outbox before it is sent, and in its trade's file only after the answer. A
        process that died in between left an order no trade names: give it back to its trade. Memory only: nothing is
        written, sent or looked up here (a job builds this too), and a later start finds the same legs again."""
        for t in self.active():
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
                    if not leg.terminal and leg.state is not S.ABSENT:
                        # the old stop had ended before this one was sent: this is the trade's stop now
                        t.stop_cid, t.stop_broker_id, t.stop_is_leg = leg.cid, leg.broker_id or "", False
                elif leg.kind in ("exit", "flatten"):
                    t.exit_cids.append(leg.cid)
                    t.exit_sent_at = to_utc_iso(leg.sent_at)

    def settle_lost(
        self, t: Trade, fresh: bool, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> None:
        """An order a crash left untied, or a sell whose send timed out, keeps every other stop and sell of its trade back while
        its outcome is unknown, and the position has no stop. When its lookups get no answer the wait is bounded all the same: once its own
        window has passed since the send, two fresh views in a row that show every lot still held and free, and no sell
        working on it, settle it as never arrived (after a look in the order history) and the stop rests again. One that
        shows up later is reopened and booked, as any other. With no such view nothing is sent, and the owner is paged
        once a trade. Called every poll, after the lookups and before the trades are worked."""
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
        if not legs or t.held <= 0:
            self._views_agree.pop(t.trade_id, None)
            return
        p = positions.get(t.symbol) if fresh else None
        if fresh and (p is None or p.qty <= 0):
            self._views_agree.pop(t.trade_id, None)
            return  # nothing is held at the broker: the order may have sold, and there is nothing to protect
        lots = sum(x.held for x in self.active() if x.symbol == t.symbol)
        stops = {o.id for x in self.active() for o in self.stops_resting(x, open_orders)}
        own = sum(o.remaining for o in self.stops_resting(t, open_orders))  # the rest's stop, of a lost partial
        if (
            p is None
            or p.qty < lots
            or p.qty_available < t.held - own  # a sell the open-orders list does not show would hold them
            or self._resting_sells(t.symbol, [o for o in open_orders if o.id not in stops])
        ):
            self._views_agree.pop(t.trade_id, None)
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
                self.s.release(t.trade_id)  # as for one stop: what the trade still holds goes back
            self._protection_seen(t, cur)
            self._stop_limit_watch(t, cur, positions, open_orders)
            return True
        if covered > target:  # lots were sold beside them (the lost sell showed up and filled): the second one goes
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
    def save(self, t: Trade) -> None:
        self.store.save(t)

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
        """Save the trade with its entry id, then send the entry (already checked by the guard)."""
        self.trades[t.trade_id] = t
        self.save(t)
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
            for step in (self._late_entry_fills, self._book_sell_legs):
                try:
                    step(t)
                except Exception as e:  # noqa: BLE001 — raised below, once the trade has its stop (LO-2)
                    failed = failed or e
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
        except TransportError:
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
                    t.stop_broker_id, t.stop_is_leg, t.group_id = sl.id, True, sl.group_id or ""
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
        if self._list_unread >= 2 and ((t.held > 0 and not t.stop_broker_id) or (p is not None and p.qty > lots)):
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
            (rows is not None and not shown) or self._list_unread >= 2 or self._no_end.get(leg.cid, 0) >= 2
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
            self._list_unread, sent = 0, True
        except Exception as e:  # noqa: BLE001 — a list not read, never a poll that ends here (LO-2)
            self._list_unread, sent = self._list_unread + 1, e.args[:1] not in NOT_SENT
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
                    answered = self.s.view(leg.broker_id, priority=True) is not None
                    self._heard(cid, answered)
                except TransportError:
                    answered = False
                if answered:
                    self._unanswered.pop(cid, None)
                elif not self._sell_from_list(t, leg):  # a 404 for an order the broker took is no answer either
                    continue
            elif cid in self._read_again:
                self._read_once_more(leg)
            if (
                leg.filled_qty
                and leg.avg_price is not None
                and t.book_sell(leg.broker_id, leg.filled_qty, leg.avg_price)
            ):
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
        GONE_VIEWS_S: by the order's id, and when that got no answer twice in the order list. A sale without a price is not booked, and a trade without its
        entry's counts nothing in the loss limits; so the trades of the day that closed are asked about too."""
        for t in self.trades.values():
            if not t.active and t.date != today:
                continue
            for cid in (t.entry_cid, *t.exit_cids, *t.protect_cids):
                leg = self.s.ob.legs.get(cid)
                if leg is None or not leg.broker_id or not leg.filled_qty or leg.avg_price is not None:
                    continue
                key, now = f"price:{cid}", self.s.resolver.steady()
                tries, last = self._price_asked.get(cid, (0, now))
                if tries >= 2 and (now - last).total_seconds() < GONE_VIEWS_S:
                    continue
                self._price_asked[cid] = tries + 1, now
                try:
                    self.s.read_id(leg.broker_id)
                    self._unanswered.pop(key, None)
                except TransportError:
                    if self._polls_unanswered(key) >= 2 and (rows := self._entry_list(leg)) is not None:
                        self.s.from_list(leg, rows)
            entry = self.s.ob.legs.get(t.entry_cid)
            if t.avg_entry is None and t.filled_qty and entry is not None and entry.avg_price is not None:
                t.avg_entry = entry.avg_price
                self.save(t)
                self.note(t, "ENTRY_PRICE_LATE", t.avg_entry)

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
            except TransportError:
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
            if sl is not None and statuses.can_fill(sl.status):
                t.stop_broker_id, t.stop_is_leg, t.group_id = sl.id, True, sl.group_id or t.group_id
                self.note(t, "OTO_LEG_ADOPTED")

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
        return bool(t.exit_hold_until) and self.now() < dt.datetime.fromisoformat(t.exit_hold_until)

    def _book_sell(self, t: Trade, o: BrokerOrder) -> int:
        n = t.book_sell(o.id, o.filled_qty, o.filled_avg_price)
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
        # What the stop's read-back may leave of the calls the trade holds. A stop this gateway cancelled (or none
        # at all) is followed by one call, the stop that rests again. A stop that still rests may turn out to be
        # the wrong size (a partial's remainder after its sell was refused): cancel, confirm and rest follow, and
        # the read never eats into those three.
        gone = not t.stop_broker_id or self._cancel_asked(t.stop_broker_id)
        with self.s.spending(t.trade_id, 1 if gone else RESIZE_CALLS):
            self._protect(t, positions, open_orders)

    def _protect(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        if self._working_sell(t) is not None:
            return
        if not t.stop_cid and not t.stop_broker_id:
            # A2: a stop of this trade settled ABSENT that the broker reports later (its lookups lagged) rests at the
            # broker and holds the lots: it is the trade's stop again, never left beside a second one no exit cancels
            late = next(
                (x for c in reversed(t.protect_cids) if (x := self.s.ob.legs.get(c)) and x.reopened and x.live),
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
                cur = self.s.view(t.stop_broker_id, priority=True)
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
                self.s.release(t.trade_id)
            self._protection_seen(t, cur)
            self._stop_limit_watch(t, cur, positions, open_orders)
            if t.protect_given_up and t.active and self._working_sell(t) is None:
                self._give_up(t, positions, open_orders, rests=True)  # its close goes on once a minute (LO-22)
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
        t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False
        if t.protect_given_up and (self._give_up(t, positions, open_orders) or not self._stop_due(t)):
            return
        if t.rerests > self.cfg.max_rerest and not t.protect_given_up:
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
            t.rerests += 1
            self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)
            if t.rerests > self.cfg.max_rerest:
                t.protect_given_up = True
                self._give_up(t, positions, open_orders)
            return
        if t.stop_deferred is not None:
            t.stop_price, t.stop_deferred = price, None
            self._moves_ended(t, "MOVED")
        t.stop_move_cancel = ""
        t.stop_move_tries, t.stop_move_retry_at = 0, ""
        t.stop_cid, t.stop_broker_id = leg.cid, leg.broker_id or ""
        self.s.release(t.trade_id)  # the stop rests again: what the trade still held goes back to the window
        self.note(t, "PROTECTED", t.held)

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
        if self._working_sell(t) is not None:
            return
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
        another's under the pager's day key (E2)."""
        if not t.page_no:
            t.page_no = 1 + sum(1 for x in self.trades.values() if x.date == t.date and x.page_no)
            with contextlib.suppress(Exception):  # the page goes out though its number could not be saved
                self.save(t)
        self.page(f"{code}_T{t.page_no}")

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

    def _stop_due(self, t: Trade) -> bool:
        """LO-22: a give-up is not for ever. A stop is tried again a minute after the trade's last one was sent, or at
        once when that one was cancelled for a sell, in a poll in which no close is due and none works (`_protect`)."""
        last = max(
            (x for c in t.protect_cids if (x := self.s.ob.legs.get(c)) is not None),
            key=lambda x: x.sent_at,
            default=None,
        )
        if last is None or (last.broker_id and self._cancel_asked(last.broker_id)):
            return True
        # a clock set back since then does not hold it
        return not dt.timedelta(0) <= self.now() - last.sent_at < GIVE_UP_EVERY

    def _give_up(
        self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder], *, rests: bool = False
    ) -> bool:
        """Protection cannot be rested: page and close (C2), and keep managing the trade until it is flat (#635). True
        while a close is under way or was tried just now. `rests`: a stop rests again (LO-22), so nothing is paged."""
        if t.trade_id in self._closing:
            return True
        if not rests:
            self._tpage(t, "PROTECT_FAILED_CLOSING")
        last = dt.datetime.fromisoformat(t.give_up_at) if t.give_up_at else None
        if last is not None and self.now() - last < GIVE_UP_EVERY:
            return False  # one collared close a minute, never a loop of sends (E10)
        t.give_up_at = to_utc_iso(self.now())
        self.save(t)
        self.flatten(t, "PROTECT_FAILED", positions, open_orders)
        return True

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
        """`_exit`, with the trade's protective calls using the calls it holds (broker/budget.py)."""
        with self.s.spending(t.trade_id, TAIL_CALLS):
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
            topped = self.s.reserve(t.trade_id, TAIL_CALLS + 2)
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
        elif not self.s.budget_room(EXIT_CALLS):
            self.note(t, "EXIT_DEFERRED_BUDGET")
            return False
        try:
            # review B d: the account still holds the lots before the stop goes. A cancel known to have landed is past
            # that, and may have no call for it: the fresh read below sizes the sell
            pre = positions.get(t.symbol) if landed else self.s.b.position(t.symbol)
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
        if pre is None or pre.qty < t.held:
            # less than the trade's own lots (taken by hand, or a fill the view has not shown yet): the stop stays,
            # nothing is sold, and the next poll looks again; no cancel and re-rest churn on every poll
            self._tpage(t, "EXIT_POSITION_SHORTFALL")
            self.note(t, "EXIT_POSITION_SHORTFALL")
            return False
        n = sum(1 for x in self._stop_legs(t) if x.broker_id and x.broker_id != t.stop_broker_id)
        stop_id = t.stop_broker_id or next((x.cid for x in self._stop_legs(t)), "")
        # P-BUD: a stop is never cancelled unless the calls to sell or to rest it again are already held. They are
        # held here, before the cancel is asked, all or none and counted as made: for each stop its read, its cancel
        # and the read that shows it landed (LO-4), then the fresh position read, the sell, the stop rested again,
        # and a partial's three more. What is not used goes back.
        partial = qty < t.held
        tail = TAIL_CALLS + (PARTIAL_CALLS if partial else 0)
        need = STOP_CALLS * (n + (1 if t.stop_broker_id else 0)) + tail
        asked_before = bool(stop_id) and t.exit_hold_stop == stop_id
        if not self.s.reserve(t.trade_id, need) and not (asked_before and self.s.holding(t.trade_id) >= 2):
            self.note(t, "EXIT_DEFERRED_BUDGET")
            return False
        gone = self._cancel_stop(t)
        # what follows stays held, with one more read for a cancel that has not landed yet. The rest is free again
        self.s.release(t.trade_id, keep=tail if gone else tail + 1)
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
        try:
            fresh = self.s.b.position(t.symbol)  # review B d: one fresh read before any sell
        except TransportError:
            self._tpage(t, "SELL_NO_FRESH_POSITION")
            self.protect(t, positions, open_orders)
            return False
        if fresh is None or fresh.qty < t.held:
            # the account holds less than the trade's own lots: never sell what is not ours (lot taken by hand)
            self._tpage(t, "EXIT_POSITION_SHORTFALL")
            self.note(t, "EXIT_POSITION_SHORTFALL")
            self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)
            return False
        free = fresh.qty_available
        qty = min(qty, t.held, free)
        if qty <= 0:
            self.note(t, "EXIT_NOTHING_AVAILABLE")
            self.protect(t, positions, open_orders)
            return False
        if qty < t.held and not self.s.reserve(t.trade_id, TAIL_CALLS - 1 + PARTIAL_CALLS):
            # a partial goes on only while the trade holds all that follows: the remainder's stop, the sell, and the
            # three calls that put every lot back under one stop when the sell is refused. Earlier polls' reads may
            # have used some of what it held, or the broker makes it a partial only now (fewer lots available than
            # held): without them the whole stop goes back and the sell waits.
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
        t.exit_sent_at = to_utc_iso(self.now())
        self.save(t)
        # not for a part of the trade: the stop that rests for the remainder holds the other lots, not these
        if leg.state is S.REFUSED and rem <= 0 and self._held_by_a_stop(t, leg):
            t.state = "open"  # the exit is asked again; until then the lots are under the stop that holds them
            self.save(t)
            return False
        if leg.state is S.REFUSED:
            t.sell_refusals += 1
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
        return self._resume_exit(t, positions, open_orders)

    def _working_sell(self, t: Trade) -> Any:
        for cid in reversed(t.exit_cids):
            leg = self.s.ob.legs.get(cid)
            if leg is not None and not leg.terminal and leg.state is not S.ABSENT:
                return leg
        return None

    def _resume_exit(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> bool:
        """Follow the working sell until it fills, its time runs out (then cancel, confirm, re-protect), or the
        poll's deadline comes (then the next poll goes on). The stop is never put back under a working sell."""
        leg = self._working_sell(t)
        if leg is None:
            return t.held <= 0
        sent = dt.datetime.fromisoformat(t.exit_sent_at) if t.exit_sent_at else self.now()
        while True:
            if leg.unresolved:
                self.s.resolver.resolve(leg)
            elif leg.broker_id:
                try:
                    self.s.read_id(leg.broker_id, priority=True)
                except TransportError:
                    pass
            if leg.terminal or leg.state is S.ABSENT:
                break
            if self.now() - sent >= dt.timedelta(seconds=self.cfg.sell_timeout_s):
                if leg.broker_id:
                    self.s.cancel(leg.broker_id)
                    ok, _ = self.s.confirm_terminal(leg.broker_id, priority=True)
                    if not ok:
                        self.note(t, "EXIT_CANCEL_UNCONFIRMED")
                        if leg.broker_id:
                            self._book_leg(t, leg.broker_id)
                        return False  # the next poll follows it again
                break
            if self.past_deadline():
                self.note(t, "EXIT_WORKING")
                return False
            self.sleep(self.cfg.poll_s)
        if leg.broker_id:
            self._book_leg(t, leg.broker_id)
        if t.held <= 0:
            self._closed(t, t.exit_reason or "exit")
            return True
        t.state = "open"
        self.save(t)
        self.protect(t, positions, open_orders)
        return False

    def _book_leg(self, t: Trade, broker_id: str) -> None:
        cid = self.s.ob.by_broker_id.get(broker_id)
        leg = self.s.ob.legs.get(cid) if cid else None
        if leg is not None and leg.filled_qty and leg.avg_price is not None:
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
        if self._working_sell(t) is not None:
            return self._resume_exit(t, positions, open_orders)
        q = self._quote(t)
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
