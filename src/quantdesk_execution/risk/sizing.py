"""Entry size (audit C6): the smallest of what every limit allows, from numbers read fresh at the moment of the order.

    budget      the engine's dollar budget from the owner's arming, less what the engine already has committed
    equity      account equity x `equity_fraction`
    buying      buying power (options: options buying power), read from the broker for this order
    loss        the per-trade loss limit (the owner's, and the engine's own if smaller) divided by the loss per unit,
                where a stock's loss per unit assumes the stop gaps through to `gap_through_factor` times its distance
                and an option's is its whole premium (a long option can lose everything paid)
    gross       the owner's max gross exposure, less current gross
    asked       the engine's own quantity

The result is a whole number of shares or contracts, possibly 0 (refused as SIZE_ZERO). There is no virtual book: the
production $600 account (and every figure it implied) is gone.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal


@dataclass(frozen=True)
class SizeInputs:
    asked: int
    price: Decimal  # the entry limit, per share (options: per share of the contract)
    stop: Decimal  # the protective stop, same units
    multiplier: int  # 1 for stocks, 100 for options
    option: bool
    budget_left: Decimal
    equity: Decimal
    equity_fraction: Decimal
    buying_power: Decimal
    per_trade_max_loss: Decimal
    gap_through_factor: Decimal
    gross_left: Decimal


@dataclass(frozen=True)
class Size:
    qty: int
    binding: str  # which limit decided it


def _floor(x: Decimal) -> int:
    if x <= 0:
        return 0
    return int(x.to_integral_value(rounding=ROUND_FLOOR))


def loss_per_unit(s: SizeInputs) -> Decimal:
    if s.option:
        return s.price * s.multiplier
    dist = s.price - s.stop
    return max(dist, Decimal(0)) * s.gap_through_factor * s.multiplier


def size(s: SizeInputs) -> Size:
    unit = s.price * s.multiplier
    if unit <= 0 or s.asked <= 0:
        return Size(0, "invalid")
    lpu = loss_per_unit(s)
    if lpu <= 0:
        return Size(0, "stop_not_below_entry")
    caps = {
        "asked": s.asked,
        "budget": _floor(s.budget_left / unit),
        "equity": _floor(s.equity * s.equity_fraction / unit),
        "buying_power": _floor(s.buying_power / unit),
        "loss": _floor(s.per_trade_max_loss / lpu),
        "gross": _floor(s.gross_left / unit),
    }
    binding = min(caps, key=lambda k: (caps[k], k))
    return Size(max(caps[binding], 0), binding)
