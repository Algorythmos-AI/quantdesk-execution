"""Which orders in the broker's own list are ours, and whose (FF-1).

A sell or a stop goes out even when the disk takes neither the journal's `sent` row nor the trade's file (an exit is
never held for the disk). A process that ends then leaves an order no record names. What is left of it is at the
broker: the order itself, under the client order id this gateway made, which says the trade and the kind of the leg.

These helpers only read the list they are given: they call nobody, keep nothing and decide nothing about what is
sent. An order is a trade's own when all three hold:

  * its client order id is one of ours and names that trade;
  * it is for the trade's own contract;
  * its side is the one its kind has: an entry buys, a stop, an exit and a flatten sell.

A position is never evidence: lots in the account say nothing about which order bought or sold them.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Container, Iterable, Mapping
from typing import cast

from quantdesk_execution.outbox.store import _cid_parts
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, OrderType

_FIRST = dt.datetime.min.replace(tzinfo=dt.UTC)


def own_orders(orders: Iterable[BrokerOrder], contracts: Mapping[str, str]) -> list[tuple[str, str, BrokerOrder]]:
    """(trade id, kind, order) for every order that is one of the trades' own, oldest first. `contracts`: the
    contract of each trade that counts, by trade id."""
    out = []
    for o in orders:
        try:
            trade_id, kind = _cid_parts(o.client_order_id)
        except ValueError:
            continue  # not an id of ours: the broker's (an OTO leg), or somebody else's
        if contracts.get(trade_id) == o.symbol and o.side == ("buy" if kind == "entry" else "sell"):
            out.append((trade_id, kind, o))
    return sorted(out, key=lambda x: x[2].submitted_at or _FIRST)


def lost_orders(
    orders: Iterable[BrokerOrder], contracts: Mapping[str, str], known: Container[str]
) -> list[tuple[str, str, BrokerOrder]]:
    """`own_orders`, less those whose client order id is `known` (the outbox has the leg)."""
    return [x for x in own_orders(orders, contracts) if x[2].client_order_id not in known]


def request_of(o: BrokerOrder, asset_class: AssetClass) -> OrderRequest:
    """The request that made the broker's order `o`, as far as the order says it: its own terms, so that
    `same_terms` holds for every later answer about it."""
    return OrderRequest(
        client_order_id=o.client_order_id,
        symbol=o.symbol,
        side=o.side,
        qty=o.qty,
        type=cast("OrderType", o.type),
        tif="gtc" if o.tif == "gtc" else "day",
        asset_class=asset_class,
        limit_price=o.limit_price,
        stop_price=o.stop_price,
    )
