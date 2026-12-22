"""A deterministic broker double (tests only; CI proves no such module ships in the image).

It models what the gateway must survive at Alpaca (docs/alpaca-facts.md):
  * statuses as the broker gives them, OTO legs `held` until the parent is COMPLETELY filled, and a group that is
    cancelled together;
  * the lookup lag: a new order missing from by-client-id lookups for `lookup_lag` reads (C1);
  * lost responses and requests that never arrived (TransportError either way);
  * the wash-trade rule: a sell stop while one of our buys works in the symbol is a 403;
  * 429s, failed reads, slow cancels (pending_cancel until `settle`), and qty_available.
"""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from quantdesk_core.clock import ET, Calendar

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import (
    AccountUnverified,
    BrokerRejected,
    DuplicateOrder,
    RateLimited,
    TransportError,
)
from quantdesk_execution.types import (
    Account,
    AssetClass,
    BrokerClock,
    BrokerOrder,
    Fill,
    OrderRequest,
    Position,
)

ACCOUNT = "LV12345678"


@dataclass
class Rec:
    id: str
    cid: str
    symbol: str
    side: str
    qty: int
    type: str
    tif: str
    limit: Decimal | None
    stop: Decimal | None
    asset: AssetClass
    status: str = "new"
    filled: int = 0
    avg: Decimal | None = None
    order_class: str = ""
    group_id: str | None = None
    group_role: str | None = None
    legs: list[str] = field(default_factory=list)
    parent: str | None = None
    submitted_at: dt.datetime | None = None
    lag: int = 0
    hidden: bool = False  # missing from the order-history search too
    filled_at: dt.datetime | None = None


