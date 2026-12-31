# Ported from trading-lab-research@96b66c09 src/wt/brokers/alpaca_paper.py (+ alpaca_options_paper.py, alpaca_read.py); changes: one LIVE adapter for stocks and options, host from core, no redirects, bounded reads, sends once.
"""The Alpaca Trading API. The only broker adapter that ships.

  * The host comes from `quantdesk_core.config.base_url_for(env)`, for the environment the owner's account policy
    names (D-032). This package holds no broker host of its own (audit M1) and never compares the env.
  * Redirects are refused (`follow_redirects=False`): a redirect would carry the key headers to another host (M6). A
    3xx on a send is an unknown outcome, resolved by id like a timeout.
  * Reads are retried a bounded number of times on a transport error, a 5xx or a 429. A send is tried exactly once.
  * Statuses are kept as given (M2). Prices go out on the broker's tick grid (M3). Lists are paged to the end (M3).
  * Positions carry the broker's `qty_available`; exits are sized from it.
  * The PDT fields are never read: the rule is retired and the fields are gone from the account object (M5).
  * Nothing is sent until this instance has read the account and the owner's policy finds no fault with its number
    (QD-DEC-0005): `_send` refuses with `AccountUnverified` before the budget and before any request. The first read
    of `/v2/account` (at start, or a poll's) decides it; a number the policy refuses is kept (`account_refused`) and
    nothing is ever sent by this instance.

The key pair is held as `SecretStr` and only ever placed in the two request headers.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from urllib.parse import quote

import httpx
from pydantic import SecretStr
from quantdesk_core.clock import parse_ts
from quantdesk_core.config import Environment, Host, base_url_for, internal_proxy_url
from quantdesk_core.errors import FailClosedError

from quantdesk_execution.broker.base import (
    CALL_CONNECT_S,
    CALL_READ_S,
    LOCAL_BUDGET,
    RELAY_PATHS,
    AccountUnverified,
    BrokerError,
    BrokerRejected,
    DuplicateOrder,
    FillRows,
    OrderRows,
    PositionRows,
    RateLimited,
    TransportError,
)
from quantdesk_execution.broker.budget import CLOSING_CALLS, SEND_RESERVE, BudgetExhausted, Pool, RateBudget
from quantdesk_execution.broker.lines import ProxyTransport
from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.types import (
    Account,
    AssetClass,
    BrokerClock,
    BrokerOrder,
    Fill,
    OrderRequest,
    Position,
    Side,
)

TIMEOUT: Final = httpx.Timeout(CALL_READ_S, connect=CALL_CONNECT_S)
# P-CAL: the calendar is fetched from the poll, under the gateway lock. Its answer is small and is only ever a
# refresh or a retry, so it gets 3 s in all (1 to connect, 2 to answer) and never holds a submit or a flatten longer.
CALENDAR_TIMEOUT: Final = httpx.Timeout(2.0, connect=1.0)
BACKOFF_MAX_S: Final = 60.0
PAGE: Final = 500
ACTIVITY_PAGE: Final = 100
MAX_PAGES: Final = 200  # a runaway pager is a broker fault, not a reason to loop for ever
# QD-DEC-0005: the start's account check, at most this many reads this far apart (about 30 s in all)
VERIFY_TRIES: Final = 3
VERIFY_WAIT_S: Final = 15.0


def _dec(x: object) -> Decimal | None:
    if x is None or x == "":
        return None
    try:
        d = Decimal(str(x))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _level(x: object) -> int | None:
    """An options level (F5): a whole number, or None for anything else, so the account check fails closed."""
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    if isinstance(x, str):
        try:
            return int(x, 10) if x.isascii() else None
        except ValueError:
            return None
    return None


def _int(x: object) -> int:
    d = _dec(x)
    return int(d) if d is not None else 0


def _ts(x: object) -> dt.datetime | None:
    if not isinstance(x, str) or not x:
        return None
    try:
        return parse_ts(x)
    except FailClosedError:
        return None


def _retry_after(r: httpx.Response) -> float:
    for h in ("retry-after", "x-ratelimit-reset"):
        v = r.headers.get(h)
        if v and v.isdigit():
            n = float(v)
            return n - time.time() if n > 1e9 else n
    return 5.0


ONE_ORDER: Final = "/v2/orders/"  # one order by its broker id
BY_OUR_ID: Final = "/v2/orders:by_client_order_id"  # one order by our own id
PROTECTIVE_RETRY_S: Final = 2.0
PRESSED_RETRY_S: Final = 8.0  # the same with no routine call left: one stuck order never uses up the calls of a close
ORDER_PAUSE_KEPT_S: Final = 600.0  # an order's own pause is forgotten this long after its last failure


def parse_order(o: Mapping[str, Any]) -> BrokerOrder:
    side: Side = "buy" if o.get("side") == "buy" else "sell"
    legs = tuple(parse_order(x) for x in (o.get("legs") or []) if isinstance(x, Mapping))
    return BrokerOrder(
        id=str(o.get("id", "")),
        client_order_id=str(o.get("client_order_id", "")),
        symbol=str(o.get("symbol", "")),
        side=side,
        qty=_int(o.get("qty")),
        filled_qty=_int(o.get("filled_qty")),
        type=str(o.get("type") or o.get("order_type") or ""),
        limit_price=_dec(o.get("limit_price")),
        stop_price=_dec(o.get("stop_price")),
        tif=str(o.get("time_in_force", "")),
        status=str(o.get("status", "")),
        order_class=str(o.get("order_class") or ""),
        filled_avg_price=_dec(o.get("filled_avg_price")),
        group_id=str(o["group_id"]) if o.get("group_id") else None,
        group_role=str(o["group_role"]) if o.get("group_role") else None,
        legs=legs,
        submitted_at=_ts(o.get("submitted_at")),
        raw=dict(o),
    )


def parse_one(o: Mapping[str, Any], *, lots: bool = True) -> BrokerOrder:
    """The one order that was sent or asked for. One that does not say its id, its status, its lots or how many of them
    filled is no order (ValueError): read as it is, it could not be asked for again, would be neither working nor over, for
    nothing, or filled with nothing. A missing price is no reason (FP-2), and a status nobody knows is one that may still
    fill. `lots` False: `qty` is not asked for."""
    if not all(isinstance(o.get(k), str) and o[k] for k in ("id", "status")):
        raise ValueError("no order")
    qty, filled = _dec(o.get("qty")), _dec(o.get("filled_qty"))
    if filled is None or filled < 0 or (lots and (qty is None or qty <= 0)):
        raise ValueError("no order")
    return parse_order(o)


def _asset(x: object) -> AssetClass:
    return AssetClass.OPTION if x == "us_option" else AssetClass.STOCK


def parse_position(p: Mapping[str, Any]) -> Position:
    q = _int(p.get("qty"))
    if p.get("side") == "short" and q > 0:
        q = -q
    return Position(
        symbol=str(p.get("symbol", "")),
        qty=q,
        qty_available=_int(p.get("qty_available")),
        avg_entry_price=_dec(p.get("avg_entry_price")) or Decimal(0),
        current_price=_dec(p.get("current_price")),
        asset_class=_asset(p.get("asset_class")),
        broker_qty=_dec(p.get("qty")),
    )


def place_pool(req: OrderRequest) -> Pool:
    """The budget window an order's send is counted in: a buy is routine; a sell is protective, and a stop says so,
    because the last call a trade holds is kept for its stop (broker/budget.py)."""
    if req.side == "buy":
        return "routine"
    return "stop" if req.type in ("stop", "stop_limit") else "sell"


def order_body(req: OrderRequest) -> dict[str, Any]:
    """The JSON body for POST /v2/orders. Prices are put on the tick grid in the safe direction (see ticks).

    An option order says whether it opens or closes (`position_intent`): the desk holds long options only, so every
    option sell (stop, exit, flatten) closes a long, `sell_to_close`, and every option buy opens one, `buy_to_open`.
    A sell beyond what is held is then sent as a close, never as a short opening. Stock orders carry none."""

    def px(p: Decimal | None, direction: str) -> str | None:
        return None if p is None else str(to_tick(p, req.asset_class, "up" if direction == "up" else "down"))

    limit_dir = "down" if req.side == "buy" else "up"
    stop_dir = "up" if req.side == "sell" else "down"
    body: dict[str, Any] = {
        "symbol": req.symbol,
        "qty": str(req.qty),
        "side": req.side,
        "type": req.type,
        "time_in_force": req.tif,
        "client_order_id": req.client_order_id,
    }
    if req.position_intent is not None:
        body["position_intent"] = req.position_intent
    if req.limit_price is not None:
        body["limit_price"] = px(req.limit_price, limit_dir)
    if req.stop_price is not None:
        body["stop_price"] = px(req.stop_price, stop_dir)
    if req.stop_loss is not None:
        body["order_class"] = "oto"
        leg: dict[str, Any] = {"stop_price": px(req.stop_loss.stop_price, "up")}
        if req.stop_loss.limit_price is not None:
            leg["limit_price"] = px(req.stop_loss.limit_price, "down")
        body["stop_loss"] = leg
    return body


class AlpacaBroker:
    """The live Trading API. `transport` exists so tests can answer requests without a network; the host is fixed."""

    def __init__(
        self,
        key_id: SecretStr,
        secret: SecretStr,
        env: Environment,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        proxy: str | None = None,
        account_check: Callable[[str], list[str]],
        budget: RateBudget | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """`account_check` is the owner's policy for this gateway's account ref: the codes it refuses an account
        number with (`AccountPolicy.violations`), none for the policy's one account. Required: an adapter that cannot
        check its account sends nothing."""
        self._account_check = account_check
        self._verified = False
        self.account_refused: tuple[str, ...] = ()  # the policy's codes for the account this key opened
        self.base = base_url_for(env, Host.TRADING)  # raises ConfigError for anything that is not an Environment
        self.env = env  # D-032: the policy's; the trade stream is built for the same one
        self._sleep = sleep
        self.budget = budget or RateBudget(monotonic=monotonic)
        self._mono = monotonic
        self._backoff: dict[str, float] = {}
        self._next_try: dict[str, float] = {}
        self._down_since: dict[str, float] = {}
        self._one_run = False
        self._order_failed: dict[str, float] = {}  # an order's lookup -> when its last lookup failed
        self._c = httpx.Client(
            base_url=self.base,
            timeout=TIMEOUT,
            follow_redirects=False,
            transport=transport,
            trust_env=False,  # no SSL_CERT_*, .netrc or proxy from the environment near the live key (E25)
            mounts={"all://": ProxyTransport(internal_proxy_url(proxy))} if proxy is not None else None,
            headers={
                "APCA-API-KEY-ID": key_id.get_secret_value(),
                "APCA-API-SECRET-KEY": secret.get_secret_value(),
                "Accept": "application/json",
            },
        )

    def close(self) -> None:
        self._c.close()

    # ---- plumbing ------------------------------------------------------------------------------------------------
    def _endpoint(self, path: str, params: Mapping[str, Any] | None = None) -> str:
        if path.startswith(ONE_ORDER):
            return path  # each order its own (C3-P1): one that cannot be read holds back neither the lists nor another
        if path == BY_OUR_ID:  # and by our own id the same (LO-3)
            return f"{path}?{(params or {}).get('client_order_id', '')}"
        parts = path.split("/")
        return "/".join(parts[:3]) if len(parts) > 2 else path

    def _paused_until(self, ep: str, pool: Pool) -> float:
        """A stop's or a sell's own lookup never waits longer than PROTECTIVE_RETRY_S after it failed (C3-P2): it is
        what confirms a cancel, and until then its lots have neither a stop nor a sell. With no routine call left and
        no cancel of its own to confirm, PRESSED_RETRY_S (LO-4)."""
        until = self._next_try.get(ep, 0.0)
        if pool == "priority" and ep.startswith((ONE_ORDER, BY_OUR_ID)):
            wait = PRESSED_RETRY_S if self.budget.pressed() else PROTECTIVE_RETRY_S
            return min(until, self._order_failed.get(ep, 0.0) + wait)
        return until

    @contextmanager
    def one_run(self) -> Iterator[None]:
        """Inside, the reads are those of the end-of-day run, which asks each thing at most twice and does its own
        waiting: neither the back-off nor a 429's cool-down of an earlier read refuses one unsent. They have the
        usual time to answer and are counted by the budget as ever. The serving gateway never asks this way."""
        self._one_run = True
        try:
            yield
        finally:
            self._one_run = False

    def outage_s(self) -> float:
        """How long the broker has been unreachable (or answering 5xx) on any endpoint; 0 when it is not."""
        now = self._mono()
        return max((now - since for since in self._down_since.values()), default=0.0)

    def _read(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        none_on_404: bool = False,
        pool: Pool = "routine",
        timeout: httpx.Timeout = TIMEOUT,
    ) -> Any:
        """One attempt. A transport error or a 5xx starts a per-endpoint exponential back-off (2 s doubling to 60 s,
        stack-run D5): until it ends, reads of that endpoint fail at once without opening a connection. Every attempt,
        failed or not, is counted by the budget."""
        ep = self._endpoint(path, params)
        now = self._mono()
        if self._one_run:
            pool = "priority"  # no cool-down holds it
        elif now < self._paused_until(ep, pool):
            raise TransportError("BACKING_OFF")
        try:
            self.budget.take(pool)
        except BudgetExhausted as e:
            raise TransportError("RATE_BUDGET") from e
        try:
            r = self._c.get(path, params=dict(params or {}), timeout=timeout)
        except httpx.HTTPError as e:
            self._failed(ep)
            none_came = isinstance(e, httpx.TransportError)
            raise TransportError(e.__class__.__name__, no_answer=none_came) from e
        if r.is_redirect:
            raise TransportError("REDIRECT_REFUSED")
        if r.status_code >= 500:
            self._failed(ep)
            raise TransportError(f"HTTP {r.status_code}", no_answer=True)
        self._ok(ep)
        if r.status_code == 404 and none_on_404:
            return None
        if r.status_code == 429:  # never retried at once: the budget cools down, the next poll asks again
            self.budget.cool_down(_retry_after(r))
            raise TransportError("HTTP 429", no_answer=True)
        if r.status_code >= 300:
            raise BrokerRejected(r.status_code, "read refused")
        try:
            return r.json()
        except ValueError as e:
            raise TransportError("BAD_JSON") from e

    def _failed(self, ep: str) -> None:
        now = self._mono()
        step = min(self._backoff.get(ep, 1.0) * 2, BACKOFF_MAX_S)
        self._backoff[ep] = step
        self._next_try[ep] = now + step
        if not ep.startswith((ONE_ORDER, BY_OUR_ID)):
            self._down_since.setdefault(ep, now)  # an outage is a list or the account unread, not one order (C3-P3)
            return
        self._order_failed[ep] = now
        for old in [x for x, at in self._order_failed.items() if now - at > ORDER_PAUSE_KEPT_S]:
            self._ok(old)  # finished, or read some other way: nobody asks about it any more

    def _ok(self, ep: str) -> None:
        self._backoff.pop(ep, None)
        self._next_try.pop(ep, None)
        self._down_since.pop(ep, None)
        self._order_failed.pop(ep, None)

    # ---- the account check (QD-DEC-0005) ---------------------------------------------------------------------------
    @property
    def account_verified(self) -> bool:
        """This instance read the account and the policy found nothing wrong with its number. Never inherited: a new
        process, and each job, starts unverified."""
        return self._verified and not self.account_refused

    def _check(self, number: str) -> None:
        if self._verified or self.account_refused:
            return  # decided once: a refusal is never undone by a later read, nor a pass re-asked
        codes = tuple(self._account_check(number))
        if codes:
            self.account_refused = codes
        else:
            self._verified = True

    def verify_account(self) -> bool:
        """The start's check: up to VERIFY_TRIES reads of the account, VERIFY_WAIT_S apart. True when verified. False
        when the account could not be read (the caller stays unverified, or a job exits refused) or when the policy
        refused it (`account_refused` holds the codes; the caller refuses to start)."""
        for i in range(VERIFY_TRIES):
            if i:
                self._sleep(VERIFY_WAIT_S)
            try:
                self.account()
            except BrokerError:  # unreachable, 5xx, 429, or 401/403 (a key the host does not know): not read
                continue
            return self.account_verified
        return False

    # ---- reads ---------------------------------------------------------------------------------------------------
    def account(self) -> Account:
        a = self._read("/v2/account")
        if not isinstance(a, Mapping):
            raise TransportError("BAD_ACCOUNT")
        eq, last = _dec(a.get("equity")), _dec(a.get("last_equity"))
        if eq is None or last is None or not a.get("account_number"):
            raise TransportError("BAD_ACCOUNT")
        self._check(str(a["account_number"]))
        return Account(
            account_number=str(a["account_number"]),
            equity=eq,
            last_equity=last,
            buying_power=_dec(a.get("buying_power")) or Decimal(0),
            options_buying_power=_dec(a.get("options_buying_power")) or Decimal(0),
            trading_blocked=bool(a.get("trading_blocked")),
            account_blocked=bool(a.get("account_blocked")),
            status=str(a.get("status", "")),
            regt_buying_power=_dec(a.get("regt_buying_power")),
            maintenance_margin=_dec(a.get("maintenance_margin")),
            last_maintenance_margin=_dec(a.get("last_maintenance_margin")),
            multiplier=a["multiplier"] if isinstance(a.get("multiplier"), str) else None,
            shorting_enabled=a["shorting_enabled"] if isinstance(a.get("shorting_enabled"), bool) else None,
            options_approved_level=_level(a.get("options_approved_level")),
            options_trading_level=_level(a.get("options_trading_level")),
        )

    def clock(self) -> BrokerClock:
        c = self._read("/v2/clock", timeout=CALENDAR_TIMEOUT)  # read inside the poll: it cannot hold it for long
        ts, no, nc = (
            _ts(c.get(k)) if isinstance(c, Mapping) else None for k in ("timestamp", "next_open", "next_close")
        )
        if ts is None or no is None or nc is None or not isinstance(c, Mapping):
            raise TransportError("BAD_CLOCK")
        return BrokerClock(timestamp=ts, is_open=bool(c.get("is_open")), next_open=no, next_close=nc)

    def positions(self, pool: Pool = "routine") -> list[Position]:
        raw = self._read("/v2/positions", pool=pool)
        if not isinstance(raw, list):
            raise TransportError("BAD_POSITIONS")
        rows = PositionRows(parse_position(p) for p in raw if isinstance(p, Mapping))
        rows.malformed = len(raw) - sum(1 for p in rows if p.broker_qty is not None)
        return rows

    def _paged_orders(self, params: dict[str, Any], pool: Pool = "routine") -> list[BrokerOrder]:
        out = OrderRows()
        q = {**params, "limit": PAGE, "direction": "asc", "nested": "false"}
        for n in range(MAX_PAGES):
            try:
                raw = self._read("/v2/orders", q, pool=pool)
            except TransportError as e:
                if n and pool == "priority" and e.args[:1] == ("RATE_BUDGET",):  # RL-1: pages were sent: that is a try
                    raise TransportError("PAGES_NOT_READ") from e
                raise
            if not isinstance(raw, list):
                raise TransportError("BAD_ORDERS")
            try:
                page = [parse_order(o) for o in raw if isinstance(o, Mapping)]
            except (ValueError, AttributeError, TypeError) as e:  # a row that is no order: the list is not read
                raise TransportError("BAD_ORDERS") from e
            named = [o.get("client_order_id") for o in raw if isinstance(o, Mapping)]
            out.malformed += len(raw) - sum(1 for cid in named if cid and isinstance(cid, str))
            out += page
            if len(raw) < PAGE:
                return out
            q = {k: v for k, v in q.items() if k not in ("after", "until")}
            q["after_order_id"] = page[-1].id
        raise TransportError("PAGING_RUNAWAY")

    def open_orders(self) -> list[BrokerOrder]:
        return self._paged_orders({"status": "open"})

    def closing_reads(self) -> tuple[list[BrokerOrder], list[Position]]:
        """Both or neither: one that would be refused unsent (its endpoint's pause, no call free) is refused before the
        other is sent, so BACKING_OFF and RATE_BUDGET here say that nothing went out (LO-13)."""
        if any(self._mono() < self._paused_until(ep, "priority") for ep in ("/v2/orders", "/v2/positions")):
            raise TransportError("BACKING_OFF")
        if not self.budget.room(CLOSING_CALLS + SEND_RESERVE):
            raise TransportError("RATE_BUDGET")
        return self._paged_orders({"status": "open"}, "priority"), self.positions("priority")

    def orders_since(self, after: dt.datetime, *, priority: bool = False) -> list[BrokerOrder]:
        q = {"status": "all", "after": after.astimezone(dt.UTC).isoformat()}
        return self._paged_orders(q, "priority" if priority else "routine")

    def get_by_client_id(self, client_order_id: str, *, priority: bool = False) -> BrokerOrder | None:
        o = self._read(
            BY_OUR_ID,
            {"client_order_id": client_order_id},
            none_on_404=True,
            pool="priority" if priority else "lookup",
        )
        return self._asked_for(o, "client_order_id", client_order_id)

    def get(self, broker_order_id: str, *, priority: bool = False) -> BrokerOrder | None:
        o = self._read(
            f"/v2/orders/{quote(broker_order_id, safe='')}",
            {"nested": "true"},
            none_on_404=True,
            pool="priority" if priority else "lookup",
        )
        return self._asked_for(o, "id", broker_order_id)

    @staticmethod
    def _asked_for(o: Any, key: str, asked: str) -> BrokerOrder | None:
        """The order a lookup asked for. An answer that is another order, or none, says nothing about the one that was
        asked for (LO-5): it is an unread answer, never a stop that ended or a fill. The read by the broker's id is good
        without `qty`: a close needs from it only how the stop ended, and must not wait for more."""
        if o is None:
            return None
        if not isinstance(o, Mapping) or str(o.get(key, "")) != asked:
            raise TransportError("ANOTHER_ORDER")
        try:
            return parse_one(o, lots=key != "id")
        except (ValueError, AttributeError, TypeError) as e:  # its id is right and the rest is no order
            raise TransportError("BAD_ORDER") from e

    def fills(self, date: dt.date) -> list[Fill]:
        out = FillRows()
        q: dict[str, Any] = {"date": date.isoformat(), "direction": "asc", "page_size": ACTIVITY_PAGE}
        for _ in range(MAX_PAGES):
            raw = self._read("/v2/account/activities/FILL", q)
            if not isinstance(raw, list):
                raise TransportError("BAD_ACTIVITIES")
            for a in raw:
                if not isinstance(a, Mapping):
                    raise TransportError("BAD_ACTIVITY")
                at, px = _ts(a.get("transaction_time")), _dec(a.get("price"))
                if at is None or px is None:
                    raise TransportError("BAD_ACTIVITY")
                n = _dec(a.get("qty"))
                if n is None or n <= 0 or n != n.to_integral_value():
                    out.malformed += 1
                out.append(
                    Fill(
                        order_id=str(a.get("order_id", "")),
                        symbol=str(a.get("symbol", "")),
                        side=str(a.get("side", "")),
                        qty=_int(a.get("qty")),
                        price=px,
                        at=at,
                        activity_id=str(a.get("id", "")),
                    )
                )
            if len(raw) < ACTIVITY_PAGE:
                return out
            q["page_token"] = str(raw[-1].get("id", ""))
        raise TransportError("PAGING_RUNAWAY")

    def cash_flows(self, date: dt.date) -> Decimal:
        raw = self._read(
            "/v2/account/activities", {"activity_types": "CSD,CSW", "date": date.isoformat(), "page_size": 100}
        )
        if not isinstance(raw, list):
            raise TransportError("BAD_ACTIVITIES")
        return sum((_dec(a.get("net_amount")) or Decimal(0) for a in raw if isinstance(a, Mapping)), Decimal(0))

    def option_events(self, date: dt.date) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        q: dict[str, Any] = {
            "activity_types": "OPEXC,OPASN,OPEXP,OPTRD",
            "date": date.isoformat(),
            "direction": "asc",
            "page_size": ACTIVITY_PAGE,
        }
        for _ in range(MAX_PAGES):
            raw = self._read("/v2/account/activities", q)
            if not isinstance(raw, list):
                raise TransportError("BAD_ACTIVITIES")
            for a in raw:
                if isinstance(a, Mapping):
                    out.append(
                        {
                            "type": str(a.get("activity_type", "")),
                            "symbol": str(a.get("symbol", "")),
                            "qty": str(a.get("qty", "0")),
                        }
                    )
            if len(raw) < ACTIVITY_PAGE:
                return out
            q["page_token"] = str(raw[-1].get("id", ""))
        raise TransportError("PAGING_RUNAWAY")

    def relay(self, path: str, params: dict[str, str]) -> object:
        if path not in RELAY_PATHS:
            raise BrokerRejected(None, "not a relayed route")
        return self._read(path, params, pool="relay")

    def position(self, symbol: str) -> Position | None:
        """One fresh position read before a sell (review B d). None when the account holds none (404). FW-2: an answer
        without a quantity that reads as a number is a failed read, never "0 held"."""
        try:
            p = self._read(f"/v2/positions/{quote(symbol, safe='')}", pool="protect")
        except BrokerRejected as e:
            if e.status == 404:
                return None
            raise
        got = parse_position(p) if isinstance(p, Mapping) else None
        if got is None or got.broker_qty is None:
            raise TransportError("BAD_POSITION")
        return got

    def calendar(self, start: dt.date, end: dt.date) -> list[dict[str, str]]:
        raw = self._read("/v2/calendar", {"start": start.isoformat(), "end": end.isoformat()}, timeout=CALENDAR_TIMEOUT)
        if not isinstance(raw, list) or not raw:  # no 56-day span is without a session: an empty answer is not one
            raise TransportError("BAD_CALENDAR")
        out = []
        for r in raw:
            if not isinstance(r, Mapping) or not all(isinstance(r.get(k), str) for k in ("date", "open", "close")):
                raise TransportError("BAD_CALENDAR")
            out.append({"date": r["date"], "open": r["open"][:5], "close": r["close"][:5]})
        return out

    # ---- sends (never retried) -----------------------------------------------------------------------------------
    def _send(
        self, method: str, path: str, body: Mapping[str, Any] | None = None, pool: Pool = "protect"
    ) -> httpx.Response:
        if not self.account_verified:  # QD-DEC-0005: before the budget and before any request
            raise AccountUnverified("account not verified")
        try:
            self.budget.take(pool)
        except BudgetExhausted as e:
            raise RateLimited(LOCAL_BUDGET) from e  # not sent at all: nothing to resolve
        try:
            r = self._c.request(method, path, json=dict(body) if body is not None else None)
        except httpx.HTTPError as e:
            raise TransportError(e.__class__.__name__) from e
        if r.is_redirect:
            raise TransportError("REDIRECT_REFUSED")
        return r

    def place(self, req: OrderRequest) -> BrokerOrder:
        r = self._send("POST", "/v2/orders", order_body(req), place_pool(req))
        if r.status_code < 300:
            try:
                return parse_one(r.json())
            except (ValueError, AttributeError, TypeError) as e:  # not JSON, or JSON that is no order
                raise TransportError("BAD_JSON") from e
        msg = r.text[:200]
        if r.status_code == 429:
            self.budget.cool_down(_retry_after(r))
            raise TransportError("HTTP 429")  # E5: "not processed" is unverified, so it is resolved by id
        if r.status_code == 422 and "client_order_id" in msg.lower():
            raise DuplicateOrder(422, msg)
        if 400 <= r.status_code < 500:
            raise BrokerRejected(r.status_code, msg)
        raise TransportError(f"HTTP {r.status_code}")

    def cancel(self, broker_order_id: str, *, protective: bool = True) -> None:
        pool: Pool = "cancel" if protective else "entry_cancel"
        r = self._send("DELETE", f"/v2/orders/{quote(broker_order_id, safe='')}", pool=pool)
        if r.status_code < 300 or r.status_code in (404, 422):  # 422: no longer cancelable (already terminal)
            return
        if r.status_code == 429:
            raise RateLimited("cancel")
        raise TransportError(f"HTTP {r.status_code}")

    def do_not_exercise(self, contract: str) -> None:
        r = self._send("POST", f"/v2/positions/{quote(contract, safe='')}/do-not-exercise")
        if r.status_code < 300:
            return
        if 400 <= r.status_code < 500:
            raise BrokerRejected(r.status_code, "dne refused")
        raise TransportError(f"HTTP {r.status_code}")
