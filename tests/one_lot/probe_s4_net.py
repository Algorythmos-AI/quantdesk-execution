"""S4 probe harness: the REAL adapter for every broker call (reads, sends, cancels) over a mock transport in front of the
double's books. Self-contained, so the same file runs on the base commit."""
from __future__ import annotations

import datetime as dt
import hashlib
import random
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
from pydantic import SecretStr
from quantdesk_core.config import Environment

import quantdesk_execution
from doubles.fake_broker import FakeBroker
from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.budget import RateBudget
from quantdesk_execution.oms.manager import OmsConfig

ENGINE = "options_clone"
SYMS = ("ABC", "DEF", "GHI")


class Died(BaseException):
    pass


def occ(sym: str) -> str:
    return OCC.replace("ABC", sym)


class NetRig(Rig):
    """The gateway over the real adapter. `fault(kind, key)` -> None or a mode, asked at every request."""

    lax = False  # the broker takes a sell beyond qty_available (what docs/alpaca-facts 13 does not promise)

    def __init__(self, tmp: Path, **kw: Any) -> None:
        self.net_on = False
        self.fault: Any = lambda kind, key: None
        self.slow = 0.0
        self.calls: list[tuple[dt.datetime, str, str, str]] = []
        self.hist: list[tuple[dt.datetime, list[dict[str, Any]], list[dict[str, Any]]]] = []
        self.late: list[tuple[dt.datetime, Any]] = []
        self.cancel_latency = 0.0
        self.on_time: list[Any] = []
        self.oversell_tries: list[Any] = []
        self.budget: RateBudget | None = None
        kw.setdefault("cfg", OmsConfig())
        super().__init__(tmp, **kw)
        self.clock.on_sleep.append(self.tick)

    # -- wiring
    def build(self, job: bool = False) -> None:
        fake = self.b
        def mono() -> float:
            return self.clock().timestamp()
        self.budget = RateBudget(monotonic=mono)
        real = AlpacaBroker(
            SecretStr("k"), SecretStr("s"), Environment.PAPER, account_check=lambda _n: [],
            transport=httpx.MockTransport(self.answer), monotonic=mono, sleep=self.clock.sleep, budget=self.budget,
        )
        real._verified = not getattr(self, "new_process", False)  # a restarted service has read no account yet
        self.real = real
        self.b = real  # type: ignore[assignment]
        try:
            super().build(job)
        finally:
            self.b = fake
        self.sender.confirm_polls, self.sender.poll_s = 20, 0.25

    def tick(self) -> None:
        now = self.clock()
        due = [x for x in self.late if x[0] <= now]
        self.late = [x for x in self.late if x[0] > now]
        for _, f in due:
            f()
        for f in self.on_time:
            f()

    def takes(self, s: float) -> None:
        self.clock.t += dt.timedelta(seconds=s)
        self.tick()

    # -- wire
    freed_at: Any = None  # until then the broker still keeps the lots of a cancelled stop

    def _kept(self) -> bool:
        return self.freed_at is not None and self.clock() < self.freed_at

    def _pos(self) -> list[dict[str, Any]]:
        return [
            {"symbol": p.symbol, "qty": str(p.qty), "qty_available": "0" if self._kept() else str(p.qty_available), "side": "long",
             "avg_entry_price": str(p.avg_entry_price), "current_price": str(p.current_price),
             "asset_class": "us_option" if p.asset_class.value == "option" else "us_equity"}
            for p in FakeBroker.positions(self.b)
        ]

    def _place(self, body: dict[str, Any]) -> httpx.Response:
        from quantdesk_execution.types import AssetClass, OrderRequest
        def d(k: str) -> Decimal | None:
            return None if body.get(k) is None else Decimal(body[k])
        req = OrderRequest(client_order_id=body["client_order_id"], symbol=body["symbol"], side=body["side"],
                           qty=int(body["qty"]), type=body["type"], tif=body["time_in_force"],
                           asset_class=AssetClass.OPTION, limit_price=d("limit_price"), stop_price=d("stop_price"))
        if req.side == "sell" and self._kept():
            self.kept_refused = getattr(self, "kept_refused", 0) + 1
            return httpx.Response(403, json={"code": 40310000, "message": "account not eligible to trade uncovered option contracts"})
        if req.side == "sell":
            q = self.b.held_qty(req.symbol)
            on = sum(x.qty - x.filled for x in self.b.working(req.symbol))
            if req.qty > q - on:
                self.oversell_tries.append((self.clock(), req.symbol, req.type, req.qty, q, on))
                if self.lax and req.client_order_id not in self.b.by_cid:
                    from doubles.fake_broker import Rec
                    r = Rec(self.b._id(), req.client_order_id, req.symbol, req.side, req.qty, req.type, req.tif,
                            req.limit_price, req.stop_price, req.asset_class, submitted_at=self.clock())
                    self.b.orders[r.id] = r
                    self.b.by_cid[r.cid] = r.id
                    return httpx.Response(200, json=self.b.wire(r))
        try:
            o = self.b.place(req)
        except BrokerRejected as e:
            said = str(e.args[-1])
            if "insufficient qty" in said:  # the text the broker gave to a second option stop (docs/alpaca-facts.md)
                return httpx.Response(403, json={"code": 40310000, "message": "account not eligible to trade uncovered option contracts"})
            return httpx.Response(e.status or 403, json={"message": said})
        return httpx.Response(200, json=self.b.wire(self.b.orders[o.id]))

    def _cancel(self, oid: str) -> httpx.Response:
        r = self.b.orders.get(oid)
        if r is None:
            return httpx.Response(404)
        if not statuses.can_fill(r.status):
            return httpx.Response(422, json={"message": "not cancelable"})
        if self.cancel_latency:
            self.late.append((self.clock() + dt.timedelta(seconds=self.cancel_latency), lambda: self.b._cancel_now(r)))
        else:
            self.b._cancel_now(r)
        return httpx.Response(204)

    def answer(self, q: httpx.Request) -> httpx.Response:
        import json
        path = unquote(q.url.path)
        b = self.b
        if q.method == "POST" and path.endswith("/do-not-exercise"):
            sym, held = path.split("/")[3], self.b.held_qty(path.split("/")[3])
            self.dne_got = [*getattr(self, "dne_got", []), (str(self.clock())[11:19], sym, held)]
            self.calls.append((self.clock(), "dne", sym, "None"))
            self.tick()
            if __import__("os").environ.get("DNEREF"):  # DNEREF=1: the broker refuses the instruction every time
                return httpx.Response(403, json={"message": "no"})
            return httpx.Response(200 if held else 404, json={})
        if getattr(self, "pre", None) is not None and (first := self.pre(q)) is not None:
            return first
        body: dict[str, Any] = {}
        key = ""
        if q.method == "POST":
            body = json.loads(q.content)
            kind, key = "place", body.get("client_order_id", "")
        elif q.method == "DELETE":
            kind, key = "cancel", path.rsplit("/", 1)[1]
        elif path == "/v2/orders":
            kind = "list" if q.url.params.get("status") == "all" else "open"
        elif path.endswith(":by_client_order_id"):
            kind, key = "cid", q.url.params["client_order_id"]
        elif path.startswith("/v2/orders/"):
            kind, key = "id", path.rsplit("/", 1)[1]
        elif path == "/v2/positions":
            kind = "positions"
        elif path.startswith("/v2/positions/"):
            kind, key = "position", path.rsplit("/", 1)[1]
        else:
            kind = path.rsplit("/", 1)[1]
        mode = self.fault(kind, key)
        self.calls.append((self.clock(), kind, key, str(mode)))
        self.tick()
        if mode in ("before", "after", "late_arrival"):
            if kind == "place":
                if mode == "after":
                    self._place(body)
                elif mode == "late_arrival":
                    self.late.append((self.clock() + dt.timedelta(seconds=self.slow + getattr(self, 'place_delay', 6)), lambda: self._place(body)))
            if kind == "cancel" and mode == "after":
                self._cancel(key)
            if self.slow:
                self.takes(self.slow)
            raise httpx.ReadTimeout("lost", request=q)
        if isinstance(mode, int):
            if mode == 503 and kind == "place":
                self._place(body)  # taken all the same
            return httpx.Response(mode, json={"message": "no"}, headers={"retry-after": __import__("os").environ.get("PAUSE", "5")} if mode == 429 else {})
        if kind == "place":
            res = self._place(body)
            if mode == "twice":
                res = self._place(body)
            if mode == "wrong" and res.status_code == 200:
                o = next((x for x in b.orders.values() if x.cid != key), None)
                if o is not None:
                    return httpx.Response(200, json=b.wire(o))
            return res
        if kind == "cancel":
            if mode == "twice":
                self._cancel(key)
            return self._cancel(key)
        if kind in ("id", "cid"):
            found = next((x for x in b.orders.values() if key in (x.id, x.cid)), None)
            if mode == "wrong":
                found = next((x for x in b.orders.values() if key not in (x.id, x.cid)), found)
            if found is None:
                return httpx.Response(404)
            return httpx.Response(200, json=b.wire(found))
        if kind in ("open", "list"):
            src = list(b.orders.values())
            if mode == "stale" and self.hist:
                cut = self.clock() - dt.timedelta(seconds=20)
                old = [h for h in self.hist if h[0] <= cut] or self.hist[:1]
                rows = [dict(x) for x in old[-1][1]]
            else:
                rows = [b.wire(x) for x in src]
            if kind == "open":
                rows = [x for x in rows if statuses.can_fill(x["status"])]
            else:
                after = dt.datetime.fromisoformat(q.url.params["after"]) if "after" in q.url.params else None
                rows = [x for x in rows if after is None or dt.datetime.fromisoformat(x["submitted_at"].replace("Z", "+00:00")) > after]
            if mode == "short":
                rows = rows[: len(rows) // 2]
            if mode == "reversed":
                rows = rows[::-1]
            if mode == "no_newest":
                rows = rows[:-1]
            if mode == "twice":
                rows = rows + rows
            return httpx.Response(200, json=rows)
        if kind == "positions":
            if mode == "stale" and self.hist:
                cut = self.clock() - dt.timedelta(seconds=20)
                old = [h for h in self.hist if h[0] <= cut] or self.hist[:1]
                return httpx.Response(200, json=old[-1][2])
            return httpx.Response(200, json=self._pos())
        if kind == "position":
            p = next((x for x in self._pos() if x["symbol"] in (key, None)), None)  # None: our row, its symbol null
            return httpx.Response(404) if p is None else httpx.Response(200, json=p)
        if kind == "account":
            return httpx.Response(200, json={
                "account_number": b.account_number, "equity": "100000", "last_equity": "100000",
                "buying_power": "200000", "options_buying_power": "50000", "status": "ACTIVE",
                "trading_blocked": False, "account_blocked": False, "regt_buying_power": "200000",
                "maintenance_margin": "0", "last_maintenance_margin": "0", "multiplier": "1",
                "shorting_enabled": False, "options_approved_level": 2, "options_trading_level": 2})
        if kind == "clock":
            c = FakeBroker.clock(b)
            return httpx.Response(200, json={"timestamp": c.timestamp.isoformat(), "is_open": c.is_open,
                                             "next_open": c.next_open.isoformat(), "next_close": c.next_close.isoformat()})
        if kind == "calendar":
            return httpx.Response(200, json=FakeBroker.calendar(b, dt.date.fromisoformat(q.url.params["start"]),
                                                                dt.date.fromisoformat(q.url.params["end"])))
        return httpx.Response(200, json=[])

    def remember(self) -> None:
        self.hist.append((self.clock(), [self.b.wire(x) for x in self.b.orders.values()], self._pos()))
        del self.hist[:-60]

    # -- the books
    def books(self, s: str) -> tuple[int, int, int, int]:
        """held, under a resting stop, on a working sell, buys still working"""
        w = self.b.working(s)
        stop = sum(x.qty - x.filled for x in w if x.type in ("stop", "stop_limit"))
        sell = sum(x.qty - x.filled for x in w if x.type not in ("stop", "stop_limit"))
        return self.b.held_qty(s), stop, sell, len(self.b.working_buys(s))

    def one_poll(self, every: float = 2.0) -> None:
        self.clock.sleep(every)
        for x in self.quotes.q.values():
            x["ts"] = None
        self.beat()
        self.gw.poll()

    def armed_up(self) -> None:
        self.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=10000)
        assert self.gw.armed, (self.gw.arm_refused, self.pages)

    def enter(self, sym: str = "ABC", qty: int = 1, *, fill: bool = True, ttl: int | None = 60) -> Any:
        s = occ(sym)
        self.quotes.set(s, "1.98", "2.00")
        doc = self.intent(engine=ENGINE, symbol=sym, option=True, occ=s, qty=qty, limit=2.0, stop=1.5,
                          max_loss=100 + 200 * qty, ttl=ttl)
        res = self.submit(doc)
        t = self.oms.trades.get(doc["intent_id"])
        if t is None:
            raise AssertionError((res.status, res.codes))
        if fill:
            self.b.fill(t.entry_cid, "2.00")
            self.gw.poll()
        return t

    def ex(self, sym: str, qty: int, kind: str = "exit", n: int = 0) -> dict[str, Any]:
        return self.intent(kind, engine=ENGINE, symbol=sym, option=True, occ=occ(sym), qty=qty, limit=1.9, stop=None,
                           reason="TIME" if n == 0 else f"TIME{n}")


def h(*a: Any) -> random.Random:
    return random.Random(hashlib.sha256(repr(a).encode()).digest())


def where() -> str:
    return quantdesk_execution.__file__
