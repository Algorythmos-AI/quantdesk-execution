"""Builders for the protective and closing orders of both asset classes, on the tick grid, in the safe direction.

Options have no OTO, bracket or OCO orders; a single-leg `stop` or `stop_limit` sell rests after the fill
(docs/alpaca-facts.md). Stocks rest a GTC stop; options rest a DAY stop (intraday only, and the contract is flat
before the close every day).

An option's prices are on its class's grid: `penny` is the trade's own (read once at the entry and kept with the
trade, oms/trades.py), and the request carries it so the wire body rounds on the same grid (broker/ticks.py, E10).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.types import AssetClass, OrderRequest, Quote


def stop_request(
    cid: str, symbol: str, qty: int, ac: AssetClass, stop: Decimal, stop_limit: Decimal | None, *, penny: bool = False
) -> OrderRequest:
    st = to_tick(stop, ac, "up", penny)
    if stop_limit is None:
        return OrderRequest(
            cid, symbol, "sell", qty, "stop", "gtc" if ac is AssetClass.STOCK else "day", ac, stop_price=st, penny=penny
        )
    return OrderRequest(
        cid,
        symbol,
        "sell",
        qty,
        "stop_limit",
        "gtc" if ac is AssetClass.STOCK else "day",
        ac,
        limit_price=to_tick(stop_limit, ac, "down", penny),
        stop_price=st,
        penny=penny,
    )


# A defensive floor only: no caller prices a sell off a bid of zero or less (they refuse FLATTEN_NO_BID / EXIT_NO_BID)
MIN_SELL_PRICE = Decimal("0.01")


def collared_sell_price(q: Quote, collar_pct: Decimal, ac: AssetClass, *, penny: bool = False) -> Decimal:
    """A marketable sell limit: the bid less `collar_pct` percent, rounded down so it crosses. A bid of zero or less
    (no bid) gives the lowest limit on the grid so this never raises; callers refuse a no-bid sell before this (F2)."""
    if not q.bid.is_finite() or q.bid <= 0:
        return to_tick(MIN_SELL_PRICE, ac, "down", penny)
    return to_tick(q.bid * (1 - collar_pct / 100), ac, "down", penny)


def sell_request(
    cid: str,
    symbol: str,
    qty: int,
    ac: AssetClass,
    limit: Decimal | None,
    kind: Literal["limit", "market"] = "limit",
    *,
    penny: bool = False,
) -> OrderRequest:
    if kind == "market":
        return OrderRequest(cid, symbol, "sell", qty, "market", "day", ac, penny=penny)
    assert limit is not None
    return OrderRequest(
        cid, symbol, "sell", qty, "limit", "day", ac, limit_price=to_tick(limit, ac, "down", penny), penny=penny
    )
