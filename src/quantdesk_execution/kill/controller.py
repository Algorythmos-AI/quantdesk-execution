"""Applying the kill states (docs/kill-states.md).

The kill files are core's (`quantdesk_core.kill.KillFiles`: `<root>/ROOT` for every engine, `<root>/<engine>` for one).
The effective state for an engine is the higher of the two. Each poll:

  1  NO_ENTRIES   the guard refuses entries; working ENTRY orders of the engine are cancelled.
  2  CANCEL_ALL   as 1, and every working entry and exit order of the engine is cancelled. The protective stops of
                  open positions stay: they only reduce risk, and a kill never blocks risk reduction (#712).
  3  FLATTEN      every position of the engine is closed: cancel its orders, confirm, collared marketable limits that
                  widen, a market order only as the last resort and never into a halt (`OMS.flatten`).

An unreadable kill file is state 1 with `unreadable` (core): entries off and a page, never an escalation.
A lost engine heartbeat is state 1 for that engine, and its working entries are cancelled.
A market-wide circuit breaker is state 1 for every engine (H6).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from quantdesk_core.kill import KillFiles, KillReading, KillState

from quantdesk_execution.broker import statuses
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import BrokerOrder, Position


@dataclass
class Heartbeats:
    max_age_s: float
    monotonic: Callable[[], float] = time.monotonic

    def __post_init__(self) -> None:
        self._last: dict[str, float] = {}

    def beat(self, engine: str) -> None:
        self._last[engine] = self.monotonic()

    def age_s(self, engine: str) -> float | None:
        """Seconds since the engine's last heartbeat; None when it never beat in this process (the SLO
        `heartbeat_age_s`)."""
        t = self._last.get(engine)
        return None if t is None else max(self.monotonic() - t, 0.0)

    def ok(self, engine: str) -> bool:
        t = self._last.get(engine)
        return t is not None and self.monotonic() - t <= self.max_age_s


class KillController:
    def __init__(
        self, root: Path, oms: OMS, page: Callable[[str], None], heartbeats: Heartbeats, engines: tuple[str, ...]
    ) -> None:
        self.root, self.oms, self.page, self.hb, self.engines = root, oms, page, heartbeats, engines
        # how kill 3 closes a trade; the gateway puts `StandingStops.own_close` here
        self.close: Callable[[Trade, str, Mapping[str, Position], list[BrokerOrder]], object] = oms.flatten_isolated

    def reading(self, engine: str, market_halt: bool = False) -> KillReading:
        r = KillFiles(self.root, engine, engines=self.engines).read()
        floor = KillState.NO_ENTRIES if (market_halt or not self.hb.ok(engine)) else None
        if floor is not None and (r.state is None or r.state < floor):
            return KillReading(floor, r.source if r.state is not None else "gateway", r.unreadable)
        return r

    def _cancel(self, engine: str, open_orders: list[BrokerOrder], kinds: set[str]) -> int:
        n = 0
        ob = self.oms.s.ob
        for o in open_orders:
            if not statuses.can_fill(o.status):
                continue
            cid = ob.by_broker_id.get(o.id)
            leg = ob.legs.get(cid) if cid else None
            if leg is None or leg.engine != engine or leg.kind not in kinds:
                continue
            if leg.kind == "exit" and leg.intent_id in self.oms.unread:
                continue  # no stop may go back for it yet (`OMS.find_lost`): the lots would have no order at all
            if self.oms.s.cancel(o.id):
                n += 1
        return n

    def apply(
        self, engines: list[str], positions: Mapping[str, Position], open_orders: list[BrokerOrder], market_halt: bool
    ) -> dict[str, KillReading]:
        out = {}
        for e in engines:
            r = self.reading(e, market_halt)
            out[e] = r
            if r.unreadable:
                self.page("KILL_FILE_UNREADABLE")
            if r.state is None:
                continue
            if r.state >= KillState.NO_ENTRIES:
                self._cancel(e, open_orders, {"entry"})
                for t in self.oms.active(e):
                    if t.state == "entering" and t.filled_qty == 0:
                        leg = self.oms.s.ob.legs.get(t.entry_cid)
                        if leg is not None and leg.broker_id and not leg.terminal:
                            self.oms.s.cancel(leg.broker_id)
            if r.state >= KillState.CANCEL_ALL:
                self._cancel(e, open_orders, {"exit"})
            if r.state >= KillState.FLATTEN:
                for t in self.oms.active(e):
                    self.close(t, "KILL_3", positions, open_orders)
        return out
