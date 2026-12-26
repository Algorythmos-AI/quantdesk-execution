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
from collections import deque
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Protocol, cast

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import (
    AccountUnverified,
    Broker,
    BrokerRejected,
    DuplicateOrder,
    RateLimited,
    TransportError,
)
from quantdesk_execution.broker.budget import RESIZE_CALLS
from quantdesk_execution.lease.lease import LeaseError
from quantdesk_execution.oms.turns import LookupTurns
from quantdesk_execution.outbox.journal import JournalError
from quantdesk_execution.outbox.resolver import Resolver
from quantdesk_execution.outbox.store import Leg, Outbox
from quantdesk_execution.types import BrokerOrder, OrderRequest, Quote

# DB-3: from an exit's first check to its sell: a position, the stop, its cancel, that confirmed, a position
SELL_CALLS = 5
# DB-3: from a stop's cancel to the sell it makes room for: the cancel, its confirmation, a position
CANCEL_CALLS = 3
# DB-3: for each other stop the trade has (`OMS.second_stop_calls`): its read, its cancel, that confirmed
SECOND_STOP_CALLS = 3


def reject_class(e: BrokerRejected) -> str:
    """F4: the class of a broker's refusal of an entry, a fixed word (never the broker's text): FUNDS for a 403 on
    buying power (Alpaca's "insufficient buying power", options too), else the HTTP status (403, 422), else OTHER."""
    if e.status == 403 and "buying power" in str(e).lower():
        return "FUNDS"
    return str(e.status) if e.status in (403, 422) else "OTHER"


def lots_held(e: BrokerRejected) -> bool:
    """LO-16: a refusal of a sell that says its lots are not free: a 403 with one of two texts. "uncovered option" is
    the broker's own answer to a second option stop beside one that rested (docs/alpaca-facts.md); "insufficient qty
    available" has not been seen by us. Its code 40310000 alone does not say it: other refusals carry it too."""
    said = str(e).lower()
    return e.status == 403 and any(w in said for w in ("uncovered option", "insufficient qty available"))


WAITS = "LOOKUP_WAITS"  # not this order's turn to be looked up (oms/turns.py)
NOT_SENT = (("BACKING_OFF",), ("RATE_BUDGET",))  # the adapter's refusals of a read it did not make


class LeaseCheck(Protocol):
    def assert_held(self) -> None: ...

    def assert_may_reduce(self) -> None: ...


class Outage:
    """What the exit path asks about a lost lease store (risk/database_lost.py, which the gateway puts here). As it
    stands: nothing is lost."""

    def __init__(self) -> None:
        self.refused: set[str] = set()  # trades whose stop the broker refused in this poll, past the cut-off

    def keeps_trying(self, trade_id: str) -> bool:
        """Past the cut-off a refused stop uses up none of the trade's tries, one try a poll: a give-up closes by a
        sell, and none may go."""
        return False

    def was_given_up(self, trade_id: str) -> bool:
        """The trade was given up before the store was lost: its close goes on once the store is back."""
        return False

    def timed[T](self, call: Callable[[], T]) -> T:
        """Make a broker call, its time noted."""
        return call()

    def late(self, ahead: int = 0, wait_s: float = 0.0, at_once: bool = False) -> bool:
        """The store is lost, and after `ahead` more broker calls and `wait_s` there is no time left to undo a sell:
        no stop is cancelled and no sell is sent."""
        return False

    def lost(self) -> bool:
        """The last renewal could not reach the store."""
        return False

    def way_back(self) -> int:
        """The calls a trade holds, beside those of an ordinary close, before its stop is taken away: for taking the
        sell back at the cut-off. None while the lease renews."""
        return 0

    def stop_calls(self) -> int:
        """The calls it takes to rest a stop: the stop, and with the lease store lost the read that shows it rests."""
        return 2 if self.way_back() else 1

    def second_stop_calls(self, trade_id: str, broker_id: str) -> int:
        """The calls the trade's stops other than `broker_id` add to an exit and to its way back."""
        return 0

    def asking(self, trade_id: str, order_id: str, keep: int) -> AbstractContextManager[None]:
        """Around the reads of an order whose cancel is out: they may use the trade's held calls down to `keep`."""
        return nullcontext()

    def follows(self, trade_id: str) -> bool:
        """The rule for a lost store reads the trade's cancelled stop by its id itself, once a poll."""
        return False

    def more_reads(self, trade_id: str) -> int:
        """What the cancel of the trade's stop took to be seen: its sell's cancel may take as many."""
        return 0

    def closing(self) -> bool:
        """The store has been lost for so long that every trade is being closed whole."""
        return False

    def fresh(self, q: Quote | None, option: bool) -> bool:
        """The quote prices a sell now."""
        return q is not None


