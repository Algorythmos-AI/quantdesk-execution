"""Price increments (audit M3, E10). Alpaca refuses sub-penny prices: at most 2 decimals at or above $1.00 and 4 below
(docs/alpaca-facts.md). An option's grid depends on its class (D5):

    a Penny Program class (`penny`)   $0.01 under $3, $0.05 from $3
    any other class                   $0.05 under $3, $0.10 from $3

`penny` is True only when the broker's contract record said so (`ppind` read as exactly true, `Broker.option_penny`);
anything else (not read, not a bool, a failed read) is the coarse grid, which is valid on both classes. A stock ignores
it. A price the broker still refuses surfaces as a 4xx refusal, never as a guessed price.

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


def increment(price: Decimal, asset_class: AssetClass, penny: bool = False) -> Decimal:
    if asset_class is AssetClass.OPTION:
        # E10: the exchange grid is a penny or a nickel under $3 and a nickel or a dime from $3, by class. A contract
        # read as a Penny Program class gets the fine grid; every other one the coarser grid of each band, valid on both.
        if penny is True:
            return CENT if price < THREE else NICKEL
        return NICKEL if price < THREE else DIME
    return CENT if price >= ONE else SUB


def to_tick(price: Decimal, asset_class: AssetClass, direction: Direction, penny: bool = False) -> Decimal:
    """`price` on the broker's grid (an option's by its class, `penny`), moved `direction`. Raises ValueError for a
    price that is not positive, and for a direction that is neither "up" nor "down": a direction is never guessed."""
    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
        raise ValueError("a price must be a positive Decimal")
    if direction not in _ROUNDING:
        raise ValueError('a direction is "up" or "down"')
    inc = increment(price, asset_class, penny)
    q = (price / inc).to_integral_value(rounding=_ROUNDING[direction]) * inc
    q = q.quantize(SUB if inc == SUB else CENT)
    if q <= 0:
        q = inc
    if asset_class is AssetClass.STOCK and price >= ONE > q:  # rounding down across $1.00 changes the grid
        q = Decimal("0.9999")
    return q


def on_tick(price: Decimal, asset_class: AssetClass, penny: bool = False) -> bool:
    return price % increment(price, asset_class, penny) == 0
