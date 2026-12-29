"""The lease store (the database) is lost while the gateway is armed or holds a trade (DB-2 to DB-6).

A gateway that cannot renew its lease may still reduce risk until its own window ends, 110 s after the START of its
last good renewal (lease/lease.py). After that it sends nothing, and another gateway may take the account. So:

  START_S    from this long after the last good renewal began, with FAILED_RENEWALS polls in a row that could not reach
             the store, every open trade is closed with the collared flatten (`OMS.flatten_isolated`, reason
             DATABASE_LOST), one try a poll. A store that REFUSES the renewal is another holder, never this rule.
             Not a delivery (a trade of no engine): nothing sells it but the owner, and it keeps its plain stop.
  cut-off    from then on no stop is cancelled and no sell is sent, whoever asks (this rule, a kill, the session's
             end, an engine). A sell still working is taken back, the stop is rested again and read back at the
             broker, at the start of each poll and between its reads, until that has succeeded.

The cut-off is the earlier of CUT_OFF_S and what the broker allows: the window's end, less SPARE_S, less BETWEEN_S
(what a poll does besides calling the broker), less TAKE_BACK_CALLS calls for each trade held, each as long as the
SLOWEST of the broker's last SELL_CALLS calls. A cancel or a sell needs its own calls before the cut-off too. With a
broker too slow for that the stop is never touched. One slow call is forgotten once as many as an exit makes have been
quick: with one trade CUT_OFF_S by itself leaves the time to rest the stop, however slow the broker turns. That does not
hold for more trades, a trade with a second stop, or the sale of a part: there the slowest call of the last RECENT_S
counts. The cut-off is in force from FAILED_RENEWALS missed renewals, or
START_S, whichever comes first: also before the close starts.

An engine's exit or flatten that the cut-off held back sent nothing: it is accepted, not flat, and says so (`held`). It
is remembered with its trade (`held_exits`, also after a restart), and once the lease is renewed it is run again as
if the engine had posted it again, at each poll until it has sent a sell or its trade is closed; one a later exit took
the place of is not. A post of the engine's own meanwhile changes nothing: the same record answers both.

While the lease does not renew, a trade's stop goes only with the calls of its way back held (`way_back`, `_hold_calls`):
the sell's cancel, the read that shows it landed, the stop, its read. From the cut-off on the trades with no stop come
first, and those given up before the outage last: they get a stop again, for no sell may go, and their close goes on once
the store is back (`Trade.given_up_stop`).

A stop is cancelled for this rule only with a fresh quote in hand (DB-4). Never a stop beside a sell whose cancel is
not confirmed: a double sell is worse than a missing stop. That case, and any other trade whose stop could not be read
back, is paged DATABASE_LOST_NO_STOP; a trade kept, or put back, under its stop is paged DATABASE_LOST_STOP_KEPT; one
this rule sold is paged DATABASE_LOST_SOLD. Once each for a trade in each outage.

The outage trips the standing latch `database_lost` (risk/latches.py), paged LATCH_DATABASE_LOST, also with no trade
open while armed (DATABASE_LOST_NO_TRADE): it disarms, and nothing is armed again until the owner has removed the file. A file
removed during the outage is put back by the next poll that cannot renew either, so not one removed just before the store
is back. A file that cannot be written refuses every arming from memory until it is (DATABASE_LOST_NOT_LATCHED), and a
restart before that loses it.
From the second outage of a process on, these codes carry its number: LATCH_DATABASE_LOST_2."""

from __future__ import annotations

import contextlib
import datetime as dt
from collections import deque
from collections.abc import Callable, Iterator
from functools import partial
from typing import TYPE_CHECKING, Final

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import CALL_READ_S, TransportError
from quantdesk_execution.broker.budget import WAY_BACK_CALLS
from quantdesk_execution.lease.lease import LOST_S
from quantdesk_execution.oms.manager import DATABASE_LOST, HELD_DATABASE_LOST
from quantdesk_execution.oms.sender import NOT_SENT, SELL_CALLS, Outage
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import Quote

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

