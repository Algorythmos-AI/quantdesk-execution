# Ported from trading-lab-research@96b66c09 src/wt/risk/pretrade.py + src/wt/risk/options_guard.py; changes: live arming not paper lock, every check blocking (H7), sizing from fresh broker numbers, exits gated by quantity only.
"""The pre-trade guard. Two questions, kept apart on purpose:

`entry(...)` - may this entry be sent, and how big? Every check applies and every check blocks (#713: an entry is
never sent without this guard). The answer is a list of reason codes (empty = allowed) and the size.

`exit_codes(...)` - may this exit, stop or flatten be sent? Only what could do harm is refused: a quantity that is
not positive, a sell larger than the position's available quantity (an accidental short), a buy that is not covering.
Caps, latches, kills, arming and market hours NEVER block an exit (#712). A halt does not refuse an exit; it defers
it (nothing exits into a halt, H6), which the caller handles.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from quantdesk_core.clock import Session
from quantdesk_core.kill import KillReading
from quantdesk_core.safety import AccountPolicy, ArmingRecord, arming_violations

from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.risk.margin import margin_codes
from quantdesk_execution.risk.sizing import Size, SizeInputs, size
from quantdesk_execution.types import Account, AssetClass, Quote


@dataclass(frozen=True)
class EntryContext:
    """Everything the guard needs, gathered fresh by the gateway for this one entry."""

    now: dt.datetime
    arming: ArmingRecord | None
    disarmed_codes: Sequence[str]  # why the session is disarmed (journal failure, latch, reconcile, skew, ...)
    account: Account | None  # read fresh for this order (C6); None when it could not be read
    env: object
    policy: AccountPolicy
    kill: KillReading
    latches: Sequence[str]
    lease_ok: bool
    reconcile_clean: bool
    broker_view_fresh: bool  # the stream is up, or the last poll is recent (H5)
    heartbeat_ok: bool
    session: Session | None
    calendar_ok: bool
    quote: Quote | None
    engine_committed_usd: Decimal
    gross_usd: Decimal
    symbol_usd: Decimal
    open_positions: int
    engine_unresolved: int  # legs of this engine whose outcome is unknown
    orders_last_minute: int
    holds_symbol: bool  # the account already holds this symbol or contract
    expiry_day: bool  # an option on its last trading day
    market_halt: bool  # a market-wide circuit breaker is in force (kill 1, H6)
    # the account's working, unfilled entries (every engine): what they add to the maintenance requirement and take
    # from buying power once they fill (risk/margin.py)
    reserved_requirement_usd: Decimal = Decimal(0)
    reserved_cost_usd: Decimal = Decimal(0)
    extra: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class EntryAsk:
    engine: str
    option: bool
    side: str
    qty: int
    limit_price: Decimal
    stop_price: Decimal | None  # the protective stop (None is refused)
    engine_max_loss: Decimal
    stop_limit_price: Decimal | None = None  # the stop's limit, when the protection is a stop-limit


@dataclass(frozen=True)
class Decision:
    codes: tuple[str, ...]
    size: Size | None

    @property
    def ok(self) -> bool:
        return not self.codes and self.size is not None and self.size.qty > 0


def _quote_codes(ask: EntryAsk, ctx: EntryContext, lim: Limits) -> list[str]:
    q = ctx.quote
    if q is None:
        return ["QUOTE_MISSING"]
    out = []
    if q.feed != ("opra" if ask.option else "sip"):
        out.append("QUOTE_FEED_NOT_ALLOWED")  # #718/#720: SIP and OPRA only, never iex or indicative
    age = (ctx.now - q.ts).total_seconds()
    if age < -lim.future_tolerance_s:
        out.append("QUOTE_FUTURE_DATED")  # #725
    elif age > lim.max_quote_age_s(ask.option):
        out.append("QUOTE_STALE")
    if ctx.session is not None and q.ts < ctx.session.open <= ctx.now:
        out.append("QUOTE_BEFORE_OPEN")  # M7: the gap at the open is priced on a quote from the session
    if q.halted:
        out.append("HALTED")
    if not q.usable:
        out.append("QUOTE_NOT_USABLE")
    if q.bid <= 0 or q.ask <= 0 or q.ask <= q.bid:
        out.append("QUOTE_CROSSED_OR_LOCKED")
        return out
    mid = q.mid
    if (q.ask - q.bid) / mid * 100 > lim.max_spread_pct(ask.option):
        out.append("SPREAD_TOO_WIDE")
    if abs(ask.limit_price / mid - 1) * 100 > lim.collar_pct(ask.option):
        out.append("PRICE_COLLAR")
    return out


def entry(ask: EntryAsk, ctx: EntryContext, lim: Limits) -> Decision:
    codes: list[str] = []
    acct = ctx.account
    if acct is None:
        codes.append("ACCOUNT_UNREADABLE")
    else:
        codes += arming_violations(ctx.arming, ctx.now, acct.account_number, ctx.env, ctx.policy)
        if not acct.tradable:
            codes.append("ACCOUNT_NOT_TRADABLE")
        codes += account_fact_codes(acct, lim)
    codes += [f"DISARMED_{c}"[:32] for c in ctx.disarmed_codes]
    if not ctx.kill.entries_allowed:
        codes.append("KILL_UNREADABLE" if ctx.kill.unreadable else f"KILL_{int(ctx.kill.state or 1)}")
    # a latch file that cannot be read holds entries as a latch would, but it is a fault, not a loss: its own code
    for code in (
        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_" + x.split(":")[0].upper() for x in ctx.latches
    ):
        if code not in codes:
            codes.append(code)
    for ok, code in (
        (ctx.lease_ok, "LEASE_NOT_HELD"),
        (ctx.reconcile_clean, "RECONCILE_UNCLEAN"),
        (ctx.broker_view_fresh, "BROKER_VIEW_STALE"),
        (ctx.heartbeat_ok, "ENGINE_HEARTBEAT_LOST"),
        (ctx.calendar_ok, "CALENDAR_NOT_COVERED"),
        (not ctx.market_halt, "MARKET_WIDE_HALT"),
        (ctx.engine_unresolved == 0, "OUTCOME_UNKNOWN"),
        (not ctx.holds_symbol, "ALREADY_HELD"),
    ):
        if not ok:
            codes.append(code)
    if ask.side != "buy":
        codes.append("ENTRY_NOT_A_BUY")
    if ask.stop_price is None or ask.stop_price <= 0:
        codes.append("ENTRY_WITHOUT_PROTECTION")
    elif ask.option:
        if not option_stop_below_entry(ask.stop_price, ask.limit_price):
            codes.append("ENTRY_STOP_NOT_BELOW")  # O1
        elif ctx.quote is not None and ctx.quote.bid > 0 and not option_stop_below_bid(ask.stop_price, ctx.quote.bid):
            codes.append("ENTRY_STOP_AT_BID")  # G-D5: a stop that would trigger as soon as the entry fills
        if ask.stop_limit_price is not None and not option_stop_limit_fills(ask.stop_limit_price, ask.stop_price):
            codes.append("ENTRY_STOP_LIMIT_ABOVE_STOP")  # O1
    s = ctx.session
    if s is None:
        codes.append("MARKET_CLOSED")
    elif not (s.open <= ctx.now < s.close - lim.flat_before_close):
        codes.append("OUTSIDE_ENTRY_WINDOW")
    if ask.option and ctx.expiry_day and s is not None and ctx.now >= s.close - lim.option_no_open_before_close:
        codes.append("EXPIRY_NO_OPENINGS")  # H8
    if ctx.orders_last_minute >= lim.max_orders_per_minute:
        codes.append("ORDER_RATE")
    codes += _quote_codes(ask, ctx, lim)
    sz: Size | None = None
    arm = ctx.arming
    if acct is not None and arm is not None and ask.stop_price is not None:
        if ctx.open_positions >= arm.max_positions:
            codes.append("MAX_POSITIONS")
        mult = 100 if ask.option else 1
        sz = size(
            SizeInputs(
                asked=ask.qty,
                price=ask.limit_price,
                stop=ask.stop_price,
                multiplier=mult,
                option=ask.option,
                budget_left=arm.budget_for(ask.engine) - ctx.engine_committed_usd,
                equity=acct.equity,
                equity_fraction=lim.equity_fraction,
                buying_power=acct.options_buying_power if ask.option else acct.buying_power,
                per_trade_max_loss=min(arm.per_trade_max_loss_usd, ask.engine_max_loss),
                gap_through_factor=lim.gap_through_factor,
                gross_left=arm.max_gross_usd - ctx.gross_usd,
            )
        )
        conc_left = arm.max_gross_usd * lim.concentration_fraction - ctx.symbol_usd
        if sz.qty > 0 and sz.qty * ask.limit_price * mult > conc_left:
            codes.append("CONCENTRATION")
        if sz.qty <= 0:
            codes.append("SIZE_ZERO")
        else:
            codes += margin_codes(
                acct,
                ask.option,
                sz.qty * ask.limit_price * mult,
                lim.stock_maintenance_rate,
                ctx.reserved_requirement_usd,
                ctx.reserved_cost_usd,
            )
    return Decision(tuple(dict.fromkeys(codes)), sz)


def option_stop_below_entry(stop: Decimal, limit: Decimal) -> bool:
    """O1: a long option's protective stop rests below its entry limit, as both are sent: the buy limit on the grid
    rounded down and the sell stop rounded up (broker/ticks.py). A limit that is not a positive price proves
    nothing, so the answer is no."""
    try:
        return to_tick(stop, AssetClass.OPTION, "up") < to_tick(limit, AssetClass.OPTION, "down")
    except ValueError:
        return False


def option_stop_below_bid(stop: Decimal, bid: Decimal) -> bool:
    """G-D5: a long option's protective sell stop rests below the bid the entry was judged on, as the stop is sent:
    rounded up to the grid (broker/ticks.py). A stop at or above the bid would trigger as soon as the entry fills. A
    bid that is not a positive price proves nothing, so the answer is no (the quote checks refuse such a quote)."""
    try:
        return bid > 0 and to_tick(stop, AssetClass.OPTION, "up") < bid
    except ValueError:
        return False


def option_stop_limit_fills(stop_limit: Decimal, stop: Decimal) -> bool:
    """O1: a protective stop-limit sell can fill when it triggers only if its limit is at or below its stop, as both
    are sent: the limit on the grid rounded down and the stop rounded up (protect/orders.py). A stop limit or a stop
    that is not a positive price proves nothing, so the answer is no."""
    try:
        return to_tick(stop_limit, AssetClass.OPTION, "down") <= to_tick(stop, AssetClass.OPTION, "up")
    except ValueError:
        return False


def account_fact_codes(acct: Account, lim: Limits) -> list[str]:
    """F5: the account is 1x, cannot short, and trades options at exactly the planned level (2: long calls and puts;
    QD-DEC-0005, the same on every account). The trading level must equal it and the approved level must be at least
    it (the owner's decision of 21 Dec 2026): the broker may approve an account above 2 and no setting lowers the
    approval, while the account's `max_options_trading_level` setting lowers the trading level, and the trading level
    is the one the broker enforces on every order, so an order above level 2 is still refused there.
    A fact the broker did not send (None) is a mismatch: the check fails closed. Run at arming and on every entry's
    fresh account read."""
    approved, trading = acct.options_approved_level, acct.options_trading_level
    ok = (
        acct.multiplier == lim.account_multiplier
        and acct.shorting_enabled is lim.account_shorting_enabled
        and trading is not None
        and trading == lim.account_options_level
        and approved is not None
        and approved >= lim.account_options_level
    )
    return [] if ok else ["ACCOUNT_FACTS_MISMATCH"]


def exit_codes(side: str, qty: int, position_qty: int, resting_sells: int) -> list[str]:
    """Why an exit, stop or flatten must not go out; empty = send it. Nothing here is a cap (#712).

    `resting_sells` counts sells still working at the broker in this symbol, excluding any the gateway has read back
    as cancelled (the open-orders list lags a cancel). A sell must fit in position - resting sells: it can never open
    a short."""
    out = []
    if qty <= 0:
        out.append("QTY_NOT_POSITIVE")
    if position_qty > 0:
        if side != "sell":
            out.append("EXIT_WRONG_SIDE")
        elif qty > position_qty - resting_sells:
            out.append("EXIT_EXCEEDS_POSITION")
    elif position_qty < 0:
        if side != "buy" or qty > -position_qty:
            out.append("EXIT_EXCEEDS_POSITION")
    else:
        out.append("NO_POSITION")
    return out
