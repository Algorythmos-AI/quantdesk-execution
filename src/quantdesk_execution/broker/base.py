# Ported from trading-lab-research@96b66c09 src/wt/brokers/base.py; changes: one live adapter for stocks and options, typed Decimal orders, history search, activities, DNE, 404-is-not-absent (C1).
"""The broker interface, and the error contract every caller relies on.

The gateway must tell "the broker says this order does not exist" from "we could not reach the broker", and must not
read a single "not found" as "never placed" (audit C1: an order can be missing from the broker's lookups for a moment
after it was accepted).

  * `get_by_client_id` returns None only when the broker answers 404. Anything else that is not an order raises
    `TransportError`. None is evidence, not proof: the outbox keeps the order `pending_unresolved` until the stream,
    a search of order history, or a bounded window settles it.
  * `place` raises `DuplicateOrder` when the client order id is taken, `BrokerRejected` for any other refusal (with
    the HTTP status: a 403 is buying power OR the wash-trade rule, never told apart by message text), `RateLimited`
    on a 429, and `TransportError` when the outcome is unknown (timeout, reset, 5xx, a redirect). After a
    `TransportError` the order may or may not exist: resolve it by id, never resubmit.
  * `cancel` is idempotent: an order that is already terminal or unknown is not an error. A cancel is confirmed only
    by reading a terminal status afterwards.
  * Sends are never retried by the adapter. Reads are retried a bounded number of times.
  * No send leaves until this process has read the broker's account and found it to be the one the owner's policy
    names (`account_verified`, QD-DEC-0005): before that every place, cancel and do-not-exercise raises
    `AccountUnverified`, before any request is made and before the rate budget is taken. Nothing was sent.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal
from typing import Final, Protocol

from quantdesk_execution.types import Account, BrokerClock, BrokerOrder, Fill, OrderRequest, Position

# one broker call's limits (the adapter's TIMEOUT): kept here so a job can budget for a call without the adapter
CALL_CONNECT_S: Final = 3.05
CALL_READ_S: Final = 10.0
RELAY_PATHS = ("/v2/calendar", "/v2/clock", "/v2/options/contracts", "/v2/assets")


class BrokerError(Exception):
    """Base for broker errors. `code` is a fixed reason code, safe to log."""

    code = "BROKER_ERROR"


class TransportError(BrokerError):
    """The broker could not be reached, or its answer was lost. The order state is unknown. `no_answer`: a read that
    got none (any fault of the transport, such as a timeout, no connection or a dropped one, or a proxy's refusal; a
    5xx; a 429), which the end-of-day run may ask once more; False for an answer that came and cannot be used, and
    for a read that was never sent."""

    code = "BROKER_TRANSPORT"

    def __init__(self, *args: object, no_answer: bool = False) -> None:
        super().__init__(*args)
        self.no_answer = no_answer


class BrokerRejected(BrokerError):
    """The broker received the request and refused it. Nothing was placed."""

    code = "BROKER_REJECTED"

    def __init__(self, status: int | None, detail: str = "") -> None:
        super().__init__(f"{status}: {detail}"[:200])
        self.status = status


class DuplicateOrder(BrokerRejected):
    """The client order id is already in use. The caller compares the existing order's terms (H3)."""

    code = "BROKER_DUPLICATE"


LOCAL_BUDGET: Final = "local budget"  # the detail of a `RateLimited` raised by our own budget (broker/budget.py)


class RateLimited(BrokerRejected):
    """HTTP 429: the request was refused by the rate limiter and not processed. `ours`: refused by our own budget, so
    it never left."""

    code = "BROKER_RATE_LIMITED"

    def __init__(self, detail: str = "") -> None:
        super().__init__(429, detail)
        self.ours = detail == LOCAL_BUDGET


class AccountUnverified(BrokerError):
    """QD-DEC-0005: this process has not verified the broker's account against the owner's policy, so the send was
    not made (no request, no budget taken): nothing to resolve. Raised like a lost lease, before anything is
    journalled, by every path that sends (`oms/sender.py`), and by the adapter itself as the last guard."""

    code = "ACCOUNT_UNVERIFIED"