KIND: Final = "database_lost"
START_S: Final = LOST_S  # 45 s
FAILED_RENEWALS: Final = 3
# no later than this for one trade: a stop's cancel or a sell sent now, and the two calls after it, each as long as a
# call can take (CALL_CONNECT_S and CALL_READ_S, 39.2 s in all), and the stop is still sent inside the window
CUT_OFF_S: Final = 70.0
SPARE_S: Final = 20.0
# a failed renewal (2 s), the wait between two polls (2 s) and a cancel that takes a moment to land (1 s)
BETWEEN_S: Final = 5.0
TAKE_BACK_CALLS: Final = 5  # the call under way at the cut-off, the sell's cancel, its confirmation, the stop, its read
RECENT_S: Final = 120.0
# between two reads of a cancelled order that take a call its trade holds
ASK_AGAIN_S: Final = (2.0, 4.0, 8.0, 16.0)
ALONE_S: Final = 60.0  # the store back, a trade with neither a stop nor a sell for this long is paged
STOP_KEPT: Final = "DATABASE_LOST_STOP_KEPT"
NO_STOP: Final = "DATABASE_LOST_NO_STOP"
SOLD: Final = "DATABASE_LOST_SOLD"
NO_TRADE: Final = "DATABASE_LOST_NO_TRADE"
NOT_LATCHED: Final = "DATABASE_LOST_NOT_LATCHED"


