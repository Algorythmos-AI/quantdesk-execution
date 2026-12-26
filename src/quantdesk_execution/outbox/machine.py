"""The order-leg state machine (docs/state-machine.md has the diagram and the full transition table).

A leg is one order the gateway sends: an entry, a protective stop, an exit or a flatten, each with its own client
order id. Its state only moves along `TRANSITIONS`; anything else raises `IllegalTransition`, and the outbox journals
nothing it cannot explain.

Rules the table encodes:
  * A leg is SENT exactly once (only from PLANNED). Sends are never retried; a new attempt is a new leg.
  * UNKNOWN (no answer) and PENDING_UNRESOLVED (no answer, then a 404) are never "absent" (C1). Only the resolver,
    after a bounded window and repeated lookups, moves a leg to ABSENT (an order a crash left untied, whose lookups
    get no answer: after that window and two views of the account that show it never arrived).
  * ABSENT is not final: broker evidence that arrives later (a late fill) reopens it, exactly once per fact, because
    evidence is applied by value (filled quantity only grows), not by counting events.
  * Terminal states never move again; later evidence can only raise the filled quantity it records.
"""

from __future__ import annotations

import enum
from typing import Final

from quantdesk_execution.broker import statuses
from quantdesk_execution.types import BrokerOrder


class S(enum.StrEnum):
    PLANNED = "planned"
    SENT = "sent"
    UNKNOWN = "unknown"
    PENDING_UNRESOLVED = "pending_unresolved"
    ABSENT = "absent"
    WORKING = "working"
    PARTIAL = "partial"
    CANCEL_REQUESTED = "cancel_requested"
    FILLED = "filled"
    CANCELED = "canceled"
    EXPIRED = "expired"
    REJECTED = "rejected"
    REFUSED = "refused"  # the broker refused the send (4xx): nothing was placed


class IllegalTransition(RuntimeError):
    pass


TERMINAL: Final = frozenset({S.FILLED, S.CANCELED, S.EXPIRED, S.REJECTED, S.REFUSED})
UNRESOLVED: Final = frozenset({S.SENT, S.UNKNOWN, S.PENDING_UNRESOLVED})
LIVE: Final = frozenset({S.WORKING, S.PARTIAL, S.CANCEL_REQUESTED})
EVIDENCE: Final = frozenset({S.WORKING, S.PARTIAL, S.FILLED, S.CANCELED, S.EXPIRED, S.REJECTED})

TRANSITIONS: Final[dict[S, frozenset[S]]] = {
    S.PLANNED: frozenset({S.SENT}),
    S.SENT: EVIDENCE | {S.REFUSED, S.UNKNOWN},
    S.UNKNOWN: EVIDENCE | {S.PENDING_UNRESOLVED},
    S.PENDING_UNRESOLVED: EVIDENCE | {S.ABSENT},
    S.ABSENT: EVIDENCE,
    S.WORKING: EVIDENCE | {S.CANCEL_REQUESTED},
    S.PARTIAL: (EVIDENCE - {S.WORKING}) | {S.CANCEL_REQUESTED},
    S.CANCEL_REQUESTED: EVIDENCE | {S.CANCEL_REQUESTED},
    **{t: frozenset({t}) for t in TERMINAL},
}


def allowed(cur: S, nxt: S) -> bool:
    return nxt in TRANSITIONS[cur]


def step(cur: S, nxt: S) -> S:
    if not allowed(cur, nxt):
        raise IllegalTransition(f"{cur} -> {nxt}")
    return nxt


def from_broker(o: BrokerOrder) -> S:
    """The state a broker order's own status puts a leg in. Unknown and dormant statuses are WORKING (may fill)."""
    st = o.status
    if st == "filled":
        return S.FILLED
    if st in ("canceled", "replaced"):
        return S.CANCELED
    if st == "expired":
        return S.EXPIRED
    if st == "rejected":
        return S.REJECTED
    if o.filled_qty > 0 or st == "partially_filled":
        return S.PARTIAL
    if st not in statuses.ALL:
        return S.WORKING
    return S.WORKING


def merge(cur: S, evidence: S) -> S:
    """The state after broker evidence. Never moves backwards: a WORKING snapshot after CANCEL_REQUESTED keeps the
    request; terminal states stay; PARTIAL after a cancel request stays a cancel request (the fill is recorded)."""
    if cur in TERMINAL:
        return cur
    if cur is S.CANCEL_REQUESTED and evidence in (S.WORKING, S.PARTIAL):
        return S.CANCEL_REQUESTED
    if cur is S.PARTIAL and evidence is S.WORKING:
        return S.PARTIAL
    return step(cur, evidence)
