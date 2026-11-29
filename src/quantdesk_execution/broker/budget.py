"""The trading-API call budget (E3).

Alpaca's Trading API allows about 200 calls a minute per account (unverified: docs/alpaca-facts.md). The gateway
keeps well inside it with two sliding one-minute windows:

    gateway   120 calls a minute: every read, send and cancel of the gateway itself
    relay      40 calls a minute: the read-only relays for quantdesk-market-data (counted separately)

Inside the gateway's 120, routine reads may use at most 100, so 20 always remain for sends, cancels and the reads a
protective or kill path needs (`priority=True`). A 429 from the broker starts a cool-down (the `Retry-After` or the
rate-limit reset, at least 5 s) during which routine reads are refused at once; priority calls still go out, because
skipping a protective stop or a kill-3 flatten to save a call is never the right trade.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

GATEWAY_PER_MIN: Final = 120
ROUTINE_PER_MIN: Final = 100
RELAY_PER_MIN: Final = 40


class BudgetExhausted(RuntimeError):
    code = "RATE_BUDGET"


class RateBudget:
    def __init__(
        self,
        limit: int = GATEWAY_PER_MIN,
        routine: int = ROUTINE_PER_MIN,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit, self.routine, self._t = limit, routine, monotonic
        self._calls: list[float] = []
        self._cool_until = 0.0
        self._lock = threading.Lock()
        self.refused = 0

    def _trim(self, now: float) -> None:
        cut = now - 60.0
        while self._calls and self._calls[0] <= cut:
            self._calls.pop(0)

    def take(self, priority: bool = False) -> None:
        """Count one call, or raise BudgetExhausted. Priority calls bypass the routine share and the cool-down."""
        with self._lock:
            now = self._t()
            self._trim(now)
            cap = self.limit if priority else self.routine
            if (not priority and now < self._cool_until) or len(self._calls) >= cap:
                self.refused += 1
                raise BudgetExhausted("RATE_BUDGET")
            self._calls.append(now)

    def cool_down(self, seconds: float) -> None:
        with self._lock:
            self._cool_until = max(self._cool_until, self._t() + max(seconds, 5.0))

    def used(self) -> int:
        with self._lock:
            self._trim(self._t())
            return len(self._calls)
