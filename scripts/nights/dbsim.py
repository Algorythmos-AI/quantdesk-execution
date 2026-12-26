"""DB-2 to DB-6: the lease store (the database) is lost while the gateway is armed or holds a trade.

The gateway may reduce risk for 110 s after the start of its last good renewal, and not a second longer. So a trade is
closed from 45 s on, no stop is cancelled and no sell sent once there is no longer time to undo it, and by the end of
the window the stop rests again, read back at the broker. The clock here is simulated: every broker call and every
failed renewal takes the time the test gives it, and the gateway's loop waits 2 s between polls, as `serve` does."""

from __future__ import annotations

import contextlib
import datetime as dt
import itertools
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Clock, MemoryLeaseStore, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.lease.lease import Held, Lease, LeaseError
from quantdesk_execution.oms.manager import OmsConfig

WINDOW_S = 110.0
CODE = "DATABASE_LOST"
LATCH = "database_lost"


class Store(MemoryLeaseStore):
    """A frozen database: the first call of a poll that fails takes `fail_s`, the rest of that poll's fail at once
    (lease/bounded.py)."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.fail_s = 2.0
        self.spent = False
        self.good_at = clock().timestamp()

    @contextlib.contextmanager
    def turn(self) -> Iterator[None]:
        self.spent = False
        yield

    def _fail(self) -> None:
        if self.down and not self.spent:
            self.spent = True
            self.clock.t += dt.timedelta(seconds=self.fail_s)

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        at = self.clock().timestamp()
        self._fail()
        got = super().acquire(account_ref, holder, ttl)
        self.good_at = at
        return got

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        self._fail()
        return super().current(account_ref)


CALLS = (
    "account",
    "open_orders",
    "positions",
    "position",
    "clock",
    "get",
    "get_by_client_id",
    "orders_since",
    "place",
    "cancel",
)


class Sim:
    """One option trade of `lots`, bought and under its stop, with production's waits. `call_s(age, name)` is how long
    a broker call started at that age of the outage takes; the broker acts on it at its end."""

    def __init__(self, tmp: Path, *, lots: int = 1, trade: bool = True, call_s: float = 0.2, now: Any = None) -> None:
        kw = {} if now is None else {"now": now}
        self.r = r = Rig(tmp, cfg=OmsConfig(), **kw)
        self.store = Store(r.clock)
        r.lease_store = self.store
        r.build()
        r.sender.confirm_polls = 20
        self.log: list[tuple[float, str, str]] = []  # (age, what, how): what reached the broker, at its arrival
        self.lost_at: float | None = None
        self.call_s: Callable[[float, str], float] = lambda _age, _name: call_s
        self.sells_fill = False
        self.land_s = 0.0  # how long a cancel takes to land after the broker took it
        self._landing: list[tuple[float, str]] = []
        self.at: list[tuple[float, Callable[[], None]]] = []
        r.arm(per_trade_max_loss_usd=500)  # room for two contracts
        self.t: Any = None
        self.doc: Any = None
        if trade:
            r.quotes.set(OCC, "1.95", "2.05")
            self.doc = r.intent(engine="options_clone", option=True, qty=lots, limit=2.0, stop=1.5, max_loss=500)
            res = r.submit(self.doc)
            assert res.status == "accepted", res.codes
            self.t = r.trade(self.doc)
            r.b.fill(self.t.entry_cid, "2.00")
            r.gw.poll()
            assert self.stop_rests(lots)
        for name in CALLS:
            self._wrap(name)

    def _wrap(self, name: str) -> None:
        real = getattr(self.r.b, name)

        def call(*a: Any, **k: Any) -> Any:
            self.r.clock.t += dt.timedelta(seconds=self.call_s(self.age, name))
            self.land()
            if name == "place":
                self.log.append((self.age, "place", f"{a[0].type} {a[0].qty}"))
            elif name == "cancel":
                rec = self.r.b.orders.get(a[0])
                self.log.append((self.age, "cancel", rec.type if rec is not None else "?"))
                if self.land_s and rec is not None and statuses.can_fill(rec.status):
                    self._landing.append((self.age + self.land_s, a[0]))
                    return None
            out = real(*a, **k)
            if name == "place" and self.sells_fill and a[0].type == "limit" and a[0].side == "sell":
                self.r.b.fill(a[0].client_order_id, str(a[0].limit_price))
            return out

        setattr(self.r.b, name, call)

    def land(self) -> None:
        due = [x for x in self._landing if x[0] <= self.age]
        self._landing = [x for x in self._landing if x[0] > self.age]
        for _, oid in due:
            self.r.b._cancel_now(self.r.b.orders[oid])

    @property
    def age(self) -> float:
        """Seconds since the start of the last good renewal."""
        return self.r.clock().timestamp() - self.store.good_at

    def lose(self) -> None:
        """One good poll, then the database is gone."""
        self.r.beat()
        self.r.gw.poll()
        self.log.clear()
        self.store.down = True

    def poll(self) -> None:
        while self.at and self.at[0][0] <= self.age:
            self.at.pop(0)[1]()
        self.r.beat()
        self.r.gw.poll()
        self.r.clock.t += dt.timedelta(seconds=2)
        self.land()

    def run(self, until: float) -> None:
        end = self.r.clock().timestamp() + until - self.age
        while self.r.clock().timestamp() < end:
            self.poll()

    def run_for(self, seconds: float) -> None:
        end = self.r.clock().timestamp() + seconds
        while self.r.clock().timestamp() < end:
            self.poll()

    def poll_until(self, seen: Callable[[], bool]) -> None:
        for _ in range(40):
            if seen():
                return
            self.poll()
        raise AssertionError("not seen in 40 polls")

    # ---- what the broker shows
    def working(self, kind: str) -> list[Any]:
        return [x for x in self.r.b.working(OCC) if x.type == kind and x.side == "sell"]

    def stop_rests(self, lots: int = 1) -> bool:
        return sum(x.qty - x.filled for x in self.working("stop")) == lots and not self.working("limit")

    def sent(self, what: str, how: str = "") -> list[float]:
        return [a for a, w, h in self.log if w == what and h.startswith(how)]

    @property
    def latched(self) -> bool:
        return LATCH in self.r.gw.latches.active(self.r.gw.ny_date())

    def paged(self, code: str) -> int:
        return self.r.pages.count(code)