# a cancel's confirmation refused this often for want of a call uses the one held for it: the cancel has had a moment
# to land by then
HELD_READ_AFTER = 2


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
        self.outage = Outage()
        self.resolver = Resolver(broker, outbox)
        self.turns = LookupTurns()
        self.confirm_polls, self.poll_s = confirm_polls, poll_s
        self.sent_times: list[float] = []
        self.no_call = False  # the last cancel, or its confirmation, wanted a call that our own budget did not have
        self.gone: set[str] = set()  # broker ids read back terminal: never counted as resting again
        self.cancel_asked: set[str] = set()  # broker ids whose cancel this process asked and was not refused
        self.stop_owner: Callable[[str], str | None] = lambda _id: None  # the trade a resting stop protects (OMS)
        self.held_refusals: set[str] = set()  # sells the broker refused because their lots are not free (LO-16)
        self.cancel_answered: set[str] = set()  # of those, the ones the broker took: it answered (LO-15)
        self.cancel_asks: dict[str, int] = {}  # how many times each was asked: a new ask starts its wait again
        self._open: dict[str, BrokerOrder] = {}
        self.answered: Callable[[str], None] = lambda cid: (
            None
        )  # set by the OMS: a lookup by broker id showed this order
        self.past_deadline: Callable[[], bool] = lambda: False  # set by the OMS: the poll's 5 s lock budget
        self._done: dict[str, BrokerOrder] = {}
        self.clock: Callable[[], float] = time.monotonic  # set by the OMS: the clock the poll's budget runs on
        self.cancel_took: deque[float] = deque(maxlen=5)  # seconds each of the last waits for a cancel lasted
        self._broke_off = False  # the last such wait ended before its time: no lookup was left to it in this round
        self.reject_classes: dict[str, str] = {}  # F4: entry cid -> the class of the broker's refusal (memory only)

    def send(
        self, kind: str, intent_id: str, engine: str, req: OrderRequest, *, entry: bool, requested_by: str | None = None
    ) -> Leg:
        if entry:
            self.lease.assert_held()  # raises: no entry is written or sent without the lease (H2)
        else:
            self.lease.assert_may_reduce()  # exits and stops go out in close-only mode too (E11)
            if kind in ("exit", "flatten") and self.outage.late():
                raise LeaseError("LEASE_STORE_UNREACHABLE")  # DB-3: the last guard; the exit path looks before it
        if not self.b.account_verified:
            # QD-DEC-0005: raised like a lost lease, before anything is journalled: no leg, nothing to resolve
            raise AccountUnverified("account not verified")
        try:
            leg = self.ob.sent(kind, intent_id, engine, req, must_journal=entry, requested_by=requested_by)
        except JournalError as e:
            raise EntryJournalRefused("JOURNAL_FAILURE") from e
        self.sent_times.append(time.monotonic())
        try:
            o = self.outage.timed(lambda: self.b.place(req))
        except DuplicateOrder:
            self._duplicate(leg)
        except RateLimited:  # refused by the local budget before anything was sent
            self.ob.refused(leg, "BROKER_RATE_LIMITED")
        except BrokerRejected as e:
            # E21: a duplicate may come back under another code or wording; one lookup by id settles it
            try:
                found = self.b.get_by_client_id(leg.cid, priority=not entry)
            except TransportError:
                found = None
            if found is not None and leg.request.same_terms(found):
                self.ob.evidence(leg.cid, found, "DUPLICATE")
            elif entry:
                # E5 (re-review): an entry refused with a 4xx may still have been placed (an undocumented answer, a
                # lagging lookup): it is resolved by id over the same window as a timeout before it is "not placed"
                leg.reason = f"BROKER_REJECTED_{e.status or 0}"
                self.reject_classes[leg.cid] = reject_class(e)
                self.ob.unknown(leg)
                self.resolver.resolve(leg)
            else:
                if lots_held(e):
                    self.held_refusals.add(leg.cid)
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
            found = self.b.get_by_client_id(leg.cid, priority=leg.kind != "entry")
        except TransportError:
            self.ob.unknown(leg)
            return
        if found is not None and leg.request.same_terms(found):
            self.ob.evidence(leg.cid, found, "DUPLICATE")
            return
        self.ob.refused(leg, "DUPLICATE_TERMS_DIFFER")
        self.page("DUPLICATE_TERMS_DIFFER")

    def budget_room(self, n: int) -> bool:
        """Whether `n` more protective calls (sends, cancels, position reads and their read-backs) fit in this
        minute's budget (a broker without one: yes)."""
        budget = getattr(self.b, "budget", None)
        return True if budget is None else bool(budget.room(n, protective=True))

    def reserve(self, key: str, n: int) -> bool:
        """Hold `n` protective calls for the trade `key` (broker/budget.py `reserve`; a broker without a budget:
        yes)."""
        budget = getattr(self.b, "budget", None)
        return True if budget is None else bool(budget.reserve(key, n))

    def holding(self, key: str) -> int:
        budget = getattr(self.b, "budget", None)
        return 0 if budget is None else int(budget.held(key))

    def release(self, key: str, keep: int = 0) -> None:
        budget = getattr(self.b, "budget", None)
        if budget is not None:
            budget.release(key, *((keep,) if keep else ()))

    def spending(self, key: str, reads_keep: int) -> AbstractContextManager[None]:
        """The protective calls made inside are the trade `key`'s and use the calls it holds; its read-backs leave
        it `reads_keep` of them (broker/budget.py `spending`)."""
        budget = getattr(self.b, "budget", None)
        if budget is None:
            return nullcontext()
        return cast("AbstractContextManager[None]", budget.spending(key, reads_keep))

    def orders_last_minute(self) -> int:
        cut = time.monotonic() - 60
        self.sent_times = [t for t in self.sent_times if t >= cut]
        return len(self.sent_times)

    # ---- reads and cancels -------------------------------------------------------------------------------------
    def read(self, leg: Leg) -> BrokerOrder | None:
        # a TransportError propagates: unknown, never confirmation
        try:
            o = self.b.get_by_client_id(leg.cid, priority=leg.kind != "entry")
        except BrokerRejected as e:
            raise TransportError(f"HTTP {e.status or 0}") from e  # as in `read_id`
        if o is not None and leg.request.same_terms(o):
            self.ob.evidence(leg.cid, o, "POLL")
            if statuses.is_terminal(o.status):
                self.gone.add(o.id)
        return o

    def snapshot(self, open_orders: list[BrokerOrder]) -> None:
        """This poll's open-orders list: per-order lookups are answered from it (E3). An order that has left the
        list has changed (filled, cancelled, expired): that is when it is looked up, once; a terminal answer is kept."""
        self._open = {o.id: o for o in open_orders}
        for o in open_orders:
            self._apply(o)

    def stream(self, o: BrokerOrder) -> None:
        """A trade_updates event: the freshest view of that order, until the next snapshot."""
        if o.id:
            self._open[o.id] = o
            if statuses.is_terminal(o.status):
                self._open.pop(o.id, None)
                self._done[o.id] = o
            self._apply(o)

    def _apply(self, o: BrokerOrder) -> None:
        cid = self.ob.by_broker_id.get(o.id)
        if cid is None and o.client_order_id in self.ob.legs:
            cid = o.client_order_id
        if cid is not None and self.ob.legs[cid].request.same_terms(o):
            self.ob.evidence(cid, o, "POLL")
        if statuses.is_terminal(o.status):
            self.gone.add(o.id)

    def view(self, broker_id: str, *, priority: bool = False) -> BrokerOrder | None:
        """The order as this poll knows it: from the snapshot or the stream, else one lookup (E3). `priority`: the
        order is a trade's stop or sell (see `read_id`)."""
        if broker_id in self._done:
            return self._done[broker_id]
        if broker_id in self._open:
            return self._open[broker_id]
        return self.read_id(broker_id, priority=priority)

    def known(self, broker_id: str) -> BrokerOrder | None:
        """The order as last seen, without a call."""
        return self._done.get(broker_id) or self._open.get(broker_id)

    def read_id(self, broker_id: str, *, priority: bool = False) -> BrokerOrder | None:
        """A fresh lookup by broker id. A routine one unless the caller says `priority`: the protective, kill and
        exit paths do, for their stops and sells (it may then take any free protective call but the send reserve,
        broker/budget.py). An entry's lookups, its cancel's confirmation included, are routine."""
        if not self.turns.may(broker_id, priority):
            raise TransportError(WAITS)  # nothing sent (oms/turns.py)
        try:
            o = self.outage.timed(lambda: self.b.get(broker_id, priority=priority))
        except TransportError as e:
            self.turns.had(broker_id, None if e.args[:1] in NOT_SENT else False)
            raise
        except BrokerRejected as e:  # a read the broker refuses says nothing about the order: no answer either
            self.turns.had(broker_id, False)
            raise TransportError(f"HTTP {e.status or 0}") from e
        self.turns.had(broker_id, True)
        if o is not None:
            self._seen(o, self.ob.by_broker_id.get(o.id), "POLL")
            self.answered(self.ob.by_broker_id.get(o.id, ""))
        return o

    def from_list(self, leg: Leg, orders: list[BrokerOrder]) -> bool | None:
        """The broker's own row for this leg in its order list, applied as the answer to a lookup would be. Ours only
        by our own order id with the same terms. False: it is not there. None: its row does not say what filled, which
        says nothing about it (LO-22)."""
        shown: bool | None = False
        for o in orders:
            if o.id and leg.request.same_terms(o):  # our own order id is one of the terms
                if o.says_filled:
                    self._seen(o, leg.cid, "HISTORY")
                    return True
                shown = None
        return shown

    def _seen(self, o: BrokerOrder, cid: str | None, source: str) -> None:
        if statuses.is_terminal(o.status):
            self._done[o.id] = o
            self._open.pop(o.id, None)
        else:
            self._open[o.id] = o  # the freshest view until the next snapshot: `view` does not look it up again
        for x in o.legs:
            if statuses.is_terminal(x.status):
                self.gone.add(x.id)
        if cid is not None:
            self.ob.evidence(cid, o, source)
        if statuses.is_terminal(o.status):
            self.gone.add(o.id)

    def cancel(self, broker_id: str, *, protective: bool = True) -> bool:
        """Ask for a cancel. False when the request could not be sent (the caller tries again), and when this
        gateway does not hold the lease: one writer per account, for cancels too (H2). `protective` False: an
        entry that ran out of time or that its engine withdrew; that cancel is routine traffic (broker/budget.py)."""
        self.no_call = False
        try:
            self.lease.assert_may_reduce()
        except Exception:  # noqa: BLE001 — another writer holds the account: no write
            return False
        if not self.b.account_verified:  # QD-DEC-0005: not sent, and not asked: the caller tries again
            return False
        cid = self.ob.by_broker_id.get(broker_id)
        if protective and not self._may_cancel(broker_id):
            return False
        if cid is not None:
            self.ob.cancel_requested(self.ob.legs[cid])
        try:
            if protective:
                self.outage.timed(lambda: self.b.cancel(broker_id))
            else:
                self.outage.timed(lambda: self.b.cancel(broker_id, protective=False))
        except BrokerRejected as e:
            self.no_call = isinstance(e, RateLimited) and e.ours
            return False  # answered and not taken (a 429 included): no cancel of ours is on its way
        except TransportError:
            self._asked(broker_id)  # the answer was lost: the cancel may still land
            return False
        self._asked(broker_id)
        self.cancel_answered.add(broker_id)
        return True

    def _may_cancel(self, broker_id: str) -> bool:
        """P-BUD, the last guard: the stop of an active trade, whose cancel was not asked before, is cancelled only
        while its trade holds the cancel itself, the read that learns it landed and the stop rested again
        (RESIZE_CALLS), whoever asks. DB-3: with the lease store lost, no trade's stop once it is late.
        Any other order, and a broker without a budget: yes."""
        budget = getattr(self.b, "budget", None)
        owner = self.stop_owner(broker_id)
        if owner is not None and self.outage.late(CANCEL_CALLS + self.outage.second_stop_calls(owner, broker_id)):
            return False  # DB-3: no time left to rest it again before the lease's window ends, whoever asks
        if budget is None or owner is None or broker_id in self.cancel_asked:
            return True
        return int(budget.held(owner)) >= RESIZE_CALLS

    def _asked(self, broker_id: str) -> None:
        self.cancel_asked.add(broker_id)
        self.cancel_asks[broker_id] = self.cancel_asks.get(broker_id, 0) + 1

    def confirm_terminal(
        self, broker_id: str, *, priority: bool = False, looks: int | None = None
    ) -> tuple[bool, BrokerOrder | None]:
        """(True, order) once the broker reports a terminal status; (False, last) otherwise. A 404 or a failed read
        is never a confirmation (C1, M4 of the earlier audit): the order may still be working. `priority` as in
        `read_id`. `looks`: how often it is looked up at most (`confirm_polls` unless given)."""
        budget = getattr(self.b, "budget", None)
        # the polls use the budget's windows only, never a call the trade holds for what comes after the
        # cancel; `held_read` below is the one exception, a call held for this
        with nullcontext() if budget is None else cast("AbstractContextManager[None]", budget.polling()):
            return self._confirm(broker_id, priority, self.confirm_polls if looks is None else looks)

    def _confirm(self, broker_id: str, priority: bool, looks: int) -> tuple[bool, BrokerOrder | None]:
        start = self.clock()
        try:
            ok, last = self._ended(broker_id, priority, looks)
        except BaseException:
            self.cancel_took.append(self.clock() - start)
            raise
        if looks < self.confirm_polls:
            return ok, last  # one look (an order a closed trade left, a cancel that never left): it waits for no cancel
        if ok or not self._broke_off:  # one not seen to land took at least that long; one not waited for says nothing
            self.cancel_took.append(self.clock() - start)
        return ok, last

    def _ended(self, broker_id: str, priority: bool, looks: int) -> tuple[bool, BrokerOrder | None]:
        """With the lease store lost nobody waits for a call the windows do not have: the held one is used (at once
        when the poll's time is up), and the next trade follows."""
        last: BrokerOrder | None = None
        self._broke_off = False
        lost = self.outage.way_back() > 0
        budget, refused = getattr(self.b, "budget", None), 0
        if self.cancel_asks.get(broker_id, 0) > 1 and not lost:
            budget = None  # asked again: `OMS.follow_cancel` reads for it, not every post of the exit
        for i in range(looks):
            try:
                if budget is not None and (
                    refused == HELD_READ_AFTER
                    or (0 < refused < HELD_READ_AFTER and (i == looks - 1 or (lost and self.past_deadline())))
                ):
                    refused = HELD_READ_AFTER + 1  # no window has a call: the held one, once, at the last look latest
                    with budget.held_read():
                        o = self.read_id(broker_id, priority=priority)
                else:
                    o = self.read_id(broker_id, priority=priority)
            except TransportError as e:
                if self.turns.spent or e.args[:1] == (WAITS,):
                    self._broke_off = True
                    break  # it is not looked up again in this round: the next one goes on, nobody waits here for it
                refused += e.args[:1] == ("RATE_BUDGET",) and refused < HELD_READ_AFTER
                o = None
            if o is not None:
                last = o
                if statuses.is_terminal(o.status):
                    return True, o
            if lost and refused > HELD_READ_AFTER:
                self.no_call = True
                break
            if i < looks - 1:
                if self.past_deadline() and not (lost and refused):
                    break  # not confirmed in this poll: the caller treats it as unconfirmed and the next poll goes on
                self.sleep(self.poll_s)
        return False, last
