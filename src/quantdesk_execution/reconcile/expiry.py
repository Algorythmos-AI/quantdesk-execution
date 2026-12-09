"""Expiry-day rules for options (H8), New York time, on the contract's last trading day (core calendar):

  * no openings after 14:30 (the guard: EXPIRY_NO_OPENINGS);
  * flat by 14:45: every option position expiring today is flattened from then on;
  * do-not-exercise at 14:55 on anything still held (the gateway itself, and the 14:55 job as a backstop).
On a half day each is measured back from the close the same way (13:00 close: 11:30, 11:45, 11:55). An exercise or assignment (a non-trade activity,
    not a stream event) shows up as an unknown stock position at the next poll, which pages and disarms.

The broker's own cut-off for new opening orders on same-day contracts is 15:15 ET (15:30 for broad-based ETFs), and its
FAQ asks for DNE instructions before 15:00 ET: every time here is inside both (docs/alpaca-facts.md).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable

from quantdesk_core.clock import et

from quantdesk_execution.types import AssetClass, Position


def expiring_today(positions: Iterable[Position], expires_today: Callable[[str], bool]) -> list[Position]:
    """The long option positions whose contract `expires_today` says expires today. The caller's answer decides what
    an expiry the calendar cannot place means (the gateway: today, unless it can show otherwise)."""
    out = []
    for p in positions:
        if p.asset_class is AssetClass.OPTION and p.qty > 0 and expires_today(p.symbol):
            out.append(p)
    return out


def past(now: dt.datetime, hhmm: str) -> bool:
    ny = now.astimezone(et(now.date(), "00:00").tzinfo)
    return ny >= et(ny.date(), hhmm)
