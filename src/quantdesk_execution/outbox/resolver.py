"""Settling legs whose outcome is unknown (audit C1).

A send that timed out may or may not have reached the broker, and a new order can be missing from the broker's
lookups for a moment after it was accepted. So:

  1. lookup by client order id. Found: the broker's view is applied (any status counts; terms compared, H3).
  2. 404: the leg becomes PENDING_UNRESOLVED. It is never "absent" on one 404, and nothing else is sent for its
     intent while it is unresolved (the guard refuses with OUTCOME_UNKNOWN).
  3. every later pass: lookup again, then search the order history (`status=all`, `after` = sent time minus a margin,
     paged) for any order whose client id starts with the intent id. The stream may settle it first.
  4. only after WINDOW and at least MIN_LOOKUPS lookups that all said 404 does the leg become ABSENT.

ABSENT is not the end. If the broker later reports the order (a late fill on the stream, in the history, or in the
open-orders list at reconcile), the evidence is applied to the same leg and booked once (`Outbox.evidence` is
idempotent), and the trade it belongs to is protected like any other fill.
"""

from __future__ import annotations

import datetime as dt
from typing import Final

from quantdesk_execution.broker.base import Broker, TransportError
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.store import Leg, Outbox

WINDOW: Final = dt.timedelta(seconds=120)
MIN_LOOKUPS: Final = 3
HISTORY_MARGIN: Final = dt.timedelta(seconds=60)
LATE_WATCH: Final = dt.timedelta(hours=8)  # ABSENT legs are still searched for this long (a session)


class Resolver:
    def __init__(self, broker: Broker, outbox: Outbox) -> None:
        self.b, self.ob = broker, outbox

    def resolve(self, leg: Leg) -> S:
        """One pass on one leg. Raises nothing for a transport failure: the leg stays as it is for the next pass."""
        try:
            o = self.b.get_by_client_id(leg.cid)
        except TransportError:
            return leg.state
        if o is not None:
            if o.client_order_id != leg.cid or not leg.request.same_terms(o):
                return leg.state  # a different order under our id is not evidence; reconcile pages it (H3)
            self.ob.evidence(leg.cid, o, "LOOKUP")
            return leg.state
        leg.lookups += 1
        if leg.state in (S.SENT, S.UNKNOWN):
            if leg.state is S.SENT:
                self.ob.unknown(leg)
            self.ob.pending(leg)
        if self._search_history(leg):
            return leg.state
        since = leg.pending_since or leg.sent_at
        if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= WINDOW and leg.lookups >= MIN_LOOKUPS:
            self.ob.absent(leg)
        return leg.state

    def _search_history(self, leg: Leg) -> bool:
        try:
            found = self.b.orders_since(leg.sent_at - HISTORY_MARGIN)
        except TransportError:
            return False
        for o in found:
            if o.client_order_id == leg.cid and leg.request.same_terms(o):
                self.ob.evidence(leg.cid, o, "HISTORY")
                return True
        return False

    def sweep(self) -> list[Leg]:
        """Resolve every unresolved leg, and look once more for ABSENT legs still inside LATE_WATCH."""
        now = self.ob.now()
        out = []
        for leg in list(self.ob.legs.values()):
            if leg.unresolved or (leg.state is S.ABSENT and now - leg.sent_at < LATE_WATCH):
                self.resolve(leg)
                out.append(leg)
        return out
