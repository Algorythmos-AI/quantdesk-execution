"""Stocks (C3, H1).

* An entry is a limit or stop-limit buy sent as an OTO with a `stop_loss` leg, so the moment it is COMPLETELY filled
  the stop is live at the broker, whatever happens to this process.
* The leg is inactive (`held`) until the parent is completely filled (docs/alpaca-facts.md). So on a PARTIAL fill
  the shares bought are not protected. The H1 sequence then runs: cancel the parent (which cancels its held leg),
  wait until the broker confirms the cancel, and only then rest a standalone stop for the filled quantity. The stop
  is not sent while the parent buy may still be working: a sell stop against our own working buy is refused by the
  broker's wash-trade rule (403). The sequence is bounded by `h1_timer_s`; when it runs out without a resting
  stop, the filled shares are closed with a collared limit and the owner is paged.
* The OTO leg carries a broker-generated client order id. It is linked to its parent by `group_id`, never by id
  prefix, so reconcile never mistakes it for someone else's order.
"""

from __future__ import annotations

from decimal import Decimal

from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, OrderType, StopLoss, Tif


def entry_request(
    cid: str,
    symbol: str,
    qty: int,
    order_type: str,
    limit: Decimal,
    trigger: Decimal | None,
    stop: Decimal,
    stop_limit: Decimal | None,
    tif: str,
) -> OrderRequest:
    t: OrderType = "stop_limit" if order_type == "stop_limit" else "limit"
    return OrderRequest(
        client_order_id=cid,
        symbol=symbol,
        side="buy",
        qty=qty,
        type=t,
        tif=_tif(tif),
        asset_class=AssetClass.STOCK,
        limit_price=to_tick(limit, AssetClass.STOCK, "down"),
        stop_price=to_tick(trigger, AssetClass.STOCK, "down") if t == "stop_limit" and trigger is not None else None,
        stop_loss=StopLoss(
            to_tick(stop, AssetClass.STOCK, "up"),
            None if stop_limit is None else to_tick(stop_limit, AssetClass.STOCK, "down"),  # E19: room to fill
        ),
    )


def _tif(x: str) -> Tif:
    return "gtc" if x == "gtc" else "day"


def stop_leg(parent: BrokerOrder) -> BrokerOrder | None:
    """The stop-loss leg of an OTO parent read with its legs nested."""
    for leg in parent.legs:
        if leg.group_role == "stop_loss" or (leg.side == "sell" and leg.type in ("stop", "stop_limit")):
            return leg
    return None