class DatabaseLost(Outage):
    def __init__(self, gw: Gateway) -> None:
        super().__init__()
        self.gw = gw
        self._given_up: set[str] = set()  # trades already given up when this outage began
        self.owed = False  # the latch could not be written: every arming is refused until it is
        self._failed = 0  # polls in a row whose renewal could not reach the store
        self._started = False  # this outage has reached START_S and FAILED_RENEWALS
        self._calls: deque[tuple[float, float]] = deque()  # (when it ended, how long it took) of the broker's calls
        self._kept: dict[str, str] = {}  # trade -> the stop read back at the broker since the cut-off
        self._bare: set[str] = set()  # trades past the cut-off with no stop read back
        self._tried: set[str] = set()  # those tried since this poll began: once a poll, not at each of its reads
        self._said: set[tuple[str, str]] = set()
        self._told: set[str] = set()  # the pages about this outage itself
        self._nth = 0  # outages of this process that reached the start
        self._lost = False  # an exit has been told of a lost store since the last good renewal
        self._undo: set[str] = set()  # the sells still out when the store came back, with the calls they hold
        self._back_at = 0.0  # when it came back
        self._after: dict[str, float] = {}  # a trade this rule was closing then -> until when its stop is followed
        self._alone: dict[str, float] = {}  # of those, with neither a stop nor a sell: since when; paged: for ever
        self._asks: dict[str, tuple[int, float]] = {}  # an order -> its reads with a held call, and the next not before
        self._late_by: dict[str, int] = {}  # trade -> the held reads it took to see its last stop's cancel land
        self._tries: dict[str, int] = {}  # trade -> the stops sent for it when this poll began
        self._closing: set[str] = set()  # trades this rule has begun to close, until it is known who closed them
        gw.oms.s.outage = self

    # ---- what the exit path asks (oms/sender.py `Outage`) --------------------------------------------------------
    def timed[T](self, call: Callable[[], T]) -> T:
        start, unsent = self.gw.monotonic(), False
        try:
            return call()
        except TransportError as e:
            unsent = e.args[:1] in NOT_SENT
            raise
        finally:
            self.took(self.gw.monotonic() - start, unsent)

    def late(self, ahead: int = 0, wait_s: float = 0.0, at_once: bool = False) -> bool:
        """Counted from FAILED_RENEWALS missed renewals on, or from START_S: one missed renewal beside one slow broker
        call holds no exit. Not from the third alone, which polls of a slow broker can put off to 80 s and more. With
        `at_once` (a part of a trade, whose way back is the longest) from the first one.

        A last good renewal of START_S ago with no renewal asked since (a poll of a slow broker) says nothing about
        now: one is asked here. Granted, all goes on; failed, the outage's clock decides; refused, nothing goes."""
        lease = self.gw.lease
        old = lease.unrenewed_s() is None and (lease.renewal_age_s() or 0.0) >= START_S
        if old and not lease.acquire() and lease.unrenewed_s() is None:
            return True
        age = lease.unrenewed_s()
        if age is None or (not at_once and self._failed < FAILED_RENEWALS and age < START_S):
            return False
        return age + wait_s + ahead * self._pace_s(at_once) >= self.cut_off_s(at_once)

    def keeps_trying(self, trade_id: str) -> bool:
        return self.late()

    def was_given_up(self, trade_id: str) -> bool:
        return trade_id in self._given_up

    def lost(self) -> bool:
        return self.gw.lease.outage_s() is not None

    def way_back(self) -> int:
        """Also once the store is back, until the sells still out then have ended: what they hold is for undoing them,
        whoever sent them. For one window at the most: a sell's end may never be known."""
        if self.gw.lease.outage_s() is not None:
            self._lost = True
            return WAY_BACK_CALLS
        if not self._undo or not 0 <= self.gw.monotonic() - self._back_at < self.gw.lease.window_s:
            return 0
        return WAY_BACK_CALLS if self._undo & self._sells_out() else 0

    def _sells_out(self) -> set[str]:
        """The sells that work and whose trades hold calls."""
        oms = self.gw.oms
        out = [(t, oms._working_sell(t)) for t in oms.active()]
        return {leg.cid for t, leg in out if leg is not None and oms.s.holding(t.trade_id)}

    def second_stop_calls(self, trade_id: str, broker_id: str) -> int:
        t = self.gw.oms.trades.get(trade_id)
        return 0 if t is None else self.gw.oms.second_stop_calls(t, broker_id)

    @contextlib.contextmanager
    def asking(self, trade_id: str, order_id: str, keep: int) -> Iterator[None]:
        """The calls to `order_id` inside may use what the trade holds, down to `keep`. Once one did, the next may only
        after a wait that grows (ASK_AGAIN_S): the cancel may land late, and what is held is not made up again."""
        s, now = self.gw.oms.s, self.gw.monotonic()
        had = s.holding(trade_id)
        n, after = self._asks.get(order_id, (0, now))
        try:
            with s.spending(trade_id, keep if now >= after else had):
                yield
        finally:
            if s.holding(trade_id) < had:
                self._asks[order_id] = (n + 1, now + ASK_AGAIN_S[min(n, len(ASK_AGAIN_S) - 1)])

    def follows(self, trade_id: str) -> bool:
        return self.lost() or trade_id in self._after

    def more_reads(self, trade_id: str) -> int:
        return self._late_by.get(trade_id, 0)

    def closing(self) -> bool:
        age = self.gw.lease.unrenewed_s()
        return age is not None and age >= START_S and self._failed >= FAILED_RENEWALS

    def fresh(self, q: Quote | None, option: bool) -> bool:
        if q is None or q.halt_state != "trading" or q.halted or not q.bid.is_finite() or q.bid <= 0:
            return False
        return (self.gw.now() - q.ts).total_seconds() <= self.gw.lim.max_quote_age_s(option)

    # ---- the cut-off ---------------------------------------------------------------------------------------------
    def took(self, seconds: float, unsent: bool = False) -> None:
        """`unsent`: a read the adapter refused to make (NOT_SENT). It says nothing of the broker, so it never makes the
        calls look quicker; time it did take, on earlier pages of a list, counts."""
        if not unsent or seconds > self._pace_s():
            self._calls.append((self.gw.monotonic(), seconds))

    def _call_s(self) -> float:
        """The slowest broker call of the last RECENT_S; with none, the longest one can take."""
        now = self.gw.monotonic()
        while self._calls and not 0 <= now - self._calls[0][0] <= RECENT_S:
            self._calls.popleft()
        return max((s for _, s in self._calls), default=CALL_READ_S)

    def _pace_s(self, part: bool = False) -> float:
        """How long each of the next calls is taken to last: the slowest of the last SELL_CALLS. Of the last RECENT_S
        where CUT_OFF_S by itself does not leave the time to rest every stop again: for a part, or beside a second trade
        or a second stop."""
        slowest = self._call_s()
        if part or self._way_back_calls() > TAKE_BACK_CALLS:
            return slowest
        return max((s for _, s in list(self._calls)[-SELL_CALLS:]), default=slowest)

    def _way_back_calls(self) -> int:
        oms = self.gw.oms
        held = [t for t in oms.active() if t.held > 0]
        return TAKE_BACK_CALLS * max(1, len(held)) + sum(oms.second_stop_calls(t) for t in held)

    def cut_off_s(self, part: bool = False) -> float:
        room = self.gw.lease.window_s - SPARE_S - BETWEEN_S - self._way_back_calls() * self._pace_s(part)
        return min(CUT_OFF_S, room)

    # ---- the poll's three calls. None of them raises -------------------------------------------------------------
    def renewed(self) -> None:
        """Right after the poll's renewal, before the poll reads the broker."""
        self._tried.clear()
        self.refused.clear()
        if self.gw.lease.outage_s() is None:  # granted, or refused: this outage is over
            if self.gw.lease.token is None:
                for t in self._active(self._bare):  # refused: nothing may be sent for it any more
                    self._say(t, NO_STOP)
                self._undo.clear()  # and nobody here may undo a sell
                self._after.clear()
            elif self._failed or self._lost:
                self._undo, self._back_at = self._sells_out(), self.gw.monotonic()
                until = self.gw.monotonic() + self.gw.lease.window_s
                self._after.update({t.trade_id: until for t in self._active(self._closing)})
            self._failed, self._started = 0, False
            self._lost = False
            self._kept.clear()
            self._late_by.clear()
            self._bare.clear()
            self._said.clear()
            followed = self._followed()
            if not followed:
                self._asks.clear()
            self._each(followed, self._ask_stop)
            return
        self._failed += 1
        if self._failed == 1:
            self._given_up = {t.trade_id for t in self.gw.oms.active() if t.protect_given_up}
        self._hold_calls()
        self._each(self._barest_first(), self._ask_stop)
        self.put_back()
        if (self.gw.lease.unrenewed_s() or 0.0) >= START_S:  # with a slow broker the third miss can come too late
            self._end_entries()

    def put_back(self) -> None:
        """Past the cut-off: the working sells are taken back, and every held trade's stop rests and is read back."""
        if not self.late() or self.gw.lease.outage_s() is None:  # refused: nothing may be sent any more
            return
        for t in self._barest_first():
            if t.trade_id in self._tried:
                continue
            try:
                self.gw.oms.s.no_call = False
                self._put_back(t)
                if self.gw.oms.s.no_call and self.gw.oms._working_sell(t) is not None:
                    self._tried.discard(t.trade_id)  # it wanted a call only: tried again after the next read
            except Exception as e:  # noqa: BLE001 — a full disk, a lost read: tried again at the next poll
                self._bare.add(t.trade_id)
                self.gw.log("database_lost_put_back_failed", error=e.__class__.__name__)

    def _barest_first(self) -> list[Trade]:
        """The trades of the way back in its order: those with no stop at all, then the parts, whose rest has one, and
        last those given up, whose stops the broker may refuse again."""
        oms = self.gw.oms
        held = [t for t in oms.active() if t.state in ("open", "exiting") and t.held > 0]
        return sorted(
            held,
            key=lambda t: (t.protect_given_up, bool(t.stop_broker_id) and not oms._cancel_asked(t.stop_broker_id)),
        )

    def _followed(self) -> list[Trade]:
        """The store back, for one window: the trades whose stop this rule had begun to take away. Its cancel may land
        after the return, with no complete view to show it, and nobody else reads it by its id."""
        now = self.gw.monotonic()
        self._after = {i: until for i, until in self._after.items() if now < until}
        self._alone = {i: since for i, since in self._alone.items() if i in self._after}
        return self._active(set(self._after))

    def _hold_calls(self) -> None:
        """At the start of every poll that could not renew, before anything else takes a call: a trade whose stop is off
        holds the calls of its way back, also when its sell began before the outage or its calls were used up."""
        self._each(self._barest_first(), self._hold)

    def _hold(self, t: Trade) -> None:
        oms = self.gw.oms
        sell, rests = oms._working_sell(t), bool(t.stop_broker_id)
        if sell is None and rests and not oms._cancel_asked(t.stop_broker_id):
            return  # under its stop
        if sell is None and t.protect_given_up and not self.late():
            return  # no stop is tried for it yet
        n = self.stop_calls() + (2 if rests else 0) + oms.second_stop_calls(t)
        if sell is not None:
            n += 1 if oms._cancel_asked(sell.broker_id or "") else 2
        oms.s.reserve(t.trade_id, n)

    def _ask_stop(self, t: Trade) -> None:
        """A stop whose cancel this gateway asked: the broker's answer now, by its id, once a poll and before anything
        else is spent on the trade. Never the last complete view, which may be minutes old. With no call left in the
        windows it is one the trade holds, all but the one that rests the new stop (`asking`)."""
        oms, stop = self.gw.oms, t.stop_broker_id
        self._tries[t.trade_id] = len(t.protect_cids)
        if not stop or not oms._cancel_asked(stop) or oms._working_sell(t) is not None:
            return
        o = oms.s.known(stop)
        if o is None or not statuses.is_terminal(o.status):
            with self.asking(t.trade_id, stop, 1):
                try:
                    o = oms.s.read_id(stop, priority=True)
                except TransportError:
                    return
        if o is None:
            return
        oms._book_sell(t, o)  # it may have filled: before anything is sized
        if statuses.is_terminal(o.status):
            self._late_by[t.trade_id] = self._asks.pop(stop, (0, 0.0))[0]
            t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False
            oms.save(t)
        if t.held <= 0:
            oms._closed(t, "stop")

    def _rest_bare(self, t: Trade) -> None:
        """At the end of a poll: a trade whose stop has ended and for which nothing was sent in this poll, whatever
        held the sell back, gets its stop now and not after the hold of an exit that may not come again. The answer to a
        sell of this poll may have said that it filled: that is booked first (DB-7), or its lots look bare."""
        oms = self.gw.oms
        oms._book_known(t)
        if t.state not in ("open", "exiting") or t.held <= 0 or oms._working_sell(t) is not None:
            return
        cur = oms.s.known(t.stop_broker_id)
        if t.stop_broker_id and (cur is None or not statuses.is_terminal(cur.status)):
            return  # it rests, or its end is not known
        if t.protect_given_up and not self.late():
            return  # no stop is tried for it yet
        if len(t.protect_cids) == self._tries.get(t.trade_id, -1):
            t.exit_hold_until = ""
            oms.protect(t, self.gw.positions, self.gw.open_orders)

    def _is_kept(self, t: Trade) -> bool:
        """Read back since the cut-off, and still its stop with no cancel out. The cut-off can move back later once a slow
        call is forgotten: an exit then takes that stop away after all, and it must be put back, or told, anew."""
        stop = t.stop_broker_id
        if not stop or self._kept.get(t.trade_id) != stop:
            return False
        oms = self.gw.oms
        return not any(oms._cancel_asked(i) for i in [stop, *(x.broker_id or "" for x in oms._stop_legs(t))])

    def _put_back(self, t: Trade) -> None:
        gw, oms = self.gw, self.gw.oms
        working = oms._working_sell(t) is not None
        if not working and self._is_kept(t):
            return
        self._tried.add(t.trade_id)
        self._bare.add(t.trade_id)
        age = gw.lease.unrenewed_s()
        if age is not None and age < gw.lease.window_s:
            oms.sync(t, gw.positions, gw.open_orders)
            if t.held <= 0:
                self._bare.discard(t.trade_id)
                return
            stop = t.stop_broker_id
            if oms._working_sell(t) is None and stop and not oms._cancel_asked(stop):
                # its own first, and a second one it has after a lost sell of a part (`OMS._part_stops`)
                others = [x.broker_id for x in oms._stop_legs(t) if x.broker_id and x.broker_id != stop]
                rests = 0
                with oms.s.spending(t.trade_id, 0):
                    for i in [stop, *others]:
                        o = oms.s.read_id(i, priority=True) if not oms._cancel_asked(i) else None
                        if o is not None and statuses.is_resting_protection(o):
                            rests += o.remaining
                if rests >= t.held:
                    self._kept[t.trade_id] = stop
                    self._bare.discard(t.trade_id)
                    oms.s.release(t.trade_id)

    def poll(self) -> None:
        """After everything the poll does by itself to protect or close a position."""
        steps = (self._poll, self._rest_all, self._reopen_all, self._say_sold, self._remember, self._carry_out)
        for step in steps:  # the latch first, and none stands in another's way
            try:
                step()
            except Exception as e:  # noqa: BLE001 — the poll goes on; asked again at the next one
                self.gw.log("database_lost_failed", error=e.__class__.__name__)
                self.gw._page_once("DATABASE_LOST_CHECK_FAILED")

    def _poll(self) -> None:
        gw = self.gw
        trades = gw.oms.active()
        lost_s = gw.lease.outage_s()
        if lost_s is not None and lost_s >= START_S and self._failed >= FAILED_RENEWALS:
            # `_restore_waits`: a process started in the outage cannot restore its arming before the store is back
            started = self._started or gw.arming is not None or bool(trades) or gw._restore_waits()
            if started and not self._started:
                self._nth += 1
                self._told.clear()
                if not trades:
                    self._tell(NO_TRADE)
            self._started = started
        if self._started or self.owed:
            self._trip()  # on disk before anything is sent for it
        if self._started and gw.lease.token is not None and gw._may_close():  # no lease: nothing may be sold
            self._each(trades, self._close)
        if self._started or self.owed:
            self._tell("LATCH_DATABASE_LOST")
            if self.owed:
                self._tell(NOT_LATCHED)
            if gw.arming is not None:
                gw._disarm_for_latch(["latch:unreadable" if self.owed else KIND])
        if self._started:
            self._report()

    def _rest_all(self) -> None:
        age = self.gw.lease.unrenewed_s()
        if age is not None and age < self.gw.lease.window_s:
            self._each(self._barest_first(), self._rest_bare)
            self._each(self._followed(), self._say_alone)
        elif age is None and self.gw.lease.token is not None:
            for step in (self._rest_bare, self._go_on, self._say_alone):
                self._each(self._followed(), step)

    def _reopen_all(self) -> None:
        """`renewed` has cleared `_started` by now. It is asked all the same: whatever the order of the poll's steps, no
        trade that `_close` still closes is set open."""
        gw = self.gw
        if gw.lease.outage_s() is None and gw.lease.token is not None and not self._started and gw._may_close():
            self._each(gw.oms.active(), self._reopen)

    def _reopen(self, t: Trade) -> None:
        """DB-6: this rule's close did not happen, and the trade is under its stop. `OMS._resume_exit` says so when the
        sell ends while it follows it; one whose end a read by id told first is followed no more, and its trade stayed
        `exiting`. Only the state: nothing is sent, and any doubt about a sell or the stop leaves it as it is."""
        gw, oms = self.gw, self.gw.oms
        if t.state != "exiting" or t.exit_reason != DATABASE_LOST or t.held <= 0 or gw._own_close_due(t):
            return
        for leg in (oms.s.ob.legs.get(c) for c in t.exit_cids):
            if leg is None or not leg.terminal:
                return  # it may still sell
            if leg.cid in oms._read_again:
                return  # only the order list told its end, and its row may lack a fill (LO-8): asked again next poll
        orders = (oms.s.ob.legs.get(c) for c in (*t.exit_cids, *t.protect_cids))
        if any(x is not None and x.filled_qty > t.told(x.broker_id or "") for x in orders):
            return  # lots it sold still count as held; once told they do not, and only the books wait for a price (FP-1)
        stops = oms.stops_resting(t, gw.open_orders)
        if any(oms._cancel_asked(o.id) for o in stops) or sum(o.remaining for o in stops) < t.held:
            return
        t.state, t.exit_reason = "open", ""
        oms.note(t, "REOPENED_AFTER_DATABASE_LOST")  # saves the trade

    def _go_on(self, t: Trade) -> None:
        """With no view the poll leaves a working sell alone, and its cancel would land unseen too."""
        if not self.gw._may_close() and self.gw.oms._working_sell(t) is not None:
            self.gw.oms._resume_exit(t, self.gw.positions, self.gw.open_orders)

    def _say_alone(self, t: Trade) -> None:
        """An order that this process asked away may be gone, so it does not count. The time also runs on, or ends, in a
        second outage, which has a page of its own."""
        oms, now, sell = self.gw.oms, self.gw.monotonic(), self.gw.oms._working_sell(t)
        order = t.stop_broker_id if sell is None else sell.broker_id or sell.cid
        if order and not oms._cancel_asked(order):
            self._alone.pop(t.trade_id, None)
        elif now - self._alone.setdefault(t.trade_id, now) >= ALONE_S and self.gw.lease.outage_s() is None:
            self._alone[t.trade_id] = float("inf")
            self._say(t, NO_STOP)

    def _each(self, trades: list[Trade], step: Callable[[Trade], None]) -> None:
        """`step` for each trade by itself: an error in one keeps no other from it, nor what the poll does next."""
        for t in trades:
            try:
                step(t)
            except Exception as e:  # noqa: BLE001 — this trade is tried again at the next poll
                self.gw.log("database_lost_failed", error=e.__class__.__name__)
                self.gw._page_once("DATABASE_LOST_CHECK_FAILED")

    def _close(self, t: Trade) -> None:
        gw = self.gw
        if t.engine == "execution":  # a delivery: nothing sells it but the owner, and its plain stop rests
            return
        # a kill, the session's end and the expiry close it themselves, under their own reason
        if t.active and not gw._own_close_due(t) and not self.late(gw.oms.sell_calls(t)):
            self._closing.add(t.trade_id)
            gw.oms.flatten_isolated(t, DATABASE_LOST, gw.positions, gw.open_orders)

    def held(self, t: Trade, intent_id: str) -> dict[str, str]:
        """For the answer to an exit that has just run: why it sent nothing, when that was the cut-off. Never raises."""
        if self.gw._exit_sells(intent_id):
            return {}
        new = [x for n in t.notes[self.gw._notes_before :] for x in n[1:2]]
        if HELD_DATABASE_LOST not in new:
            if intent_id not in t.exit_intents or not self._unsold(t):
                return {}
            with contextlib.suppress(Exception):  # it followed this rule's sell, which was taken back meanwhile
                self.gw.oms.note(t, HELD_DATABASE_LOST)
        return {"held": HELD_DATABASE_LOST}

    def _unsold(self, t: Trade) -> bool:
        return t.active and t.held > 0 and self.late() and self.gw.oms._working_sell(t) is None

    def _remember(self) -> None:
        """An exit posted in this outage that joined this rule's sell sent none of its own. Once that sell is taken
        back it is held back by the cut-off like any other, and carried out with them."""
        self._each(self.gw.oms.active(), self._remember_one)

    def _remember_one(self, t: Trade) -> None:
        gw = self.gw
        iid = t.exit_intents[-1] if t.exit_intents else ""
        was = t.held_exits.get(iid)
        if was is None or HELD_DATABASE_LOST in was["codes"] or not self._unsold(t) or gw._exit_sells(iid):
            return
        since = gw.now() - dt.timedelta(seconds=gw.lease.unrenewed_s() or 0.0)
        if dt.datetime.fromisoformat(was["first_at"]) >= since:
            was["codes"].append(HELD_DATABASE_LOST)
            gw.oms.save(t)

    def _carry_out(self) -> None:
        self._each(self.gw.oms.active() if self.gw.lease.held() else [], self._carry_out_one)

    def _carry_out_one(self, t: Trade) -> None:
        gw = self.gw
        iid = t.exit_intents[-1] if t.exit_intents else ""
        asked = gw.intents.get(iid)
        if asked is None or HELD_DATABASE_LOST not in t.held_exits.get(iid, {}).get("codes", ()):
            return
        if t.active and not gw._exit_sells(iid):
            gw.submit(asked, asked["engine"])

    def _end_entries(self) -> None:
        """Every entry that still works is cancelled, tried at each poll for as long as one more call ends inside the
        lease's window: the cut-off never holds this back, for a fill after the window would have no stop until the
        store is back. Before the poll's own reads, which a slow broker makes long. What an entry had filled goes
        the ordinary way, on a position read for it now: the poll's view is older than the fill."""
        self._each([t for t in self.gw.oms.active() if t.state in ("entering", "absent")], self._end_entry)

    def _end_entry(self, t: Trade) -> None:
        gw = self.gw
        age = gw.lease.unrenewed_s()
        if age is None or age + self._call_s() >= gw.lease.window_s:
            return
        gw.oms.flatten_isolated(t, DATABASE_LOST, gw.positions, gw.open_orders)
        if t.state != "open" or t.held <= 0 or gw.oms._working_sell(t) is not None:
            return
        try:
            now = self.timed(partial(gw.b.position, t.symbol))
            if now is not None:
                gw.positions = {**gw.positions, t.symbol: now}
            gw.oms.sync(t, gw.positions, gw.open_orders)
        except Exception as e:  # noqa: BLE001 — the next poll puts its stop
            gw.log("database_lost_entry_stop_failed", error=e.__class__.__name__)

    def _trip(self) -> None:
        gw = self.gw
        try:
            if not any(k.split(":")[0] == KIND for k in gw.latches.active(gw.ny_date())):
                gw.latches.trip(KIND, gw.ny_date().isoformat(), DATABASE_LOST, gw.now())
            self.owed = False
        except (OSError, ValueError, TypeError):
            self.owed = True
            gw._page_once("LATCH_UNREADABLE")

    def _report(self) -> None:
        self._each(self._active(self._bare), self._report_bare)
        kept = [t for t in self._active(set(self._kept) - self._bare) if self._is_kept(t)]
        self._each(kept, lambda t: self._say(t, STOP_KEPT))

    def _report_bare(self, t: Trade) -> None:
        over = (self.gw.lease.unrenewed_s() or 0.0) >= self.gw.lease.window_s
        if over or t.trade_id in self.refused or self.gw.oms._working_sell(t) is not None:
            self._say(t, NO_STOP)

    def _say_sold(self) -> None:
        """Also when the fill is read only once the store is back."""
        for t in [t for i, t in self.gw.oms.trades.items() if i in self._closing]:
            if t.active:
                if self._started or t.exit_reason == DATABASE_LOST:
                    continue
            elif t.exit_reason == DATABASE_LOST:
                self._say(t, SOLD)
            self._closing.discard(t.trade_id)

    def _numbered(self, code: str) -> str:
        """The second outage's pages have a code of their own: core sends one page a key in half an hour."""
        return code if self._nth < 2 else f"{code}_{self._nth}"

    def _tell(self, code: str) -> None:
        if code not in self._told:
            self._told.add(code)
            self.gw.page(self._numbered(code))

    def _active(self, ids: set[str]) -> list[Trade]:
        return [t for t in self.gw.oms.active() if t.trade_id in ids and t.held > 0]

    def _say(self, t: Trade, code: str) -> None:
        if (t.trade_id, code) in self._said:
            return
        self._said.add((t.trade_id, code))
        try:
            self.gw.oms._tpage(t, self._numbered(code))
        except Exception:  # noqa: BLE001 — the trade's page number could not be saved: the bare code pages
            self.gw.page(self._numbered(code))
        with contextlib.suppress(Exception):
            self.gw.oms.note(t, code)
