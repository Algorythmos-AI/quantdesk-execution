"""Static limits that are not dollar figures. Every dollar limit is the owner's and comes from the arming record
(`quantdesk_core.safety.ArmingRecord`): engine budgets, per-trade, per-day and per-week loss, positions, gross."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Limits:
    equity_fraction: Decimal = Decimal("0.25")  # one entry never commits more than this share of equity
    # F5: the account facts arming and every entry require (Alpaca's fields), else ACCOUNT_FACTS_MISMATCH
    account_multiplier: str = "1"  # 1x: no margin loan
    account_shorting_enabled: bool = False  # long only at the broker too: an oversell or an exercised put is refused
    # options_trading_level must EQUAL this and options_approved_level must be AT LEAST this (QD-DEC-0005; the
    # owner's decision of 21 Dec 2026): level 2 is long calls and puts. The broker enforces the trading level on every
    # order, and the account's max_options_trading_level setting lowers it; no setting lowers the approved level,
    # which the broker may set above 2, so an approval above 2 is accepted while trading stays capped at 2
    account_options_level: int = 2
    gap_through_factor: Decimal = Decimal(2)  # a stock stop is assumed to gap through to twice its distance
    concentration_fraction: Decimal = Decimal("0.5")  # one symbol never holds more than this share of max gross
    # the maintenance requirement a stock entry adds, as a share of its cost (risk/margin.py). 1.0 = no loan value,
    # the strictest case, until the owner confirms Alpaca's house rates (docs/alpaca-facts.md, "Unverified")
    stock_maintenance_rate: Decimal = Decimal(1)
    max_quote_age_stock_s: float = 2.0
    max_quote_age_option_s: float = 5.0
    future_tolerance_s: float = 1.0  # a quote stamped later than now plus this is refused (#725)
    max_spread_stock_pct: Decimal = Decimal("0.5")
    max_spread_option_pct: Decimal = Decimal(15)
    collar_stock_pct: Decimal = Decimal("1.0")  # fat-finger: a limit this far from the NBBO mid is refused
    collar_option_pct: Decimal = Decimal(10)
    max_orders_per_minute: int = 30
    # Execution stops (risk/latches.py STANDING): faults that latch every engine until the owner clears them.
    unprotected_polls_latch: int = 2  # fresh polls in a row an open trade, with no exit under way, had no resting stop
    stop_slip_r: Decimal = Decimal("0.5")  # a stop fill this far past its stop, in R (entry less stop) ...
    stop_slip_min_usd: Decimal = Decimal("0.10")  # ... or this much a share (options: a share of the contract), if more
    stop_slips_latch: int = 2  # ... this many times since the owner last cleared the latch
    # The standing stops of risk/standing.py: each trips a standing latch of its own.
    engine_silent_s: float = 600.0  # an engine with a trade held sent no heartbeat for this long, in session
    exit_not_flat_s: float = 300.0  # an engine's exit of a whole trade, first asked this long ago, has not made it flat
    first_stop_s: float = 60.0  # F7: a fill with no stop the broker has shown within this long is closed (broker times)
    exit_order_backstop_per_minute: int = 120  # exits are never capped by the entry rate, only by this backstop
    opening_minute: dt.timedelta = dt.timedelta(minutes=1)
    flat_before_close: dt.timedelta = dt.timedelta(minutes=10)
    # expiry day (H8, E9): measured back from the session's close, so a 13:00 half day moves them too.
    # A 16:00 close gives 14:30 no openings, 14:45 flat, 14:55 do-not-exercise (Alpaca asks for DNE before 15:00).
    option_no_open_before_close: dt.timedelta = dt.timedelta(minutes=90)
    option_flat_before_close: dt.timedelta = dt.timedelta(minutes=75)
    option_dne_before_close: dt.timedelta = dt.timedelta(minutes=65)
    heartbeat_max_s: float = 30.0
    stock_stop_limit: bool = False  # stocks protect with a plain stop unless the owner's config enables stop-limits
    correlated_loss_usd: Decimal = Decimal(50)  # E23: two engines each down more than this on one day: both off

    def max_quote_age_s(self, option: bool) -> float:
        return self.max_quote_age_option_s if option else self.max_quote_age_stock_s

    def max_spread_pct(self, option: bool) -> Decimal:
        return self.max_spread_option_pct if option else self.max_spread_stock_pct

    def collar_pct(self, option: bool) -> Decimal:
        return self.collar_option_pct if option else self.collar_stock_pct
