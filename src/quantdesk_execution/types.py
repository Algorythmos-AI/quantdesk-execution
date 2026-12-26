"""Broker-neutral types. Everything above the adapter uses these, never a broker SDK type or raw JSON.

Money and prices are `Decimal`; quantities are whole shares or contracts (`int`). A broker status is kept exactly as the
broker gave it (`status: str`, audit M2); what it means is decided in `broker.statuses`, in one place.
"""

from __future__ import annotations

import datetime as dt
import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

Side = Literal["buy", "sell"]
OrderType = Literal["market", "limit", "stop", "stop_limit"]
Tif = Literal["day", "gtc"]
OPTION_MULTIPLIER = 100


class AssetClass(enum.StrEnum):
    STOCK = "stock"
    OPTION = "option"


@dataclass(frozen=True)
class BrokerOrder:
    """One order as the broker reports it."""

    id: str
    client_order_id: str
    symbol: str
    side: Side
    qty: int
    filled_qty: int
    type: str
    limit_price: Decimal | None
    stop_price: Decimal | None
    tif: str
    status: str  # exactly as given (M2)
    order_class: str = ""
    filled_avg_price: Decimal | None = None
    group_id: str | None = None  # shared by an OTO parent and its stop leg
    group_role: str | None = None  # entry | stop_loss | take_profit
    legs: tuple[BrokerOrder, ...] = ()
    submitted_at: dt.datetime | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    says_filled: bool = field(default=True, compare=False, repr=False)  # False: `filled_qty` is no answer (LO-22)

    @property
    def remaining(self) -> int:
        return max(self.qty - self.filled_qty, 0)


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: int  # signed: a short is negative (and must never happen here)
    qty_available: int  # shares not tied up in open orders (the broker's own figure)
    avg_entry_price: Decimal
    asset_class: AssetClass
    current_price: Decimal | None = None  # the broker's mark: the price of last resort for a collared close (E6)
    broker_qty: Decimal | None = None  # the broker's own figure, with its fraction (`qty` is whole)

    @property
    def is_held(self) -> bool:
        """Something is held: any quantity but zero, a short and a fraction of a share included."""
        return self.qty != 0 or bool(self.broker_qty)


@dataclass(frozen=True)
class Account:
    account_number: str
    equity: Decimal
    last_equity: Decimal  # equity at the previous session's close (16:00 ET)
    buying_power: Decimal
    options_buying_power: Decimal
    trading_blocked: bool
    account_blocked: bool
    status: str
    # the intraday-margin check (risk/margin.py). None when the broker did not send it: the check then fails closed.
    regt_buying_power: Decimal | None = None
    maintenance_margin: Decimal | None = None
    last_maintenance_margin: Decimal | None = None  # the previous trading day's maintenance requirement
    # F5: facts the account must keep (Alpaca's names). None when the broker did not send them as the right type:
    # the arming and entry checks then fail closed (risk/guard.py `account_fact_codes`).
    multiplier: str | None = None  # Alpaca sends a string: "1" is a cash-like 1x account
    shorting_enabled: bool | None = None
    options_approved_level: int | None = None
    options_trading_level: int | None = None

    @property
    def tradable(self) -> bool:
        return self.status == "ACTIVE" and not self.trading_blocked and not self.account_blocked


@dataclass(frozen=True)
class BrokerClock:
    timestamp: dt.datetime
    is_open: bool
    next_open: dt.datetime
    next_close: dt.datetime


@dataclass(frozen=True)
class Fill:
    """One FILL activity (end-of-day reconciliation), or one fill event from the stream."""

    order_id: str
    symbol: str
    side: str
    qty: int
    price: Decimal
    at: dt.datetime
    activity_id: str = ""


@dataclass(frozen=True)
class StopLoss:
    stop_price: Decimal
    limit_price: Decimal | None = None


@dataclass(frozen=True)
class OrderRequest:
    """What the gateway asks the broker for. `stop_loss` makes it an OTO (stocks only: options have no OTO)."""

    client_order_id: str
    symbol: str
    side: Side
    qty: int
    type: OrderType
    tif: Tif
    asset_class: AssetClass
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    stop_loss: StopLoss | None = None

    def __post_init__(self) -> None:
        if self.qty < 1:
            raise ValueError("qty must be positive")
        need_limit = self.type in ("limit", "stop_limit")
        need_stop = self.type in ("stop", "stop_limit")
        if need_limit != (self.limit_price is not None) or need_stop != (self.stop_price is not None):
            raise ValueError("prices do not match the order type")
        if self.stop_loss is not None and self.asset_class is not AssetClass.STOCK:
            raise ValueError("options have no OTO or bracket orders")

    @property
    def position_intent(self) -> str | None:
        """What an option order says it does (Alpaca's `position_intent`): the desk holds long options only, so every
        option sell closes a long (`sell_to_close`) and every option buy opens one (`buy_to_open`). Stock orders
        carry none. The one rule: the broker body (`alpaca.order_body`) and the journal's `sent` record both use it."""
        if self.asset_class is not AssetClass.OPTION:
            return None
        return "sell_to_close" if self.side == "sell" else "buy_to_open"

    def same_terms(self, o: BrokerOrder) -> bool:
        """Does the broker's order `o` match this request? (H3: a found order is compared on its terms.)"""
        return (
            o.client_order_id == self.client_order_id
            and o.symbol == self.symbol
            and o.side == self.side
            and o.qty == self.qty
            and o.type == self.type
            and o.limit_price == self.limit_price
            and o.stop_price == self.stop_price
        )


@dataclass(frozen=True)
class Quote:
    """An NBBO quote from quantdesk-market-data. `feed` must be sip (stocks) or opra (options): #718/#720."""

    symbol: str
    bid: Decimal
    ask: Decimal
    ts: dt.datetime
    feed: str
    halted: bool = False
    usable: bool = True  # market-data's own "fit to enter on" flag; anything else refuses an entry
    halt_state: str = "trading"  # trading | halted | unknown (market-data's word; `halted` is any but trading)
    last_trade: Decimal | None = None  # the last print, when market-data gives one (E13 needs a trade, not a bid)

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / 2
