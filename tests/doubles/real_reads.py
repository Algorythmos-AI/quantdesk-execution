"""The real adapter's reads in front of the broker double: its pauses, its paging and its call budget, over a transport
that never leaves the process and answers from the double's own orders. What the double answers at once in every other
test (an order list right after a failed lookup, say) goes through `broker/alpaca.py` here."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

import httpx
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.rig import Rig
from quantdesk_execution.broker.alpaca import AlpacaBroker, place_pool
from quantdesk_execution.broker.base import RateLimited, TransportError
from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget

LIVE = ("new", "accepted", "held", "partially_filled", "pending_cancel", "pending_new")


class RealReads:
    """`dead(kind, key)`: does this read get no answer. Kinds: "id" (one order by its broker id), "cid" (by our own),
    "open" (the open orders) and "list" (every order since). Such a read takes `slow` seconds. `change(kind, key, body)`:
    the answer as the broker really sends it (rows left out, another order, None: 404). `calls`: every request sent, as
    (time, kind, key)."""

    def __init__(self, r: Rig, *, slow: float = 0.0) -> None:
        self.r, self.slow = r, slow
        self.dead: Callable[[str, str], bool] = lambda kind, key: False
        self.change: Callable[[str, str, Any], Any] = lambda kind, key, body: body
        self.calls: list[tuple[dt.datetime, str, str]] = []

        def mono() -> float:
            return r.clock().timestamp()

        self.budget = RateBudget(monotonic=mono)
        self.real: AlpacaBroker = verified_adapter(
            SecretStr("k"),
            SecretStr("s"),
            Environment.PAPER,
            transport=httpx.MockTransport(self._answer),
            monotonic=mono,
            sleep=r.clock.sleep,
            budget=self.budget,
        )
        b: Any = r.b
        for name in ("open_orders", "orders_since", "get", "get_by_client_id", "outage_s"):
            setattr(b, name, getattr(self.real, name))
        held = b.positions

        def position(symbol: str) -> Any:  # one position: a protective call, as in the adapter
            return next((p for p in held() if p.symbol == symbol), None)

        b.position = position

        def positions(pool: Any = "routine") -> Any:  # the double's own, counted as the adapter counts them
            try:
                self.budget.take(pool)
            except BudgetExhausted:
                raise TransportError("RATE_BUDGET") from None
            return held()

        setattr(self.real, "positions", positions)  # noqa: B010 (mypy: a method)
        b.closing_reads = self.real.closing_reads
        for name, pool in (("account", "routine"), ("positions", "routine"), ("clock", "routine")):
            self._charge(name, lambda *a, _p=pool, **kw: _p, TransportError("RATE_BUDGET"))
        self._charge("position", lambda *a, **kw: "protect", TransportError("RATE_BUDGET"))
        self._charge("cancel", lambda *a, protective=True, **kw: "cancel" if protective else "entry_cancel")
        self._charge("place", place_pool)
        b.budget = self.budget

    def _charge(self, name: str, pool: Callable[..., Any], refused: Exception | None = None) -> None:
        plain = getattr(self.r.b, name)

        def call(*a: Any, **kw: Any) -> Any:
            try:
                self.budget.take(pool(*a, **kw))
            except BudgetExhausted:
                raise refused or RateLimited("local budget") from None
            return plain(*a, **kw)

        setattr(self.r.b, name, call)

    def _answer(self, q: httpx.Request) -> httpx.Response:
        path, orders = unquote(q.url.path), self.r.b.orders.values()
        if path == "/v2/orders":
            kind, key = ("list" if q.url.params.get("status") == "all" else "open"), ""
        elif path.endswith(":by_client_order_id"):
            kind, key = "cid", q.url.params["client_order_id"]
        else:
            kind, key = "id", path.rsplit("/", 1)[1]
        self.calls.append((self.r.clock(), kind, key))
        if self.dead(kind, key):
            self.r.clock.t += dt.timedelta(seconds=self.slow)
            return httpx.Response(504)
        if kind in ("id", "cid"):
            found = next((x for x in orders if key in (x.id, x.cid)), None)
            if found is None:
                return httpx.Response(404)
            nested = {"legs": [self.r.b.wire(self.r.b.orders[x]) for x in found.legs]} if kind == "id" else {}
            body = self.change(kind, key, self.r.b.wire(found) | nested)
            return httpx.Response(404) if body is None else httpx.Response(200, json=body)
        if kind == "open":
            rows = [x for x in orders if x.status in LIVE]
        else:
            after = dt.datetime.fromisoformat(q.url.params["after"])
            rows = [x for x in orders if x.submitted_at is not None and x.submitted_at > after]
        return httpx.Response(200, json=self.change(kind, key, [self.r.b.wire(x) for x in rows]))
