"""What each broker order status means here (audit M2). Statuses are stored as the broker gives them; only this
module interprets them, and the sets below cover the Trading API's OrderStatus enum exactly (docs/alpaca-facts.md).

  TERMINAL     no further updates: filled, canceled, expired, rejected, replaced
  DORMANT      done for today, may wake on the next session (a GTC order): done_for_day, calculated
  WORKING      everything else in the enum, `held` (an OTO leg waiting for its parent) included

A status outside the enum is UNKNOWN. It is treated as working (it may still fill), never as terminal, and the caller
pages: a cancel is never "confirmed" by a word we do not know.

A protective stop counts as resting only in RESTING: an OTO leg that is `held` is NOT protection (it activates only
when the parent is completely filled), and neither is one being cancelled or replaced.
"""

from __future__ import annotations

import enum
from typing import Final

from quantdesk_execution.types import BrokerOrder

ALL: Final = frozenset(
    {
        "new",
        "partially_filled",
        "filled",
        "done_for_day",
        "canceled",
        "expired",
        "replaced",
        "pending_cancel",
        "pending_replace",
        "accepted",
        "pending_new",
        "accepted_for_bidding",
        "pending_review",
        "stopped",
        "rejected",
        "suspended",
        "calculated",
        "held",
    }
)
TERMINAL: Final = frozenset({"filled", "canceled", "expired", "rejected", "replaced"})
DORMANT: Final = frozenset({"done_for_day", "calculated"})
WORKING: Final = ALL - TERMINAL - DORMANT
RESTING: Final = frozenset({"new", "accepted", "pending_new", "accepted_for_bidding", "partially_filled"})
UNFILLED_END: Final = frozenset({"canceled", "expired", "rejected", "replaced"})


class Kind(enum.StrEnum):
    TERMINAL = "terminal"
    DORMANT = "dormant"
    WORKING = "working"
    UNKNOWN = "unknown"


def kind(status: str) -> Kind:
    if status in TERMINAL:
        return Kind.TERMINAL
    if status in DORMANT:
        return Kind.DORMANT
    if status in WORKING:
        return Kind.WORKING
    return Kind.UNKNOWN


def is_terminal(status: str) -> bool:
    """Only a known terminal status is terminal. Unknown is not (it may still fill)."""
    return status in TERMINAL


def can_fill(status: str) -> bool:
    """True unless the status is known terminal or dormant. Unknown statuses can fill."""
    return kind(status) in (Kind.WORKING, Kind.UNKNOWN)


def is_resting_protection(o: BrokerOrder) -> bool:
    """A sell stop that is live at the broker now. `held` (an OTO leg before the parent fills) is not."""
    return o.side == "sell" and o.type in ("stop", "stop_limit") and o.status in RESTING and o.remaining > 0
