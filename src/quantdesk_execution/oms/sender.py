# Ported from trading-lab-research@96b66c09 src/wt/oms/manager.py (_submit, _confirm_terminal); changes: outbox first, lease before every send, 404 after timeout is pending, duplicates compared on terms.
"""The one path by which anything is sent to the broker.

For every send, in this order:
  1. the lease is checked (H2): a gateway that does not hold the account's lease, with the current fencing token,
     sends nothing;
  2. the leg is written to the outbox and fsynced (an entry is refused if that write fails: H4; an exit or a stop is
     still sent, because risk reduction is never blocked);
  3. the request is sent once;
  4. the answer is journalled. A timeout is resolved by id at once; a 404 there leaves the leg pending, never absent.

A confirmation of a cancel is a terminal status read back from the broker, never a lookup error and never a 404.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Protocol

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import Broker, BrokerRejected, DuplicateOrder, RateLimited, TransportError
from quantdesk_execution.outbox.journal import JournalError
from quantdesk_execution.outbox.resolver import Resolver
from quantdesk_execution.outbox.store import Leg, Outbox
from quantdesk_execution.types import BrokerOrder, OrderRequest


class LeaseCheck(Protocol):
    def assert_held(self) -> None: ...


class EntryJournalRefused(RuntimeError):
    code = "JOURNAL_FAILURE"


class Sender:
    def __init__(
        self,
        broker: Broker,
        outbox: Outbox,
        lease: LeaseCheck,
        *,
        page: Callable[[str], None],
        sleep: Callable[[float], None] = time.sleep,
        confirm_polls: int = 20,
        poll_s: float = 0.25,
    ) -> None:
        self.b, self.ob, self.lease, self.page, self.sleep = broker, outbox, lease, page, sleep
        self.resolver = Resolver(broker, outbox)
        self.confirm_polls, self.poll_s = confirm_polls, poll_s
        self.sent_times: list[float] = []
        self.gone: set[str] = set()  # broker ids read back terminal: never counted as resting again

    def send(self, kind: str, intent_id: str, engine: str, req: OrderRequest, *, entry: bool) -> Leg:
        self.lease.assert_held()  # raises: nothing is written or sent without the lease (H2)
        try:
            leg = self.ob.sent(kind, intent_id, engine, req, must_journal=entry)
        except JournalError as e:
            raise EntryJournalRefused("JOURNAL_FAILURE") from e
        self.sent_times.append(time.monotonic())
        try:
            o = self.b.place(req)
        except DuplicateOrder:
            self._duplicate(leg)
        except RateLimited:  # refused by the local budget before anything was sent
            self.ob.refused(leg, "BROKER_RATE_LIMITED")
        except BrokerRejected as e:
            # E21: a duplicate may come back under another code or wording; one lookup by id settles it
            try:
                found = self.b.get_by_client_id(leg.cid)
            except TransportError:
                found = None
            if found is not None and leg.request.same_terms(found):
                self.ob.evidence(leg.cid, found, "DUPLICATE")
            else:
                self.ob.refused(leg, f"BROKER_REJECTED_{e.status or 0}")
        except TransportError as e:
            leg.reason = str(e)[:32]  # "HTTP 429", "ReadTimeout", ...: why the outcome is unknown
            self.ob.unknown(leg)
            self.resolver.resolve(leg)
        else:
            if req.same_terms(o):
                self.ob.evidence(leg.cid, o, "ACK")
            else:  # an answer that is not our order is no answer: resolved by id like a timeout
                self.ob.unknown(leg)
                self.page("BROKER_ACK_TERMS_DIFFER")
        return leg

    def _duplicate(self, leg: Leg) -> None:
        """The client order id is taken. Only an order with exactly our terms is ours (H3)."""
        try:
            found = self.b.get_by_client_id(leg.cid)
        except TransportError:
            self.ob.unknown(leg)
            return
        if found is not None and leg.request.same_terms(found):
            self.ob.evidence(leg.cid, found, "DUPLICATE")
            return
        self.ob.refused(leg, "DUPLICATE_TERMS_DIFFER")
        self.page("DUPLICATE_TERMS_DIFFER")

    def orders_last_minute(self) -> int:
        cut = time.monotonic() - 60
        self.sent_times = [t for t in self.sent_times if t >= cut]
        return len(self.sent_times)

    # ---- reads and cancels -------------------------------------------------------------------------------------
    def read(self, leg: Leg) -> BrokerOrder | None:
        o = self.b.get_by_client_id(leg.cid)  # a TransportError propagates: unknown, never confirmation
        if o is not None and leg.request.same_terms(o):
            self.ob.evidence(leg.cid, o, "POLL")
            if statuses.is_terminal(o.status):
                self.gone.add(o.id)
        return o

    def read_id(self, broker_id: str) -> BrokerOrder | None:
        o = self.b.get(broker_id)
        if o is not None:
            for leg in o.legs:
                if statuses.is_terminal(leg.status):
                    self.gone.add(leg.id)
            cid = self.ob.by_broker_id.get(o.id)
            if cid is not None:
                self.ob.evidence(cid, o, "POLL")
            if statuses.is_terminal(o.status):
                self.gone.add(o.id)
        return o

    def cancel(self, broker_id: str) -> bool:
        """Ask for a cancel. False when the request could not be sent (the caller tries again), and when this
        gateway does not hold the lease: one writer per account, for cancels too (H2)."""
        try:
            self.lease.assert_held()
        except Exception:  # noqa: BLE001 — LeaseError or an unreachable store: no lease, no write
            return False
        cid = self.ob.by_broker_id.get(broker_id)
        if cid is not None:
            self.ob.cancel_requested(self.ob.legs[cid])
        try:
            self.b.cancel(broker_id)
        except (TransportError, BrokerRejected):
            return False
        return True

    def confirm_terminal(self, broker_id: str) -> tuple[bool, BrokerOrder | None]:
        """(True, order) once the broker reports a terminal status; (False, last) otherwise. A 404 or a failed read
        is never a confirmation (C1, M4 of the earlier audit): the order may still be working."""
        last: BrokerOrder | None = None
        for i in range(self.confirm_polls):
            try:
                o = self.read_id(broker_id)
            except TransportError:
                o = None
            if o is not None:
                last = o
                if statuses.is_terminal(o.status):
                    return True, o
            if i < self.confirm_polls - 1:
                self.sleep(self.poll_s)
        return False, last
