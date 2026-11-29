# Ported from trading-lab-research@96b66c09 src/wt/oms/manager.py (+ multi.py, options.py); changes: one manager for stocks and options driven by intents, OTO entries, H1, option stop re-rest, never adopts, late fills reopen.
"""The order manager: one trade per entry intent, kept protected at the broker until it is flat.

Rules kept from production, whatever is asked:
  * The trade file is saved before an order is sent and after every change; every send has its own client id.
  * At most one resting protective sell per trade. Every exit runs: cancel the stop -> CONFIRM the cancel (an error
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

import datetime as dt
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from quantdesk_core.clock import to_utc_iso
from quantdesk_core.ids import client_order_id

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.sender import Sender
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.protect.orders import collared_sell_price, sell_request, stop_request
from quantdesk_execution.protect.stocks import stop_leg
from quantdesk_execution.risk.guard import exit_codes
from quantdesk_execution.types import BrokerOrder, OrderRequest, Position, Quote

FLATTEN_WAIT = dt.timedelta(minutes=5)
LAST_CALL = dt.timedelta(minutes=5)
GIVE_UP_EVERY = dt.timedelta(seconds=60)
STOP_LIMIT_GRACE = dt.timedelta(seconds=10)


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
        self._closing: set[str] = set()  # trades inside flatten(): protect() must not start another one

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
            return self.quotes.quote(t.symbol, t.option)
        except Exception:  # noqa: BLE001 — no quote is a deferral, never a crash of the exit path
            return None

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
        if t.state in ("entering", "absent"):
            self._sync_entry(t)
        if t.state in ("open", "exiting"):
            self._late_entry_fills(t)
            self._book_sell_legs(t)
            self.protect(t, positions, open_orders)

    def _sync_entry(self, t: Trade) -> None:
        leg = self.s.ob.legs.get(t.entry_cid)
        if leg is None:
            t.state = "aborted"
            self.note(t, "ENTRY_NOT_IN_OUTBOX")
            return
        if leg.unresolved:
            return  # the resolver settles it; nothing else is sent for this intent meanwhile (C1)
        if leg.state is S.ABSENT and leg.filled_qty == 0:
            if t.state != "absent":
                t.state = "absent"
                self.note(t, "ENTRY_ABSENT_AFTER_WINDOW")
            return
        if t.state == "absent":
            t.state = "entering"
            self.note(t, "ENTRY_LATE_EVIDENCE")
            self.page("LATE_FILL_AFTER_ABSENT")
        try:
            parent = self.s.view(leg.broker_id) if leg.broker_id else self.s.read(leg)
        except TransportError:
            return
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
                self.s.cancel(leg.broker_id)
                ok, _ = self.s.confirm_terminal(leg.broker_id)
                self._book_entry(t)
                if ok and t.filled_qty == 0:
                    t.state = "aborted"
                    self.note(t, "ENTRY_TTL_EXPIRED")
                elif t.filled_qty > 0:
                    self._partial(t, leg.broker_id)

    def _book_sell_legs(self, t: Trade) -> None:
        """E1: every exit, flatten and protect leg of the trade is followed to its terminal state, and its fills
        reduce the trade, whenever they land (an exit whose cancel was unconfirmed can fill a poll later)."""
        for cid in [*t.exit_cids, *t.protect_cids]:
            leg = self.s.ob.legs.get(cid)
            if leg is None or not leg.broker_id:
                continue
            if not leg.terminal:
                try:
                    self.s.view(leg.broker_id)
                except TransportError:
                    continue
            if (
                leg.filled_qty
                and leg.avg_price is not None
                and t.book_sell(leg.broker_id, leg.filled_qty, leg.avg_price)
            ):
                self.note(t, "SELL_FILL_BOOKED", leg.kind, leg.filled_qty)
        if t.held <= 0:
            self._closed(t, t.exit_reason or "exit")

    def _late_entry_fills(self, t: Trade) -> None:
        """An open trade whose entry is not known terminal (the H1 timer ran out before the cancel was confirmed):
        keep cancelling it and keep booking its fills, so a late fill is protected, never an unknown position."""
        leg = self.s.ob.legs.get(t.entry_cid)
        if leg is None or leg.terminal or not leg.broker_id:
            return
        try:
            self.s.read_id(leg.broker_id)
        except TransportError:
            return
        if not leg.terminal:
            self.s.cancel(leg.broker_id)
        if self._book_entry(t):
            self.note(t, "ENTRY_FILL_AFTER_OPEN", t.filled_qty)
        if leg.state is S.FILLED and not t.option and not t.stop_broker_id:
            # E16: the parent completed after the H1 timer: its OTO leg is live and is this trade's stop
            parent = self.s.read_id(leg.broker_id)
            sl = stop_leg(parent) if parent is not None else None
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
            ok, parent = self.s.confirm_terminal(entry_broker_id)
            self._book_entry(t)
            if not ok:
                self._h1_timer(t)
                return
            if parent is not None:  # the held leg is cancelled with its parent; it must be terminal too
                sl = stop_leg(self.s.read_id(entry_broker_id) or parent)
                if sl is not None and not statuses.is_terminal(sl.status):
                    ok2, _ = self.s.confirm_terminal(sl.id)
                    if not ok2:
                        self._h1_timer(t)
                        return
        self._book_entry(t)
        t.state = "open"
        t.stop_broker_id, t.stop_is_leg = "", False
        self.note(t, "H1_PARENT_CANCEL_CONFIRMED", t.filled_qty)

    def _h1_timer(self, t: Trade) -> None:
        started = dt.datetime.fromisoformat(t.h1_started_at)
        if self.now() - started >= dt.timedelta(seconds=self.cfg.h1_timer_s):
            self.note(t, "H1_TIMER_EXPIRED")
            self.page("H1_PROTECTION_TIMEOUT")
            t.state = "open"
            t.protect_given_up = True
            self.save(t)

    def _hold_active(self, t: Trade) -> bool:
        return bool(t.exit_hold_until) and self.now() < dt.datetime.fromisoformat(t.exit_hold_until)

    def _book_sell(self, t: Trade, o: BrokerOrder) -> int:
        n = t.book_sell(o.id, o.filled_qty, o.filled_avg_price)
        if n:
            self.save(t)
        return n

    def protect(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """Keep one resting stop for the trade's lots (#716). Called every poll."""
        if t.stop_cid and not t.stop_broker_id:
            sleg = self.s.ob.legs.get(t.stop_cid)
            if sleg is not None and sleg.broker_id:
                t.stop_broker_id = sleg.broker_id
            elif sleg is not None and sleg.unresolved:
                return  # its outcome is not known yet: never a second stop on top
        cur: BrokerOrder | None = None
        if t.stop_broker_id:
            try:
                cur = self.s.view(t.stop_broker_id)
            except TransportError:
                return
            if cur is not None:
                self._book_sell(t, cur)
        if t.held <= 0:
            self._closed(t, "stop")
            return
        pos_now = positions.get(t.symbol)
        target = min(t.held, pos_now.qty) if pos_now is not None and pos_now.qty > 0 else t.held
        if cur is not None and statuses.is_resting_protection(cur) and cur.remaining == target:
            self._stop_limit_watch(t, cur, positions, open_orders)
            return  # protected at the broker
        if cur is not None and cur.status == "held":
            return  # an OTO leg before the parent completes: H1 handles it, never counted as protection
        if cur is not None and statuses.can_fill(cur.status) and not statuses.is_resting_protection(cur):
            return  # being cancelled or replaced: wait for it to end
        if self._hold_active(t):
            return
        if cur is not None and statuses.is_resting_protection(cur):  # the wrong size: cancel, confirm, rest anew
            self.s.cancel(cur.id)
            ok, o = self.s.confirm_terminal(cur.id)
            if o is not None:
                self._book_sell(t, o)
            if not ok:
                self.note(t, "STOP_RESIZE_DEFERRED")
                return
            if t.held <= 0:
                self._closed(t, "stop")
                return
        elif (t.stop_broker_id or t.stop_cid) and t.stop_deferred is None and not self._rate_limited(t.stop_cid):
            t.rerests += 1
            self.note(t, "PROTECT_MISSING", t.rerests)
            self.page("PROTECT_MISSING")
        t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False
        if t.protect_given_up:
            self._give_up(t, positions, open_orders)
            return
        if t.rerests > self.cfg.max_rerest:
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
        )
        # E1/E20: protect what is actually there. Never more than the position less other resting sells (no short),
        # and the broker's own qty_available, when larger, is allowed (our own count can lag a cancel).
        room = max(pos.qty - others, min(pos.qty_available, pos.qty))
        qty = min(t.held, room)
        if qty <= 0:
            self.note(t, "STOP_NO_ROOM", pos.qty, others)
            self.page("UNPROTECTED_NO_ROOM")
            return
        if qty < t.held:
            self.page("PROTECTED_SHORTFALL")
        codes = exit_codes("sell", qty, pos.qty, pos.qty - room)
        if codes:
            self.note(t, "STOP_REFUSED_BY_GUARD", *codes)
            return
        price = max(t.stop_price, t.stop_deferred or Decimal(0))
        req = stop_request(self._cid(t, "protect"), t.symbol, qty, t.asset_class, price, t.stop_limit)
        leg = self.s.send("protect", t.trade_id, t.engine, req, entry=False)
        t.protect_cids.append(leg.cid)
        if leg.state is S.REFUSED:
            if leg.reason == "BROKER_RATE_LIMITED":  # transient: tried again next poll, never a reason to give up
                self.note(t, "STOP_RATE_LIMITED")
                self.page("BROKER_RATE_LIMITED")
                return
            t.rerests += 1
            self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)
            if t.rerests > self.cfg.max_rerest:
                t.protect_given_up = True
                self._give_up(t, positions, open_orders)
            return
        if t.stop_deferred is not None:
            t.stop_price, t.stop_deferred = price, None
        t.stop_cid, t.stop_broker_id = leg.cid, leg.broker_id or ""
        self.note(t, "PROTECTED", t.held)

    def _stop_limit_watch(
        self, t: Trade, cur: BrokerOrder, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> None:
        """E13: a stop-limit whose stop the market has crossed but which has not filled within 10 s (the price gapped
        through its limit) is no protection: it is replaced by a collared marketable limit."""
        if cur.type != "stop_limit" or cur.stop_price is None:
            return
        q = self._quote(t)
        crossed = q is not None and not q.halted and q.bid <= cur.stop_price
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
            self.page("STOP_LIMIT_UNFILLED")
            self.flatten(t, "STOP_LIMIT_UNFILLED", positions, open_orders)

    def _rate_limited(self, cid: str) -> bool:
        """The last stop's send met a 429 and was never found: a rate limit, not a broker that keeps ending stops."""
        leg = self.s.ob.legs.get(cid) if cid else None
        return leg is not None and leg.state is S.ABSENT and leg.reason.startswith("HTTP 429")

    def _give_up(self, t: Trade, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> None:
        """Protection cannot be rested: page and close (C2), and keep managing the trade until it is flat (#635)."""
        if t.trade_id in self._closing:
            return
        self.page("PROTECT_FAILED_CLOSING")
        last = dt.datetime.fromisoformat(t.give_up_at) if t.give_up_at else None
        if last is not None and self.now() - last < GIVE_UP_EVERY:
            return  # one collared close a minute, never a loop of sends (E10)
        t.give_up_at = to_utc_iso(self.now())
        self.save(t)
        self.flatten(t, "PROTECT_FAILED", positions, open_orders)

    def _closed(self, t: Trade, reason: str) -> None:
        if t.state != "closed":
            t.state, t.exit_reason = "closed", t.exit_reason or reason
            self.note(t, "CLOSED", t.exit_reason)

    # ---- exits ---------------------------------------------------------------------------------------------------
    def _cancel_stop(self, t: Trade) -> bool:
        """Cancel the trade's resting stop and confirm. True when no stop of the trade rests any more."""
        if not t.stop_broker_id:
            return True
        try:
            cur = self.s.read_id(t.stop_broker_id)
        except TransportError:
            return False
        if cur is not None:
            self._book_sell(t, cur)
            if statuses.is_terminal(cur.status):
                t.stop_broker_id, t.stop_cid = "", ""
                return True
        self.s.cancel(t.stop_broker_id)
        ok, o = self.s.confirm_terminal(t.stop_broker_id)
        if o is not None:
            self._book_sell(t, o)
        if ok:
            t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False
            self.save(t)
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
        force: bool = False,
    ) -> bool:
        """Sell up to `qty` of the trade's lots. True once the trade is flat."""
        if t.state not in ("open", "exiting"):
            return t.state == "closed"
        q = self._quote(t)
        if q is not None and q.halted and (q.halt_state == "halted" or not force):
            self.note(t, "EXIT_DEFERRED_HALT")  # nothing exits into a halt (H6)
            return False
        if market and (q is None or self.opening_minute()):
            self.note(t, "MARKET_REFUSED")
            return False
        stop_id = t.stop_broker_id
        if not self._cancel_stop(t):
            if t.exit_hold_stop != stop_id:  # the hold starts once per stop and is never extended (DEC-0071)
                t.exit_hold_stop = stop_id
                t.exit_hold_until = to_utc_iso(self.now() + dt.timedelta(seconds=self.cfg.exit_hold_s))
            self.note(t, "EXIT_DEFERRED_STOP_UNCONFIRMED", stop_id)
            return False
        t.exit_hold_until, t.exit_hold_stop = "", ""
        if t.held <= 0:
            self._closed(t, "stop")
            return True
        qty = min(qty, t.held)
        pos = positions.get(t.symbol)
        if pos is None or pos.qty < t.held:
            # the account holds less than the trade's own lots: never sell what is not ours (lot taken by hand)
            self.page("EXIT_POSITION_SHORTFALL")
            self.note(t, "EXIT_POSITION_SHORTFALL")
            self.protect(t, positions, open_orders)
            return False
        t.state, t.exit_reason = "exiting", reason
        self.save(t)
        if qty < t.held:  # a partial: the remainder's stop rests before the sell goes out (multi.partial_exit)
            rem = t.held - qty
            req = stop_request(self._cid(t, "protect"), t.symbol, rem, t.asset_class, t.stop_price, t.stop_limit)
            sleg = self.s.send("protect", t.trade_id, t.engine, req, entry=False)
            if sleg.state is S.REFUSED:
                t.state = "open"
                self.note(t, "PARTIAL_REMAINDER_STOP_REFUSED")
                self.protect(t, positions, open_orders)
                return False
            t.stop_cid, t.stop_broker_id = sleg.cid, sleg.broker_id or ""
        if market:
            req = sell_request(self._cid(t, kind), t.symbol, qty, t.asset_class, None, "market")
        else:
            px = limit
            if px is None:
                if q is None:
                    self.note(t, "EXIT_NO_QUOTE")
                    t.state = "open"
                    self.protect(t, positions, open_orders)
                    return False
                px = collared_sell_price(q, self._collar(t), t.asset_class)
            req = sell_request(self._cid(t, kind), t.symbol, qty, t.asset_class, px)
        resting = self._resting_sells(t.symbol, [o for o in open_orders if o.id != t.stop_broker_id])
        codes = exit_codes("sell", qty, pos.qty - (t.held - qty if qty < t.held else 0), resting)
        if codes:
            self.note(t, "EXIT_REFUSED_BY_GUARD", *codes)
            t.state = "open"
            self.protect(t, positions, open_orders)
            return False
        leg = self.s.send(kind, t.trade_id, t.engine, req, entry=False)
        t.exit_cids.append(leg.cid)
        self.save(t)
        if leg.state is S.REFUSED:
            self.note(t, "EXIT_REFUSED_BY_BROKER")
            t.state = "open"
            self.protect(t, positions, open_orders)
            return False
        waited = 0.0
        while waited < self.cfg.sell_timeout_s:
            if leg.unresolved:
                self.s.resolver.resolve(leg)
            elif leg.broker_id:
                try:
                    self.s.read_id(leg.broker_id)
                except TransportError:
                    pass
            if leg.state is S.FILLED:
                break
            self.sleep(self.cfg.poll_s)
            waited += self.cfg.poll_s
        if leg.state is not S.FILLED and leg.broker_id:
            self.s.cancel(leg.broker_id)
            ok, _ = self.s.confirm_terminal(leg.broker_id)
            if not ok:
                self.note(t, "EXIT_CANCEL_UNCONFIRMED")
                self._book_leg(t, leg.broker_id)
                return False  # the next poll's protect() sees what is left
        if leg.broker_id:
            self._book_leg(t, leg.broker_id)
        if t.held <= 0:
            self._closed(t, reason)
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

    def flatten(self, t: Trade, reason: str, positions: Mapping[str, Position], open_orders: list[BrokerOrder]) -> bool:
        """Close everything the trade holds: collared marketable limits, widening; a market order only as the last
        resort, never into a halt (C4, H6)."""
        if t.trade_id in self._closing:
            return False
        self._closing.add(t.trade_id)
        try:
            return self._flatten(t, reason, positions, open_orders)
        finally:
            self._closing.discard(t.trade_id)

    def _flatten(
        self, t: Trade, reason: str, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> bool:
        if t.state in ("entering", "absent"):
            leg = self.s.ob.legs.get(t.entry_cid)
            if leg is not None and leg.broker_id and not leg.terminal:
                self.s.cancel(leg.broker_id)
                self.s.confirm_terminal(leg.broker_id)
            self._sync_entry(t)
            if t.state == "entering" and t.filled_qty > 0:
                self._partial(t, leg.broker_id if leg is not None and leg.broker_id else "")
            if t.state != "open":
                return t.state in ("aborted", "closed")
        force = False
        q = self._quote(t)
        if q is None or q.halted:
            # E6: page at once; wait while the symbol is POSITIVELY halted; otherwise (no quote, or a halt state that
            # is only unknown) wait at most FLATTEN_WAIT, or until the close minus 5 minutes, then close on the
            # broker's own mark with a collared limit
            if not t.flatten_deferred_since:
                t.flatten_deferred_since = to_utc_iso(self.now())
                self.save(t)
            self.page("FLATTEN_DEFERRED")
            since = dt.datetime.fromisoformat(t.flatten_deferred_since)
            close = self.session_close()
            late = self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)
            positively = q is not None and q.halt_state == "halted"
            if positively or not late:
                self.note(t, "FLATTEN_DEFERRED", "HALTED" if positively else ("HALT_UNKNOWN" if q else "NO_QUOTE"))
                return False
            mark = q.bid if q is not None else (positions[t.symbol].current_price if t.symbol in positions else None)
            if mark is None or mark <= 0:
                self.note(t, "FLATTEN_NO_PRICE")
                return False
            q = Quote(t.symbol, mark, mark, self.now(), "broker", halted=False)
            force = True
            self.note(t, "FLATTEN_ON_BROKER_MARK")
        for collar in self.cfg.flatten_collars_pct:
            px = collared_sell_price(q, collar, t.asset_class)
            if self.exit(t, t.held, px, reason, positions, open_orders, kind="flatten", force=force):
                return True
        if t.option:
            return False  # E10: an option is never sold at market; the next poll tries the collars again
        return self.exit(t, t.held, None, reason, positions, open_orders, kind="flatten", market=True, force=force)

    def move_stop(
        self, t: Trade, new_stop: Decimal, positions: Mapping[str, Position], open_orders: list[BrokerOrder]
    ) -> str:
        """Raise the trade's stop. Never lowers it. Returns a reason code ("" when the new stop rests)."""
        if t.state != "open":
            return "NOT_OPEN"
        if new_stop <= t.stop_price:
            return "STOP_NOT_RAISED"
        if not self._cancel_stop(t):
            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))
            self.note(t, "STOP_MOVE_DEFERRED", new_stop)
            return "STOP_MOVE_DEFERRED"
        old = t.stop_price
        t.stop_price, t.stop_deferred = new_stop, None
        self.save(t)
        self.protect(t, positions, open_orders)
        if not t.stop_broker_id and not t.stop_cid:
            t.stop_price = old
            self.note(t, "STOP_MOVE_REFUSED", new_stop)
            self.protect(t, positions, open_orders)
            return "STOP_MOVE_REFUSED"
        return ""
