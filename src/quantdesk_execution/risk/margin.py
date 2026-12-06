"""The intraday-margin check (plan section 4: "orders that would create an intraday-margin deficit are refused before
they are sent").

FINRA's Intraday Margin Rule (it replaced the PDT rule; docs/alpaca-facts.md fact 21) watches a running maintenance
margin excess, `equity - maintenance_margin`, through the day. A purchase lowers it; the peak deficiency after such a
transaction is an Intraday Margin Deficit and earns a margin call. The gateway never lets an entry make that number
negative, using the account read fresh for this order (C6):

    unreadable  `maintenance_margin` or `last_maintenance_margin` missing, or a field negative  -> MARGIN_UNREADABLE
                (fail closed). A missing `buying_power` / `options_buying_power` parses to 0 and is refused earlier,
                by sizing, as SIZE_ZERO.
    deficit     -> MARGIN_DEFICIT when any of:
                * the excess is already below zero;
                * equity is below `last_maintenance_margin` (CONSERVATIVE AND UNVERIFIED: Alpaca defines the deficit
                  on the running excess, not on the previous close's requirement; since that figure is fixed for the
                  day, this refuses every entry for the whole session after an overnight loss. Kept until Alpaca
                  support confirms or rejects it: docs/alpaca-facts.md, "Unverified");
                * the order's added requirement, plus what the account's working, unfilled entries (every engine)
                  will add when they fill, would take the excess below zero;
                * the order's cost plus the working entries' cost is more than its buying power (options:
                  `options_buying_power`; stocks: `buying_power`). Whether Alpaca already nets open orders out of
                  the buying-power fields is unverified; if it does, this counts them twice, which is the safe side.

The requirement an entry adds assumes the strictest case (docs/alpaca-facts.md, "Unverified"): a long option has no
loan value, so its whole premium; a stock `Limits.stock_maintenance_rate` of its cost (1.0 until the owner confirms the
house rates). The de minimis allowance is ignored. Only entries are checked: an exit, stop or flatten reduces risk and
is never refused by this (#712).
"""

from __future__ import annotations

from decimal import Decimal

from quantdesk_execution.types import Account


def margin_codes(
    acct: Account,
    option: bool,
    cost: Decimal,
    stock_maintenance_rate: Decimal,
    reserved_requirement: Decimal = Decimal(0),
    reserved_cost: Decimal = Decimal(0),
) -> list[str]:
    """`reserved_requirement` and `reserved_cost`: what the account's working, unfilled entries will add to the
    maintenance requirement and take from buying power when they fill (the account fields move only on fills)."""
    bp = acct.options_buying_power if option else acct.buying_power
    mm, last = acct.maintenance_margin, acct.last_maintenance_margin
    if mm is None or last is None or mm < 0 or last < 0 or bp < 0:
        return ["MARGIN_UNREADABLE"]
    excess = acct.equity - mm - reserved_requirement
    added = cost if option else cost * stock_maintenance_rate
    if excess < 0 or acct.equity < last or excess - added < 0 or cost + reserved_cost > bp:
        return ["MARGIN_DEFICIT"]
    return []
