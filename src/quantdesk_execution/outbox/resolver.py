"""Settling legs whose outcome is unknown (audit C1).

A send that timed out may or may not have reached the broker, and a new order can be missing from the broker's
lookups for a moment after it was accepted. So:

  1. lookup by client order id. Found: the broker's view is applied (any status counts; terms compared, H3).
  2. 404: the leg becomes PENDING_UNRESOLVED. It is never "absent" on one 404, and nothing else is sent for its
     intent while it is unresolved (the guard refuses with OUTCOME_UNKNOWN).
  3. every later pass: lookup again, then search the order history (`status=all`, `after` = sent time minus a margin,
     paged) for any order whose client id starts with the intent id. The stream may settle it first.
  4. only after WINDOW and at least MIN_LOOKUPS lookups that all said 404 does the leg become ABSENT. A protective
     stop's leg has the shorter PROTECT_WINDOW: while it is unresolved no other stop is sent for its trade, and a
     filled position must not wait 120 s for one (the 60-s rule). A second stop is sized against the other resting
     sells the gateway sees, and the broker is assumed to refuse a sell beyond the position's `qty_available` (the
     account is long-only; docs/alpaca-facts.md 13 has the field, not the refusal). A stop settled ABSENT that the
     broker reports later is the trade's stop again (`OMS._protect`, STOP_FOUND_LATE).

ABSENT is not the end. If the broker later reports the order (a late fill on the stream, in the history, or in the
open-orders list at reconcile), the evidence is applied to the same leg and booked once (`Outbox.evidence` is
idempotent), and the trade it belongs to is protected like any other fill.
"""

from __future__ import annotations

import datetime as dt
from typing import Final

from quantdesk_execution.broker.base import Broker, BrokerRejected, TransportError
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.store import Leg, Outbox

WINDOW: Final = dt.timedelta(seconds=120)
PROTECT_WINDOW: Final = dt.timedelta(seconds=20)  # passes at about 0, 2, 6, 14 and 30 s: ABSENT at about 30 s
MIN_LOOKUPS: Final = 3
HISTORY_MARGIN: Final = dt.timedelta(seconds=60)
_EPOCH: Final = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
LATE_WATCH: Final = dt.timedelta(hours=8)  # ABSENT legs are still searched for this long (a session)
HISTORY_RETRY: Final = dt.timedelta(seconds=10)  # a history that could not be read is asked for again this often
MAX_PER_MIN: Final = 5  # lookups of unresolved or ABSENT legs, across all of them (E3)
LOST_FIRST: Final = 3  # of those, kept from ABSENT legs while a stop or a sell is unresolved (it needs MIN_LOOKUPS)


