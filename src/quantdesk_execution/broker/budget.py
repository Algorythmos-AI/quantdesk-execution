"""The trading-API call budget (E3, re-review B f).

Alpaca's Trading API allows about 200 calls a minute per account (unverified: docs/alpaca-facts.md). This process
keeps three separate one-minute windows, so no kind of traffic can starve another:

    routine     100   the poll's reads, entries, and order lookups
    protective   20   protective sells, exits, flattens, cancels and the fresh positions read before a sell; these
                      may also borrow unused routine calls, so a stop re-rest is never refused while any call is left
    relay        40   the read-only relays for quantdesk-market-data, and nothing else

Lookups (`get`, by client id) use the routine window first and may borrow the protective one. A 429 from the broker
starts a cool-down (the `Retry-After` or the rate-limit reset, at least 5 s) during which routine and relay calls are
refused at once; protective calls still go out.

The scheduled jobs are separate processes with their own windows; each makes a handful of calls a day (the EOD
read pages through FILL activities), so the account-wide total stays under 200 (docs/alpaca-facts.md).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final, Literal

ROUTINE_PER_MIN: Final = 100
PROTECTIVE_PER_MIN: Final = 20
RELAY_PER_MIN: Final = 40
Pool = Literal["routine", "protect", "lookup", "relay"]


class BudgetExhausted(RuntimeError):
    code = "RATE_BUDGET"


class _Window:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.calls: list[float] = []

    def free(self, now: float) -> int:
        cut = now - 60.0
        while self.calls and self.calls[0] <= cut:
            self.calls.pop(0)
        return self.limit - len(self.calls)


class RateBudget:
    def __init__(
        self,
        routine: int = ROUTINE_PER_MIN,
        protective: int = PROTECTIVE_PER_MIN,
        relay: int = RELAY_PER_MIN,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._w = {"routine": _Window(routine), "protect": _Window(protective), "relay": _Window(relay)}
        self._t = monotonic
        self._cool_until = 0.0
        self._lock = threading.Lock()
        self.refused = 0

    def _order(self, pool: Pool) -> tuple[str, ...]:
        return {
            "routine": ("routine",),
            "protect": ("protect", "routine"),
            "lookup": ("routine", "protect"),
            "relay": ("relay",),
        }[pool]

    def take(self, pool: Pool = "routine") -> None:
        """Count one call in `pool`'s window (or the one it may borrow), or raise BudgetExhausted."""
        with self._lock:
            now = self._t()
            cooling = now < self._cool_until and pool in ("routine", "relay")
            for name in () if cooling else self._order(pool):
                w = self._w[name]
                if w.free(now) > 0:
                    w.calls.append(now)
                    return
            self.refused += 1
            raise BudgetExhausted("RATE_BUDGET")

    def room(self, n: int, protective: bool = True) -> bool:
        with self._lock:
            now = self._t()
            names = self._order("protect" if protective else "routine")
            return sum(max(self._w[x].free(now), 0) for x in names) >= n

    def cool_down(self, seconds: float) -> None:
        with self._lock:
            self._cool_until = max(self._cool_until, self._t() + max(seconds, 5.0))

    def used(self, pool: str = "routine") -> int:
        with self._lock:
            w = self._w[pool]
            return w.limit - w.free(self._t())
