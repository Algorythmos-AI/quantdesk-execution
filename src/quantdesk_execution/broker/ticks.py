"""Price increments (audit M3). Alpaca refuses sub-penny prices: at most 2 decimals at or above $1.00 and 4 below
(docs/alpaca-facts.md). Options are priced in cents here; the exchange's nickel classes are refused by the broker
and surface as a refusal, never as a guessed price.

Rounding always moves a price in the safe direction, which the caller names: a buy limit rounds down (never pay more
than asked), a sell limit rounds up (never sell for less than asked), and a protective sell stop rounds up (it
triggers no later than asked). A marketable exit limit names its own direction (it should cross, so it rounds to cross).
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Final, Literal

from quantdesk_execution.types import AssetClass

CENT: Final = Decimal("0.01")
NICKEL: Final = Decimal("0.05")
DIME: Final = Decimal("0.10")
THREE: Final = Decimal(3)
SUB: Final = Decimal("0.0001")
ONE: Final = Decimal(1)
Direction = Literal["up", "down"]
_ROUNDING: Final = {"up": ROUND_CEILING, "down": ROUND_FLOOR}


def increment(price: Decimal, asset_class: AssetClass) -> Decimal:
    if asset_class is AssetClass.OPTION:
        # E10: the exchange grid is a penny or a nickel under $3 and a nickel or a dime from $3, by class. With no
        # per-contract tick from the chain, the gateway uses the coarser grid of each band, valid on both.
        return NICKEL if price < THREE else DIME
    return CENT if price >= ONE else SUB


def to_tick(price: Decimal, asset_class: AssetClass, direction: Direction) -> Decimal:
    """`price` on the broker's grid, moved `direction`. Raises ValueError for a price that is not positive, and for
    a direction that is neither "up" nor "down": a direction is never guessed."""
    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
        raise ValueError("a price must be a positive Decimal")
    if direction not in _ROUNDING:
        raise ValueError('a direction is "up" or "down"')
    inc = increment(price, asset_class)
    q = (price / inc).to_integral_value(rounding=_ROUNDING[direction]) * inc
    q = q.quantize(SUB if inc == SUB else CENT)
    if q <= 0:
        q = inc
    if asset_class is AssetClass.STOCK and price >= ONE > q:  # rounding down across $1.00 changes the grid
        q = Decimal("0.9999")
    return q


def on_tick(price: Decimal, asset_class: AssetClass) -> bool:
    return price % increment(price, asset_class) == 0