class Resolver:
    def __init__(self, broker: Broker, outbox: Outbox) -> None:
        self.b, self.ob = broker, outbox
        self._next: dict[str, dt.datetime] = {}
        self._failed: dict[str, int] = {}  # lookups in a row that got no answer (a 429, a timeout), per leg
        self._recent: list[dt.datetime] = []
        self._back = dt.timedelta(0)  # how far the clock has been set back since this process started
        self._last: dt.datetime | None = None
        self._asked: dict[str, dt.datetime] = {}  # steady: its first lookup by this process
        self._pended: dict[str, dt.datetime] = {}  # steady: its first 404
        self._ahead: set[str] = set()  # sent, by its own record, later than the clock said when it was looked up
        self._unread: dict[str, tuple[int, dt.datetime]] = {}  # history looks that failed in a row, and the next one
        self._untold: set[str] = set()  # the history shows it and does not say what filled: there, so never ABSENT

    def steady(self) -> dt.datetime:
        """The clock, except that it never goes back: set back, it goes on from where it was. What is waited out here is
        measured with it, so a clock set back an hour does not hold a lost stop for an hour."""
        now = self.ob.now()
        if self._last is not None and now + self._back < self._last:
            self._back = self._last - now
        self._last = now + self._back
        return self._last

    def _waited(self, since: dt.datetime, seen: dt.datetime | None) -> dt.timedelta:
        """How long ago `since` was: by the record, or by what this process saw pass, whichever is longer. Both count
        time that really went by, unless the clock was set forward."""
        by_record = self.ob.now() - since
        return by_record if seen is None else max(by_record, self.steady() - seen)

    def _looked(self, leg: Leg) -> None:
        """The first lookup that did not show the order: what this process saw pass is counted from here."""
        self._asked.setdefault(leg.cid, self.steady())
        if leg.sent_at > self.ob.now():
            self._ahead.add(leg.cid)

    def resolve(self, leg: Leg) -> S:
        """One pass on one leg. Raises nothing for a transport failure: the leg stays as it is for the next pass."""
        try:
            o = self.b.get_by_client_id(leg.cid, priority=leg.kind != "entry")
        except (TransportError, BrokerRejected):  # a read the broker refuses says nothing about the order either
            self._looked(leg)
            self._failed[leg.cid] = self._failed.get(leg.cid, 0) + 1  # counted in the back-off (`_booked`)
            return leg.state
        self._failed.pop(leg.cid, None)
        if o is not None:
            if o.client_order_id != leg.cid or not leg.request.same_terms(o):
                return leg.state  # a different order under our id is not evidence; reconcile pages it (H3)
            self.ob.evidence(leg.cid, o, "LOOKUP")
            return leg.state
        self._looked(leg)
        leg.lookups += 1
        if leg.state in (S.SENT, S.UNKNOWN):
            if leg.state is S.SENT:
                self.ob.unknown(leg)
            self.ob.pending(leg)
        self._pended.setdefault(leg.cid, self.steady())
        if self._search_history(leg) or leg.cid in self._untold:
            return leg.state
        since = leg.pending_since or leg.sent_at
        window = PROTECT_WINDOW if leg.kind == "protect" else WINDOW
        if (
            leg.state is S.PENDING_UNRESOLVED
            and self._waited(since, self._pended[leg.cid]) >= window
            and leg.lookups >= MIN_LOOKUPS
        ):
            self.ob.absent(leg)
        return leg.state

    def overdue(self, leg: Leg) -> bool:
        """Its lookups get no answer, though it has had its tries, and its window has passed since the send."""
        window = PROTECT_WINDOW if leg.kind == "protect" else WINDOW
        failed = self._failed.get(leg.cid, 0)
        tried = failed > 0 and leg.lookups + failed >= MIN_LOOKUPS
        return (
            leg.unresolved
            and not leg.broker_id
            and tried
            and self._waited(leg.sent_at, self._asked.get(leg.cid)) >= window
        )

    def never_arrived(self, leg: Leg) -> None:
        """The caller's own views show that the broker never had it: ABSENT, unless the order history has it. A history
        that could not be read is not one without the order: the leg stays as it is and the history is asked for again
        (`unread`). No lookup by its id was answered, so nothing else speaks for it."""
        tries, again = self._unread.get(leg.cid, (0, self.steady()))
        if self.steady() < again:
            return
        found = self._search_history(leg)
        if found is None:
            self._unread[leg.cid] = (tries + 1, self.steady() + HISTORY_RETRY)
            return
        self._unread.pop(leg.cid, None)
        if found:
            return
        if leg.state is S.SENT:
            self.ob.unknown(leg)
        self.ob.pending(leg)
        self.ob.absent(leg)

    def unread(self, leg: Leg) -> int:
        """How many looks in the order history failed in a row since it was asked about this leg (`never_arrived`)."""
        return self._unread.get(leg.cid, (0, None))[0]

    def unanswered(self, leg: Leg) -> int:
        """How many lookups of it by our own id in a row got no answer."""
        return self._failed.get(leg.cid, 0)

    def history_from(self, leg: Leg) -> dt.datetime:
        """Where in the broker's order list to look for it from. A send recorded ahead of the clock was really made
        earlier, nobody knows when: then the whole session's orders."""
        return self.ob.now() - LATE_WATCH if leg.cid in self._ahead else leg.sent_at - HISTORY_MARGIN

    def _search_history(self, leg: Leg) -> bool | None:
        """True: it is there, and applied. False: it is not. None: the history could not be read, or its row does not
        say what filled (LO-22)."""
        try:
            found = self.b.orders_since(self.history_from(leg))
        except (TransportError, BrokerRejected):
            return None
        self._untold.discard(leg.cid)
        for o in found:
            if o.client_order_id == leg.cid and leg.request.same_terms(o):
                if o.says_filled:
                    self._untold.discard(leg.cid)
                    self.ob.evidence(leg.cid, o, "HISTORY")
                    return True
                self._untold.add(leg.cid)
        return None if leg.cid in self._untold else False

    def due(self, leg: Leg) -> bool:
        """Lookups back off per leg (2, 4, 8 ... s, at most one a minute; ABSENT legs once a minute) and are capped
        at MAX_PER_MIN across all legs (E3): a leg that is not due waits for a later poll. An unresolved stop is never
        held by the cap (A2): its own back-off bounds it, and ABSENT legs watched for late fills must not push its
        PROTECT_WINDOW past the 60-s rule; its lookups still count toward the cap for the others. Only while its
        last lookup got an answer: one that got none (a 429 and its cool-down, a timeout) waits under the cap like
        any other, with a back-off that grows with each such failure."""
        now = self.steady()
        nxt = self._next.get(leg.cid)
        if nxt is not None and now < nxt:
            return False
        if leg.kind == "protect" and leg.unresolved and not self._failed.get(leg.cid):
            return True
        self._recent = [t for t in self._recent if now - t < dt.timedelta(minutes=1)]
        cap = MAX_PER_MIN - LOST_FIRST if leg.state is S.ABSENT and self._reducing_unresolved() else MAX_PER_MIN
        return len(self._recent) < cap

    def _reducing_unresolved(self) -> bool:
        return any(x.unresolved and x.kind != "entry" for x in self.ob.legs.values())

    def _rank(self, leg: Leg) -> tuple[int, dt.datetime]:
        """An unresolved stop or sell first, then an unresolved entry, then the ABSENT legs that are only watched, the one
        due longest first (they take turns when there is not room for all)."""
        if leg.unresolved:
            return (0 if leg.kind != "entry" else 1), _EPOCH
        return 2, self._next.get(leg.cid, _EPOCH)

    def _booked(self, leg: Leg) -> None:
        now = self.steady()
        self._recent.append(now)
        # the exponent is capped too: after 1024 failures the power itself would raise, and end the whole poll
        tries = leg.lookups + self._failed.get(leg.cid, 0)
        step = 60.0 if leg.state is S.ABSENT else min(2.0 ** min(max(tries, 1), 6), 60.0)
        self._next[leg.cid] = now + dt.timedelta(seconds=step)

    def sweep(self) -> list[Leg]:
        """Resolve the unresolved legs that are due, and look again for ABSENT legs still inside LATE_WATCH. A lookup
        that gets no answer can take its whole timeout, inside the poll: after the first in a sweep, a leg whose own
        last lookup got none waits for a later one (LO-3). Its back-off puts it behind the others then."""
        now = self.ob.now()
        out = []
        spent = False
        for leg in sorted(self.ob.legs.values(), key=self._rank):
            if (leg.unresolved or (leg.state is S.ABSENT and now - leg.sent_at < LATE_WATCH)) and self.due(leg):
                failed = self._failed.get(leg.cid, 0)
                if spent and failed:
                    continue
                self.resolve(leg)
                spent = spent or self._failed.get(leg.cid, 0) > failed
                self._booked(leg)
                out.append(leg)
        return out

    def wake(self) -> None:
        """After the stream reconnects: every leg is due again (events sent meanwhile are not replayed)."""
        self._next.clear()