class PositionRows(list[Position]):
    """The positions the broker answered. `malformed`: how many rows of the answer say nothing of what is held (not
    an object, or no quantity that reads as a number). The rows are what they always were: this only lets a reader
    that must not take such a row for "nothing held" (the end-of-day reconcile) see that there was one."""

    malformed: int = 0


class FillRows(list[Fill]):
    """The fills the broker answered. `malformed`: how many rows have no quantity, or one that is not a whole number
    above zero. The rows are what they always were (such a quantity reads as zero, or is cut): this only lets the
    end-of-day reconcile, which must neither drop nor round a fill, see that there was one."""

    malformed: int = 0


class OrderRows(list[BrokerOrder]):
    """The orders the broker answered. `malformed`: how many rows are not an object or name no client order id. The
    rows are what they always were: this only lets the end-of-day reconcile, which looks for one order by its client
    id, see that there was one it could not have found."""

    malformed: int = 0


class Broker(Protocol):
    """The live broker. One implementation ships (`broker.alpaca.AlpacaBroker`); tests use a double under tests/."""

    # QD-DEC-0005: True once this process has read the account and found it to be the policy's one account. Set only
    # by the adapter's own account read, never copied, saved or taken from another process.
    @property
    def account_verified(self) -> bool: ...

    def account(self) -> Account: ...

    def clock(self) -> BrokerClock: ...

    def positions(self) -> list[Position]: ...

    def open_orders(self) -> list[BrokerOrder]:
        """Every working order, OTO legs included (flattened, each with its group id). Paged to the end."""
        ...

    def closing_reads(self) -> tuple[list[BrokerOrder], list[Position]]:
        """The open orders and the positions, as priority calls: for the stops and the closes alone, when no routine
        call is left for a view (LO-4)."""
        ...

    def orders_since(self, after: dt.datetime, *, priority: bool = False) -> list[BrokerOrder]:
        """Every order submitted after `after`, any status, oldest first, paged to the end (C1 history search)."""
        ...

    def get_by_client_id(self, client_order_id: str, *, priority: bool = False) -> BrokerOrder | None:
        """`priority`: the lookup belongs to a protective path (a stop or sell leg), see broker/budget.py."""
        ...

    def position(self, symbol: str) -> Position | None:
        """A fresh read of one position (None: none held). Raises TransportError when it cannot be read."""
        ...

    def get(self, broker_order_id: str, *, priority: bool = False) -> BrokerOrder | None: ...

    def place(self, req: OrderRequest) -> BrokerOrder: ...

    def cancel(self, broker_order_id: str, *, protective: bool = True) -> None:
        """`protective` False: the cancel of an entry that ran out of time, counted as routine traffic
        (broker/budget.py)."""
        ...

    def fills(self, date: dt.date) -> list[Fill]:
        """Every FILL activity on `date` (New York), paged to the end."""
        ...

    def do_not_exercise(self, contract: str) -> None: ...

    def option_events(self, date: dt.date) -> list[dict[str, str]]:
        """The day's option exercise, assignment and expiry activities and their paired stock trades (OPEXC, OPASN,
        OPEXP, OPTRD): `{type, symbol, qty}` each (E14). Non-trade activities are not stream events."""
        ...

    def cash_flows(self, date: dt.date) -> Decimal:
        """Net deposits less withdrawals (CSD, CSW activities) on `date` (E24)."""
        ...

    def relay(self, path: str, params: dict[str, str]) -> object:
        """A read of one of the routes market-data needs and may not reach itself (`RELAY_PATHS`), as given."""
        ...

    def calendar(self, start: dt.date, end: dt.date) -> list[dict[str, str]]:
        """The broker's session rows `{date, open, close}` (HH:MM, New York) for [start, end]."""
        ...


def by_client_id(orders: Sequence[BrokerOrder]) -> dict[str, BrokerOrder]:
    return {o.client_order_id: o for o in orders}
