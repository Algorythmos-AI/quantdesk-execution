"""The intraday-margin check (plan section 4: "orders that would create an intraday-margin deficit are refused before
they are sent").

FINRA's Intraday Margin Rule (it replaced the PDT rule; docs/alpaca-facts.md fact 21) watches a running maintenance
margin excess, `equity - maintenance_margin`, through the day. A purchase lowers it; the peak deficiency after such a
transaction is an Intraday Margin Deficit and earns a margin call. The gateway never lets an entry make that number
negative, using the account read fresh for this order (C6):

    unreadable  any field the check needs is missing or negative           -> MARGIN_UNREADABLE (fail closed)
    deficit     the excess is already below zero, or equity is below the previous close's maintenance requirement,
                or the order's added requirement would take the excess below zero, or the order costs more than its
                buying power (options: `options_buying_power`; stocks: `buying_power`)   -> MARGIN_DEFICIT

The added requirement assumes the strictest case (docs/alpaca-facts.md, "Unverified"): a long option has no loan value,
so its whole premium; a stock `Limits.stock_maintenance_rate` of its cost (1.0 until the owner confirms the house
rates). The de minimis allowance is ignored. Only entries are checked: an exit, stop or flatten reduces risk and is
never refused by this (#712).
"""

from __future__ import annotations

from decimal import Decimal

from quantdesk_execution.types import Account


def margin_codes(acct: Account, option: bool, cost: Decimal, stock_maintenance_rate: Decimal) -> list[str]:
    bp = acct.options_buying_power if option else acct.buying_power
    mm, last = acct.maintenance_margin, acct.last_maintenance_margin
    if mm is None or last is None or mm < 0 or last < 0 or bp < 0:
        return ["MARGIN_UNREADABLE"]
    excess = acct.equity - mm
    added = cost if option else cost * stock_maintenance_rate
    if excess < 0 or acct.equity < last or excess - added < 0 or cost > bp:
        return ["MARGIN_DEFICIT"]
    return []
