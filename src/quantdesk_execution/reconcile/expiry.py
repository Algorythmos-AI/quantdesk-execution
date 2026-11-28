"""Expiry-day rules for options (H8), New York time, on the contract's last trading day (core calendar):

  * no openings after 15:00 (the guard: EXPIRY_NO_OPENINGS);
  * flat by 15:10: every option position expiring today is flattened by the 15:10 check;
  * do-not-exercise on anything still held at the 15:12 sweep. An exercise or assignment (a non-trade activity,
    not a stream event) shows up as an unknown stock position at the next poll, which pages and disarms.

The broker's own cut-off for new opening orders on same-day contracts is 15:15 ET (15:30 for broad-based ETFs), and its
FAQ asks for DNE instructions before 15:00 ET; our 15:00 opening cut-off is inside both, and the 15:12 DNE sweep is a
backstop after the 15:10 flatten (docs/alpaca-facts.md records the conflict).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from quantdesk_core.clock import Calendar, et, is_expiry_day, occ_expiry

from quantdesk_execution.types import AssetClass, Position


def expiring_today(positions: Iterable[Position], today: dt.date, cal: Calendar) -> list[Position]:
    out = []
    for p in positions:
        if p.asset_class is AssetClass.OPTION and p.qty > 0 and is_expiry_day(occ_expiry(p.symbol), today, cal):
            out.append(p)
    return out


def past(now: dt.datetime, hhmm: str) -> bool:
    ny = now.astimezone(et(now.date(), "00:00").tzinfo)
    return ny >= et(ny.date(), hhmm)
