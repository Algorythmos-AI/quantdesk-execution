"""The trading-API call budget (E3, re-review B f).

Alpaca's Trading API allows about 200 calls a minute per account (unverified: docs/alpaca-facts.md). This process
keeps three separate one-minute windows, so no kind of traffic can starve another:

    routine     100   the poll's reads, entries, and order lookups
    protective   20   protective sells, exits, flattens, cancels and the fresh positions read before a sell; these
                      may also borrow unused routine calls, so a stop re-rest is never refused while any call is left
    relay        40   the read-only relays for quantdesk-market-data, and nothing else

Order lookups (`get`, by client id) come in two kinds, and both use the routine window first:

    priority   the read-backs of the protective paths themselves (the stop read before its cancel, the confirmation
               of a cancel, the working sell followed to its end, a stop or sell leg whose send was not answered),
               the open orders and the positions read for the closes when no routine call is left (`closing_reads`),
               and the order list read for an entry no lookup answers for, whose lots may have no stop, and for the
               trades a process starts with, which are held until it is read (RL-1): each four times a minute at most
               (oms `ENTRY_LIST_S`: the poll's own reads leave the routine window next to nothing), each page a call.
               They may take any free protective call but the last SEND_RESERVE: however often a cancel's
               confirmation or a working sell is read back, a protective send (the sell, the stop rested again)
               still has a call.
    lookup     everything else (an entry leg being resolved, an order that left the open-orders list). They may
               borrow the protective window only above its floor (`set_floor`): CLOSE_CALLS for each position the
               arming allows and the send reserve, at most the whole window, and the whole window until an arming
               is read. So no number
               of routine lookups can leave a stop, a sell or their read-backs without a call.

An entry's own traffic is routine: its lookups, the confirmation of its cancel, and the cancel itself
(`entry_cancel`: the routine window first, then the protective one only above its floor).

Held calls (`reserve`). A stop is never cancelled unless the calls to sell or to rest it again are already held.
Before a stop's cancel is asked the trade holds what follows it, all or none: the cancel, the one read that shows
it landed (`held_read`: used only when the windows have none left), the fresh position read, the sell and the stop rested again (a partial three more, a stop cancelled only to be rested at another size three
in all; while the lease store is lost WAY_BACK_CALLS more, for taking the sell back).
A held call is room taken out of its window for as long as it is held (the budget itself sets no time limit; oms `CANCEL_OVERDUE_S` bounds a cancel that never lands): no other
traffic can use it, however long the broker takes to confirm the cancel. Only that trade's own calls use them
(`spending`), in the order they are needed: a read or a cancel never takes the call the sell or the stop needs
and a sell never takes the stop's (HELD_KEEP); a read-back uses the windows first, and the reads of a cancel's
confirmation use the windows only (`polling`), but for the one held for it (`held_read`). A held call that is used is counted in its window as a call made
at that moment. The calls stay held across polls until the stop rests again or the trade is closed (`release`:
what was not used goes back to its window at once). `reserve` holds under the budget's own lock, so it is atomic
whatever thread asks; `room` followed by `take` is not, and nothing that cancels a stop relies on that pair.

A 429 from the broker starts a cool-down (the `Retry-After` or the rate-limit reset, at least 5 s) during which
routine, lookup and relay calls are refused at once; protective and priority calls, and an entry's cancel, still go
out.

The scheduled jobs are separate processes with their own windows; each makes a handful of calls a day (the EOD
read pages through FILL activities), so the account-wide total stays under 200 (docs/alpaca-facts.md).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Final, Literal

ROUTINE_PER_MIN: Final = 100
PROTECTIVE_PER_MIN: Final = 20
RELAY_PER_MIN: Final = 40
# P-BUD: the calls one close makes (oms.exit): the position read before the stop goes, the stop read back, its
# cancel, the cancel confirmed, the fresh position read, the sell, the sell read back; and, when the sell is refused,
# the stop rested again. Five protective calls and three priority lookups.
EXIT_CALLS: Final = 7  # what must fit before a stop is cancelled: all of the above but the sell's own read-back
CLOSE_CALLS: Final = 8
CLOSING_CALLS: Final = 2  # `closing_reads`: the open orders and the positions
SEND_RESERVE: Final = 2  # protective calls no read-back ever takes: a sell and a stop rested again
# What a close holds before it asks for its stop's cancel (`RateBudget.reserve`): the fresh position read, the sell,
# and the stop rested again when the sell is refused. A partial holds three more: the remainder's stop, and that
# stop's cancel and read-back when the sell is refused and the whole trade goes back under one stop.
TAIL_CALLS: Final = 3
PARTIAL_CALLS: Final = 3
STOP_CALLS: Final = 3  # before that tail, for each stop: its read, its cancel, the read that shows the cancel landed
# DB-3: added to those while the lease store cannot renew: from the cut-off a sell still working is taken back, so the
# sell's cancel, the read that shows it landed, and the read that shows the stop resting again are held from the start
WAY_BACK_CALLS: Final = 3
# a stop cancelled to be rested at another size, or as another type: its cancel, the one read that shows the cancel
# has landed (in whichever poll that is), and the stop
RESIZE_CALLS: Final = 3
NO_HELD_READS: Final = 1_000_000
# What a trade's held calls are kept for, by the kind of call that asks (a cancel, asked for the first time or
# again, leaves two: the read that learns it landed and the stop): a read or a cancel never takes the call
# the sell needs or the one the stop needs, and a sell never takes the stop's.
HELD_KEEP: Final = {"protect": 2, "cancel": 2, "sell": 1, "stop": 0}
Pool = Literal["routine", "protect", "cancel", "sell", "stop", "entry_cancel", "priority", "lookup", "relay"]


def protective_floor(max_positions: int, protective: int = PROTECTIVE_PER_MIN) -> int:
    """What routine lookups leave in the protective window: CLOSE_CALLS for each position that may be open and the
    send reserve (so the last read-back of a close fits above it), capped at the window (three positions or more:
    all of it)."""
    n = max(max_positions, 0)
    return min(n * CLOSE_CALLS + (SEND_RESERVE if n else 0), protective)


def closes_per_minute(protective: int = PROTECTIVE_PER_MIN) -> int:
    """Whole closes the protective window alone carries in a minute (the routine window, when it has room, adds)."""
    return protective // CLOSE_CALLS


class BudgetExhausted(RuntimeError):
    code = "RATE_BUDGET"


class _Window:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.calls: list[float] = []
        self.held = 0  # calls held for trades (`RateBudget.reserve`): room no other traffic may use

    def free(self, now: float) -> int:
        cut = now - 60.0
        while self.calls and self.calls[0] <= cut:
            self.calls.pop(0)
        return self.limit - len(self.calls) - self.held


class RateBudget:
    def __init__(
        self,
        routine: int = ROUTINE_PER_MIN,
        protective: int = PROTECTIVE_PER_MIN,
        relay: int = RELAY_PER_MIN,
        monotonic: Callable[[], float] = time.monotonic,
        send_floor: int | None = None,
    ) -> None:
        self._w = {"routine": _Window(routine), "protect": _Window(protective), "relay": _Window(relay)}
        self._t = monotonic
        self._send_floor = protective  # until an arming is read, routine lookups borrow nothing
        self._cool_until = 0.0
        self._lock = threading.Lock()
        self._holds: dict[str, list[str]] = {}  # key -> the window of each call it holds
        self._spender = threading.local()
        self.refused = 0
        if send_floor is not None:
            self.set_floor(send_floor)

    def _order(self, pool: Pool) -> tuple[str, ...]:
        protective = ("protect", "routine")
        return {
            "routine": ("routine",),
            "protect": protective,
            "cancel": protective,
            "sell": protective,
            "stop": protective,
            "entry_cancel": ("routine", "protect"),
            "priority": ("routine", "protect"),
            "lookup": ("routine", "protect"),
            "relay": ("relay",),
        }[pool]

    def take(self, pool: Pool = "routine") -> None:
        """Count one call in `pool`'s window (or the one it may borrow), or raise BudgetExhausted. A protective call
        made for a trade that holds calls (`reserve`, `spending`) uses one of those instead."""
        with self._lock:
            now = self._t()
            key = getattr(self._spender, "key", None)
            if key is not None and pool in HELD_KEEP and len(self._holds.get(key, ())) > HELD_KEEP[pool]:
                self._spend(key, now)
                return
            cooling = now < self._cool_until and pool in ("routine", "lookup", "relay")
            for name in () if cooling else self._order(pool):
                w = self._w[name]
                keep = 0
                if name == "protect":
                    floor = max(self._send_floor, SEND_RESERVE)
                    keep = {"lookup": floor, "entry_cancel": floor, "priority": SEND_RESERVE}.get(pool, 0)
                if w.free(now) > keep:
                    w.calls.append(now)
                    return
            # the trade's own read-back, with no window left: one of its held calls, down to what it keeps
            reads_keep = int(getattr(self._spender, "reads_keep", TAIL_CALLS))
            if key is not None and pool == "priority" and len(self._holds.get(key, ())) > reads_keep:
                self._spend(key, now)
                return
            self.refused += 1
            raise BudgetExhausted("RATE_BUDGET")

    # ---- calls held for one trade ------------------------------------------------------------------------------
    def _spend(self, key: str, now: float) -> None:
        """One of `key`'s held calls is made now: it stops being held room and becomes a call in its window."""
        w = self._w[self._holds[key].pop(0)]
        w.held -= 1
        w.calls.append(now)

    def reserve(self, key: str, n: int) -> bool:
        """Hold protective calls for `key` until it holds `n`: all of the missing ones or none, in one step under
        the budget's lock. Each is room taken out of its window until it is used or given back (`release`); there
        is no time limit. False when they do not all fit; what was held before stays held."""
        with self._lock:
            now = self._t()
            held = self._holds.get(key, [])
            missing = n - len(held)
            if missing <= 0:
                return True
            free = {name: max(self._w[name].free(now), 0) for name in self._order("protect")}
            if sum(free.values()) < missing:
                return False
            new: list[str] = []
            for name, room in free.items():
                take = min(room, missing - len(new))
                self._w[name].held += take
                new.extend([name] * take)
            self._holds[key] = [*held, *new]
            return True

    def held(self, key: str) -> int:
        with self._lock:
            return len(self._holds.get(key, ()))

    def release(self, key: str, keep: int = 0) -> None:
        """Give back what `key` still holds, all but `keep`: those calls were never made, so their room is free again
        at once."""
        with self._lock:
            held = self._holds.pop(key, [])
            for name in held[keep:]:
                self._w[name].held -= 1
            if held[:keep]:
                self._holds[key] = held[:keep]

    @contextmanager
    def spending(self, key: str, reads_keep: int = TAIL_CALLS) -> Iterator[None]:
        """Inside, this thread's protective calls are made for `key` and use the calls it holds (HELD_KEEP). Its
        read-backs use the windows first, and a held call only while it holds more than `reads_keep`: a close keeps
        its whole tail (TAIL_CALLS) from its cancel's confirmation, the stop's own upkeep keeps one, for the stop."""
        before = (getattr(self._spender, "key", None), getattr(self._spender, "reads_keep", TAIL_CALLS))
        self._spender.key, self._spender.reads_keep = key, reads_keep
        try:
            yield
        finally:
            self._spender.key, self._spender.reads_keep = before

    @contextmanager
    def polling(self) -> Iterator[None]:
        """Inside, this thread's read-backs use the windows only, never a held call: a cancel's confirmation is
        read up to twenty times, and what a trade holds is for what comes after it."""
        before = getattr(self._spender, "reads_keep", TAIL_CALLS)
        self._spender.reads_keep, self._spender.outside = NO_HELD_READS, before
        try:
            yield
        finally:
            self._spender.reads_keep = before

    @contextmanager
    def held_read(self) -> Iterator[None]:
        """Inside `polling`: one read-back that may use a held call after all, down to what the trade keeps (LO-4). For
        a cancel that was sent while the windows are used up: until it is read back its lots have nothing."""
        self._spender.reads_keep = getattr(self._spender, "outside", TAIL_CALLS)
        try:
            yield
        finally:
            self._spender.reads_keep = NO_HELD_READS

    def set_floor(self, n: int) -> None:
        """How many protective calls routine lookups never take (at most the window)."""
        if n < 0:
            raise ValueError("the protective floor is not negative")
        with self._lock:
            self._send_floor = min(n, self._w["protect"].limit)

    @property
    def floor(self) -> int:
        return self._send_floor

    def room(self, n: int, protective: bool = True) -> bool:
        with self._lock:
            now = self._t()
            names = self._order("protect" if protective else "routine")
            return sum(max(self._w[x].free(now), 0) for x in names) >= n

    def pressed(self) -> bool:
        """No routine call is left, and whoever asks here holds no call of its own: a trade that does is between its
        stop and its sell, and its read-backs come first (LO-4)."""
        with self._lock:
            mine = self._holds.get(getattr(self._spender, "key", None) or "")
            return not mine and self._w["routine"].free(self._t()) <= 0

    def cool_down(self, seconds: float) -> None:
        with self._lock:
            self._cool_until = max(self._cool_until, self._t() + max(seconds, 5.0))

    def used(self, pool: str = "routine") -> int:
        with self._lock:
            w = self._w[pool]
            return w.limit - w.free(self._t())
