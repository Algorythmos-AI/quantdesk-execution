"""F7: was a stop of the trade at the broker within the stated time of the fill?

Judged on the broker's own times, never on the times of the polls that saw them: the entry order's `filled_at` and a
stop order's `submitted_at`. A poll that learns of a fill late does not make a late stop timely, and a poll that
learns late of a stop the broker took in time does not make that stop late.

A stock's stop is the broker's own leg of the entry (OTO): it goes live with the complete fill, so it is in time.
What is judged is a standalone stop of this gateway: an option's, and a stock's after a partial fill (H1), whose time
runs from the moment the partial fill was first booked when the broker gives the order no fill time. A stop counts
once the broker has shown the order (an order that was refused, or a leg still `held`, is not one). A send whose
outcome is not known has shown nothing.
"""

from __future__ import annotations

import datetime as dt

from quantdesk_core.clock import ClockError, parse_ts

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import BrokerOrder

NOT_A_STOP = frozenset({"held", "rejected"})


def _filled_at(entry: BrokerOrder | None, t: Trade) -> dt.datetime | None:
    raw = entry.raw.get("filled_at") if entry is not None else None
    if isinstance(raw, str) and raw:
        try:
            return parse_ts(raw)
        except ClockError:
            pass
    return dt.datetime.fromisoformat(t.h1_started_at) if t.h1_started_at else None


def stop_in_time(oms: OMS, t: Trade, now: dt.datetime, limit_s: float) -> bool | None:
    """True: a stop of the trade was at the broker within `limit_s` of the fill. False: `limit_s` have passed since
    the fill and none was. None: it cannot be told yet (the time has not passed, a read failed, the trade has no
    entry of ours or no fill time): asked again at the next poll. Before the time has passed only orders this
    process already holds are read; once it has, each stop of the trade the broker gave an id is looked up.

    A stop the broker once gave an id and now does not know (a 404) may have been the one in time, so it proves
    nothing: with a stop of the trade's own resting now the trade is not judged late for it (True, so the lookup is
    not repeated at every poll). With none resting, no stop was shown in time."""
    entry = oms.s.ob.legs.get(t.entry_cid)
    if entry is None or not entry.broker_id:
        return None  # a delivery: no entry of ours
    if not t.option and not t.h1_started_at:
        return True
    try:
        filled = _filled_at(oms.s.view(entry.broker_id), t)
        if filled is None:
            return None
        due = (now - filled).total_seconds() >= limit_s
        legs = (oms.s.ob.legs.get(c) for c in t.protect_cids)
        ids = dict.fromkeys([*(x.broker_id for x in legs if x is not None and x.broker_id), t.stop_broker_id])
        lost = False
        for broker_id in ids:
            if not broker_id:
                continue
            o = oms.s._done.get(broker_id) or oms.s._open.get(broker_id) or (oms.s.view(broker_id) if due else None)
            lost = lost or (due and o is None)
            if o is None or o.submitted_at is None or o.status in NOT_A_STOP:
                continue
            if (o.submitted_at - filled).total_seconds() <= limit_s:
                return True
        cur = oms.s._open.get(t.stop_broker_id) if lost else None
        if cur is not None and statuses.is_resting_protection(cur):
            return True
    except TransportError as e:
        if isinstance(e.__cause__, BrokerRejected):
            raise e.__cause__ from None  # a read the broker refuses (`Sender.read_id`): not judged, and told
        return None
    return False if due else None


def found_in_time(oms: OMS, t: Trade, limit_s: float) -> bool:
    """What takes the mark of a late first stop back: the trade's own stop is shown resting for every lot held, and the
    broker's own two times, the buy's `filled_at` and the stop's `submitted_at`, say that it was there within `limit_s`.
    A time that is missing or cannot be read, or a stop dated before its fill, says nothing: the mark stays. So it does
    while the stop's cancel is asked or a sell of the trade has no proven end, one settled absent included."""
    entry, cur = oms.s.ob.legs.get(t.entry_cid), oms.s._open.get(t.stop_broker_id)
    if entry is None or not entry.broker_id or cur is None or cur.submitted_at is None:
        return False
    if not statuses.is_resting_protection(cur) or cur.remaining < t.held:
        return False
    sells = (oms.s.ob.legs.get(c) for c in t.exit_cids)
    if cur.id in oms.s.cancel_asked or any(x is None or not x.terminal for x in sells):
        return False
    try:
        buy = oms.s.view(entry.broker_id)
        filled = parse_ts(str(buy.raw.get("filled_at"))) if buy is not None else None
    except (ClockError, TransportError):
        return False
    return filled is not None and 0 <= (cur.submitted_at - filled).total_seconds() <= limit_s
