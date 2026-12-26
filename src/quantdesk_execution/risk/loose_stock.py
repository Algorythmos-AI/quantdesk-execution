"""NO_KNOWN_STOP for delivered stock that is in no trade: a page only.

A long delivery gets its stop from the gateway in a session (`Gateway._deliveries`): it becomes a trade of the engine
`execution`, and the trade's own watch sees whether the stop rests (`trade_watch`). Two cases leave lots without one:
no session is known (no calendar), so no trade is made; and a second delivery of a stock that has its trade already.

So the lots recorded as delivered and not closed that are in no trade are counted, a stock at a time: at most what the
last view of the broker holds beyond the lots of the engines' own trades. A process that has had no view counts the
record. They ring after a minute like a trade without a stop, while a session is on or nobody can say that none is.
Outside a session nothing can rest for them, and nothing is said of it; the next session has a page of its own.

The page has no trade's number: the first stock's is the bare code, a second one's has `_2` after it. A short delivery
has SHORT_DELIVERY."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.reconcile import deliveries
from quantdesk_execution.risk.bare_times import BARE_AFTER_S, NO_KNOWN_STOP, BareTimes

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

ENGINE: Final = "execution"  # of the trade the gateway makes for a delivery


def numbered(code: str, n: int) -> str:
    return code if n == 1 else f"{code}_{n}"


class LooseStock:
    def __init__(self, gw: Gateway, times: BareTimes, lots: Callable[[Trade], int]) -> None:
        self.gw, self.times, self.lots = gw, times, lots
        self.since: dict[str, float] = {}  # the stock's first delivery -> since when lots of it are bare (monotonic)
        self._told: dict[str, int] = {}  # and the number of the page sent for it
        self._settled: set[str] = set()  # this process has seen every lot in a trade: an older page is over
        self._ended: list[int] = []

    def check(self) -> None:
        """At the end of a poll, after the pages that need no file: this reads the record of the deliveries."""
        known = deliveries.load(self.gw.data_dir)
        keys = self._keys(known)
        numbers, loose = {k: n for n, k in enumerate(keys.values(), 1)}, self._loose(known, keys)
        for key in (numbers.keys() | self._told.keys()) - loose:
            self._over(key, numbers.get(key, 0))
        now = self.gw.monotonic()
        if not self._may_be_open():
            self.since.clear()
            self._told.clear()  # not over, and the next session tells it again
            return
        self.since = {k: self.since.get(k, self.times.start(k, now)) for k in sorted(loose)}
        for key, since in self.since.items():
            if key not in self._told and not 0 <= now - since < BARE_AFTER_S:
                n = numbers[key]
                self.gw.page(numbered(NO_KNOWN_STOP, n))
                self._told[key] = n

    def finish(self) -> None:
        """Last in the poll: the pages that are over."""
        while self._ended:
            n = self._ended.pop(0)
            if self.gw.resolve is not None:
                self.gw.resolve(numbered(NO_KNOWN_STOP, n))

    def _over(self, key: str, number: int) -> None:
        told = self._told.pop(key, 0)
        if told or key not in self._settled:
            self._ended.append(told or number)
        self._settled.add(key)

    def _keys(self, known: dict[str, dict[str, object]]) -> dict[str, str]:
        """{stock: the id of its first delivery on record}."""
        out: dict[str, str] = {}
        for did in sorted(known):
            out.setdefault(str(known[did]["symbol"]), did)
        return out

    def _loose(self, known: dict[str, dict[str, object]], keys: dict[str, str]) -> set[str]:
        gw, out = self.gw, set()
        for symbol, recorded in deliveries.by_symbol(known).items():
            own = other = 0
            for t in gw.oms.active():
                if t.symbol == symbol:
                    own, other = (own + self.lots(t), other) if t.engine == ENGINE else (own, other + self.lots(t))
            pos = gw.positions.get(symbol)
            there = recorded if gw.last_view is None else (pos.qty if pos is not None else 0) - other
            if min(recorded, there) > own:
                out.add(keys[symbol])
        return out

    def _may_be_open(self) -> bool:
        """A session is on, or it is not known that none is. Of two closes for today the later one."""
        gw = self.gw
        s = gw._session()
        if not gw._days_ok():
            return True
        if s is None:
            return False
        shown = gw._clock_close()
        return bool(s.open <= gw.now() < (s.close if shown is None else max(s.close, shown)))