class FakeBroker:
    def __init__(self, now: Callable[[], dt.datetime]) -> None:
        self.now = now
        self.orders: dict[str, Rec] = {}
        self.by_cid: dict[str, str] = {}
        self.pos: dict[str, list[Any]] = {}  # symbol -> [qty, avg, asset]
        self.equity = Decimal(100000)
        self.last_equity = Decimal(100000)
        self.buying_power = Decimal(200000)
        self.options_bp = Decimal(50000)
        self.regt_bp: Decimal | None = Decimal(200000)
        self.maintenance_margin: Decimal | None = Decimal(0)
        self.last_maintenance_margin: Decimal | None = Decimal(0)
        self.account_number = ACCOUNT
        # QD-DEC-0005: the real adapter sets this from its own account read; a test sets it False to hold every send
        self.account_verified = True
        self.unverified_sends = 0  # sends that met the gate (none of them reached the broker)
        self.status = "ACTIVE"
        # F5: the facts the gateway requires of the live account (a test sets one off to see the refusal)
        self.multiplier: str | None = "1"
        self.shorting_enabled: bool | None = False
        self.options_approved_level: int | None = 2
        self.options_trading_level: int | None = 2
        self.lookup_lag = 0
        self.hide_new = False
        self.fail_next_place: str | None = None  # "never_arrived" | "lost_response" | "5xx"
        self.fail_gets = 0
        self.fail_reads = 0
        self.rate_limit_places = 0
        self.local_budget_refusals = 0
        self.slow_cancel = False
        self.pending_cancel: set[str] = set()
        self.refuse_stop_types: set[str] = set()
        self.refuse_all_sells = False
        self.wash_trade = True
        self.dne: list[str] = []
        self.relayed: list[tuple[str, dict[str, str]]] = []
        self.nta: list[dict[str, str]] = []
        self.calls: dict[str, int] = {}
        self.marks: dict[str, Decimal] = {}
        self.flows = Decimal(0)
        self.placed: list[str] = []
        self.fill_log: list[Fill] = []
        self.clock_skew = dt.timedelta(0)
        self.sessions: Calendar | None = None  # the market's sessions, for `clock` (the rig sets it)
        self.clock_reply: tuple[bool, dt.datetime, dt.datetime] | None = None  # or a fixed clock answer
        self.on_place: list[Callable[[OrderRequest], None]] = []
        # E10 (D5): what each contract's record says in `ppind`, by contract (absent: no field, so not known). Every
        # read is listed; `penny_unknown` answers None to that many reads (a refused or failed read)
        self.ppind: dict[str, object] = {}
        self.penny_reads: list[str] = []
        self.penny_unknown = 0
        self._ids = itertools.count(1)

    # ---- helpers ---------------------------------------------------------------------------------------------
    def _id(self) -> str:
        return f"b-{next(self._ids):05d}"

    def view(self, r: Rec, nested: bool = False) -> BrokerOrder:
        legs = tuple(self.view(self.orders[x]) for x in r.legs) if nested else ()
        return BrokerOrder(
            id=r.id,
            client_order_id=r.cid,
            symbol=r.symbol,
            side="buy" if r.side == "buy" else "sell",
            qty=r.qty,
            filled_qty=r.filled,
            type=r.type,
            limit_price=r.limit,
            stop_price=r.stop,
            tif=r.tif,
            status=r.status,
            order_class=r.order_class,
            filled_avg_price=r.avg,
            group_id=r.group_id,
            group_role=r.group_role,
            legs=legs,
            submitted_at=r.submitted_at,
            raw=self.wire(r),
        )

    @staticmethod
    def wire(r: Rec) -> dict[str, Any]:
        """The order as Alpaca's JSON gives it (strings for numbers and times), so `raw` is what the adapter keeps."""

        def iso(t: dt.datetime | None) -> str | None:
            return t.isoformat().replace("+00:00", "Z") if t else None

        def num(d: Decimal | None) -> str | None:
            return None if d is None else str(d)

        return {
            "id": r.id,
            "client_order_id": r.cid,
            "symbol": r.symbol,
            "side": r.side,
            "qty": str(r.qty),
            "filled_qty": str(r.filled),
            "filled_avg_price": num(r.avg),
            "type": r.type,
            "order_class": r.order_class,
            "time_in_force": r.tif,
            "limit_price": num(r.limit),
            "stop_price": num(r.stop),
            "status": r.status,
            "submitted_at": iso(r.submitted_at),
            "filled_at": iso(r.filled_at),
            "legs": [],
        }

    def _count(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def _reads(self) -> None:
        if self.fail_reads > 0:
            self.fail_reads -= 1
            raise TransportError("read timeout")

    def working_buys(self, symbol: str) -> list[Rec]:
        return [
            r
            for r in self.orders.values()
            if r.symbol == symbol and r.side == "buy" and statuses.can_fill(r.status) and r.status != "held"
        ]

    def _washes(self, req: OrderRequest) -> bool:
        """The documented rule (docs/alpaca-facts.md): a sell market or stop always washes against a working buy; a
        sell limit or stop-limit washes when a working buy's limit is at or above the sell's limit."""
        buys = self.working_buys(req.symbol)
        if not buys:
            return False
        if req.type in ("market", "stop"):
            return True
        return any(
            b.limit is not None and req.limit_price is not None and b.limit >= req.limit_price for b in buys
        ) or any(b.type == "market" for b in buys)

    # ---- the Broker protocol ---------------------------------------------------------------------------------
    def account(self) -> Account:
        self._count("account")
        self._reads()
        return Account(
            self.account_number,
            self.equity,
            self.last_equity,
            self.buying_power,
            self.options_bp,
            False,
            False,
            self.status,
            regt_buying_power=self.regt_bp,
            maintenance_margin=self.maintenance_margin,
            last_maintenance_margin=self.last_maintenance_margin,
            multiplier=self.multiplier,
            shorting_enabled=self.shorting_enabled,
            options_approved_level=self.options_approved_level,
            options_trading_level=self.options_trading_level,
        )

    def clock(self) -> BrokerClock:
        self._count("clock")
        self._reads()
        n = self.now() - self.clock_skew
        if self.clock_reply is not None:
            is_open, next_open, next_close = self.clock_reply
            return BrokerClock(n, is_open, next_open, next_close)
        cal = self.sessions
        if cal is None or not cal.covers(n.astimezone(ET).date()):
            return BrokerClock(n, True, n, n)
        # as the broker's clock answers: open or not, and the next open and close, from the market's own sessions
        opens: list[dt.datetime] = []
        closes: list[dt.datetime] = []
        d = n.astimezone(ET).date()
        while cal.covers(d) and not (opens and closes):
            s = cal.session_for(d)
            if s is not None:
                opens += [s.open] if s.open > n and not opens else []
                closes += [s.close] if s.close > n and not closes else []
            d += dt.timedelta(days=1)
        today = cal.session_for(n.astimezone(ET).date())
        far = n + dt.timedelta(days=7)
        return BrokerClock(
            n, today is not None and today.is_open(n), opens[0] if opens else far, closes[0] if closes else far
        )

    def positions(self) -> list[Position]:
        self._count("positions")
        self._reads()
        out = []
        for sym, (q, avg, asset) in self.pos.items():
            if q == 0:
                continue
            committed = sum(
                r.qty - r.filled
                for r in self.orders.values()
                if r.symbol == sym and r.side == "sell" and statuses.can_fill(r.status) and r.status != "held"
            )
            out.append(Position(sym, q, max(q - committed, 0), avg, asset, self.marks.get(sym, avg)))
        return out

    def open_orders(self) -> list[BrokerOrder]:
        self._count("open_orders")
        self._reads()
        return [
            self.view(r)
            for r in self.orders.values()
            if (statuses.can_fill(r.status) or r.status in statuses.DORMANT) and not r.hidden
        ]

    def orders_since(self, after: dt.datetime) -> list[BrokerOrder]:
        self._reads()
        return [
            self.view(r) for r in self.orders.values() if r.submitted_at and r.submitted_at > after and not r.hidden
        ]

    def get_by_client_id(self, client_order_id: str, *, priority: bool = False) -> BrokerOrder | None:
        self._count("get_by_client_id")
        if self.fail_gets > 0:
            self.fail_gets -= 1
            raise TransportError("lookup timeout")
        oid = self.by_cid.get(client_order_id)
        if oid is None:
            return None
        r = self.orders[oid]
        if r.lag > 0:
            r.lag -= 1
            return None
        return self.view(r)

    def get(self, broker_order_id: str, *, priority: bool = False) -> BrokerOrder | None:
        self._count("get")
        if self.fail_gets > 0:
            self.fail_gets -= 1
            raise TransportError("lookup timeout")
        r = self.orders.get(broker_order_id)
        return None if r is None else self.view(r, nested=True)

    def _gate(self) -> None:
        """As `AlpacaBroker._send`: nothing leaves before the account is verified."""
        if not self.account_verified:
            self.unverified_sends += 1
            raise AccountUnverified("account not verified")

    def place(self, req: OrderRequest) -> BrokerOrder:
        self._gate()
        for f in self.on_place:
            f(req)
        if self.rate_limit_places > 0:  # Alpaca's 429: refused, but the gateway cannot know that
            self.rate_limit_places -= 1
            raise TransportError("HTTP 429")
        if self.local_budget_refusals > 0:
            self.local_budget_refusals -= 1
            raise RateLimited("local budget")
        mode, self.fail_next_place = self.fail_next_place, None
        if mode == "never_arrived":
            raise TransportError("timeout")
        if req.client_order_id in self.by_cid:
            raise DuplicateOrder(422, "client_order_id must be unique")
        if req.side == "sell":
            if self.refuse_all_sells:
                raise BrokerRejected(403, "refused")
            if req.type in self.refuse_stop_types:
                raise BrokerRejected(422, "order type refused")
            if self.wash_trade and self._washes(req):
                raise BrokerRejected(403, "potential wash trade")
            q = self.pos.get(req.symbol, [0])[0]
            committed = sum(
                r.qty - r.filled
                for r in self.orders.values()
                if r.symbol == req.symbol and r.side == "sell" and statuses.can_fill(r.status) and r.status != "held"
            )
            if req.qty > q - committed:
                raise BrokerRejected(403, "insufficient qty available")
        r = Rec(
            self._id(),
            req.client_order_id,
            req.symbol,
            req.side,
            req.qty,
            req.type,
            req.tif,
            req.limit_price,
            req.stop_price,
            req.asset_class,
            submitted_at=self.now(),
            lag=self.lookup_lag,
            hidden=self.hide_new,
        )
        self.orders[r.id] = r
        self.by_cid[r.cid] = r.id
        self.placed.append(r.cid)
        if req.stop_loss is not None:
            gid = f"g-{r.id}"
            r.order_class, r.group_id, r.group_role = "oto", gid, "entry"
            leg = Rec(
                self._id(),
                f"uuid-{r.id}",
                req.symbol,
                "sell",
                req.qty,
                "stop_limit" if req.stop_loss.limit_price is not None else "stop",
                "gtc",
                req.stop_loss.limit_price,
                req.stop_loss.stop_price,
                req.asset_class,
                status="held",
                order_class="oto",
                group_id=gid,
                group_role="stop_loss",
                parent=r.id,
                submitted_at=self.now(),
            )
            self.orders[leg.id] = leg
            self.by_cid[leg.cid] = leg.id
            r.legs.append(leg.id)
        if mode == "lost_response":
            raise TransportError("response lost")
        if mode == "429_placed":  # answered 429 although it was placed (E5)
            raise TransportError("HTTP 429")
        if mode == "403_placed":  # an undocumented refusal although it was placed (re-review E5)
            raise BrokerRejected(403, "forbidden")
        if mode == "5xx":
            raise TransportError("HTTP 503")
        return self.view(r)

    def cancel(self, broker_order_id: str, *, protective: bool = True) -> None:
        self._gate()
        r = self.orders.get(broker_order_id)
        if r is None or not statuses.can_fill(r.status):
            return
        if self.slow_cancel:
            self.pending_cancel.add(r.id)
            return
        self._cancel_now(r)

    def _cancel_now(self, r: Rec) -> None:
        if not statuses.can_fill(r.status):
            return
        r.status = "canceled"
        group = [x for x in self.orders.values() if r.group_id and x.group_id == r.group_id and x.id != r.id]
        for x in group:  # cancelling one order of an OTO cancels the group
            if statuses.can_fill(x.status):
                x.status = "canceled"

    def settle(self) -> None:
        for oid in list(self.pending_cancel):
            self._cancel_now(self.orders[oid])
        self.pending_cancel.clear()

    def fills(self, date: dt.date) -> list[Fill]:
        self._reads()
        return [f for f in self.fill_log if f.at.date() == date]

    def calendar(self, start: dt.date, end: dt.date) -> list[dict[str, str]]:
        self._reads()
        from doubles.rig import calendar

        cal, out = calendar(), []
        d = start
        while d <= end:
            if cal.covers(d) and (sess := cal.session_for(d)) is not None:
                out.append(
                    {"date": d.isoformat(), "open": sess.open.strftime("%H:%M"), "close": sess.close.strftime("%H:%M")}
                )
            d += dt.timedelta(days=1)
        return out

    def relay(self, path: str, params: dict[str, str]) -> object:
        self._reads()
        self.relayed.append((path, dict(params)))
        if path == "/v2/calendar":
            return self.calendar(dt.date.fromisoformat(params["start"]), dt.date.fromisoformat(params["end"]))
        if path == "/v2/clock":
            c = self.clock()
            return {
                "timestamp": c.timestamp.isoformat(),
                "is_open": True,
                "next_open": c.next_open.isoformat(),
                "next_close": c.next_close.isoformat(),
            }
        if path == "/v2/options/contracts":
            return {"option_contracts": [{"symbol": "ABC261204C00020000"}], "next_page_token": None}
        return [{"symbol": "ABC", "status": "active"}]

    def option_penny(self, symbol: str) -> bool | None:
        """As `AlpacaBroker.option_penny`: the record's `ppind` when it is a bool, else None; never raises."""
        self._count("option_penny")
        self.penny_reads.append(symbol)
        if self.penny_unknown > 0:
            self.penny_unknown -= 1
            return None
        v = self.ppind.get(symbol)
        return v if isinstance(v, bool) else None

    def position(self, symbol: str) -> Position | None:
        self._count("position")
        self._reads()
        return next((p for p in self.positions() if p.symbol == symbol), None)

    def cash_flows(self, date: dt.date) -> Decimal:
        self._reads()
        return self.flows

    def option_events(self, date: dt.date) -> list[dict[str, str]]:
        self._reads()
        return list(self.nta)

    def do_not_exercise(self, contract: str) -> None:
        self._gate()
        self.dne.append(contract)

    # ---- the market ------------------------------------------------------------------------------------------
    def rec(self, ref: str) -> Rec:
        return self.orders[self.by_cid.get(ref, ref)]

    def fill(self, ref: str, price: Decimal | str | float, qty: int | None = None) -> None:
        r = self.rec(ref)
        px = Decimal(str(price))
        n = r.qty - r.filled if qty is None else min(qty, r.qty - r.filled)
        if n <= 0 or not statuses.can_fill(r.status) or r.status == "held":
            raise AssertionError(f"cannot fill {r.id} in {r.status}")
        r.avg = ((r.avg or Decimal(0)) * r.filled + px * n) / (r.filled + n)
        r.filled += n
        r.filled_at = self.now()
        r.status = "filled" if r.filled == r.qty else "partially_filled"
        q, avg, _ = self.pos.get(r.symbol, [0, Decimal(0), r.asset])
        if r.side == "buy":
            avg = (avg * q + px * n) / (q + n)
            q += n
        else:
            q -= n
        self.pos[r.symbol] = [q, avg, r.asset]
        self.fill_log.append(Fill(r.id, r.symbol, r.side, n, px, self.now(), f"a-{len(self.fill_log)}"))
        if r.status == "filled":
            for leg_id in r.legs:
                leg = self.orders[leg_id]
                if leg.status == "held":
                    leg.status = "new"

    def stop_leg(self, parent_ref: str) -> Rec:
        return self.orders[self.rec(parent_ref).legs[0]]

    def working(self, symbol: str, side: str = "sell") -> list[Rec]:
        return [
            r for r in self.orders.values() if r.symbol == symbol and r.side == side and statuses.can_fill(r.status)
        ]

    def resting_stops(self, symbol: str) -> list[Rec]:
        return [r for r in self.working(symbol) if r.type in ("stop", "stop_limit") and r.status != "held"]

    def held_qty(self, symbol: str) -> int:
        return int(self.pos.get(symbol, [0])[0])
