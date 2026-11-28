"""The gateway: arming, intents, the poll loop, and the disarm rules, around one lock.

Every public method takes `self.lock`, so an intent and a poll never interleave. One gateway process runs per
account (the lease, H2, and a host-local process lock).

Arming (plan section 4). The owner's arm record is read from quantdesk-api (`GET /control/state`, `arm_source`). It is accepted only when every
pre-arm check passes: the journal chain verifies, no end-of-day reconcile block exists, the vendored contracts match
their lock and core's, the lease is held, reconciliation is clean, the calendar covers today, and the broker account
is the one the record names. Each later poll re-checks the account and the window. Any of these DISARMS for the rest
of the session: a latch, a journal failure, a reconcile mismatch, clock skew over 2 s, lost data entitlement, a
contract-hash mismatch. Disarmed means close and cancel only; exits and protection carry on.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from quantdesk_core import contracts, ledger
from quantdesk_core.clock import Calendar, ClockError, SkewMonitor, et, is_expiry_day, occ_expiry, to_utc_iso
from quantdesk_core.config import Environment
from quantdesk_core.errors import FailClosedError
from quantdesk_core.ids import (
    IdError,
    canonical_json,
    client_order_id,
    compare_terms,
    parse_intent_id,
    verify_intent_id,
)
from quantdesk_core.safety import AccountPolicy, ArmingError, ArmingRecord, DisarmReason, arming_violations

from quantdesk_execution.broker.base import Broker, TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.kill.controller import Heartbeats, KillController
from quantdesk_execution.lease.lease import Lease
from quantdesk_execution.oms.manager import OMS, QuoteSource
from quantdesk_execution.oms.sender import EntryJournalRefused
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.journal import Journal, JournalError
from quantdesk_execution.protect.stocks import entry_request
from quantdesk_execution.reconcile import eod
from quantdesk_execution.reconcile.expiry import expiring_today
from quantdesk_execution.reconcile.poll import reconcile
from quantdesk_execution.risk import guard
from quantdesk_execution.risk.latches import Latches
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.types import Account, AssetClass, BrokerOrder, OrderRequest, Position, StopLoss

STALE_VIEW_S = 10.0


@dataclass
class Result:
    status: str  # accepted | refused | duplicate
    codes: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    def doc(self) -> dict[str, Any]:
        return {"status": self.status, "codes": self.codes, **self.detail}


class MarketView(Protocol):
    """What the gateway needs from market data besides quotes."""

    def market_halt(self) -> bool: ...

    def calendar(self) -> Calendar | None: ...


class Gateway:
    def __init__(
        self,
        *,
        broker: Broker,
        oms: OMS,
        journal: Journal,
        lease: Lease,
        quotes: QuoteSource,
        market: MarketView,
        policy: AccountPolicy,
        account_ref: str,
        engines: tuple[str, ...],
        data_dir: Path,
        kill_root: Path,
        arm_source: Callable[[], Mapping[str, Any] | None],
        latches: Latches,
        page: Callable[[str], None],
        now: Callable[[], dt.datetime],
        limits: Limits | None = None,
        heartbeats: Heartbeats | None = None,
        skew: SkewMonitor | None = None,
        contracts_ok: Callable[[], bool] | None = None,
        report_disarm: Callable[[Mapping[str, Any]], bool] | None = None,
        arrival: Callable[[str, str | None, str | None], bool] | None = None,
    ) -> None:
        self.b, self.oms, self.j, self.lease, self.quotes, self.market = broker, oms, journal, lease, quotes, market
        self.policy, self.account_ref, self.engines = policy, account_ref, engines
        self.data_dir, self.arm_source, self.latches, self.page, self.now = data_dir, arm_source, latches, page, now
        self.report_disarm, self.arrival = report_disarm, arrival
        self.arm_source_ok = False
        self._relay_lock = threading.Lock()
        self._relay: dict[str, tuple[dt.datetime, Any]] = {}
        self.lim: Limits = limits or Limits()
        self.hb = heartbeats or Heartbeats(self.lim.heartbeat_max_s)
        self.kill = KillController(kill_root, oms, page, self.hb)
        self.skew = skew or SkewMonitor()
        self.contracts_ok = contracts_ok or _contracts_ok
        self.lock = threading.RLock()
        self.arming: ArmingRecord | None = None
        self.arm_seen: str | None = None
        self.disarmed: dict[str, str] = {}
        self.arm_refused: list[str] = []
        self.intents: dict[str, dict[str, Any]] = {}
        self.calendar: Calendar | None = None
        self.reconcile_clean = False
        self.reconcile_codes: list[str] = []
        self.last_view: dt.datetime | None = None
        self.positions: dict[str, Position] = {}
        self.open_orders: list[BrokerOrder] = []
        self.market_halt = True
        self.stream_healthy = False
        self._paged: set[str] = set()
        j_on_fail = journal._on_failure
        if j_on_fail is None:
            journal._on_failure = lambda why: self.disarm(DisarmReason.JOURNAL_FAILURE)
        self._replay()

    # ---- start ---------------------------------------------------------------------------------------------------
    def _replay(self) -> None:
        recs = self.j.records() if self.j.path.exists() else []
        self.oms.s.ob.replay(recs)
        for r in recs:
            if r.get("schema") == "quantdesk/intent@1":
                self.intents[r["intent_id"]] = {k: v for k, v in r.items() if k != ledger.CHAIN_KEY}

    def _page_once(self, code: str) -> None:
        if code not in self._paged:
            self._paged.add(code)
            self.page(code)

    # ---- arming --------------------------------------------------------------------------------------------------
    def armed(self) -> bool:
        return self.arming is not None and not self.disarmed

    def disarm(self, reason: DisarmReason | str) -> None:
        with self.lock:
            code = str(reason)
            if code in self.disarmed:
                return
            self.disarmed[code] = to_utc_iso(self.now())
            self._marker(False)
            self.page(f"DISARMED_{code}")
            rec = {
                "schema": "quantdesk/control@1",
                "type": "disarm",
                "account_ref": self.account_ref,
                "reason_code": code if code in DisarmReason.__members__ else "OWNER",
                "actor": "execution",
                "ts": to_utc_iso(self.now()),
            }
            try:
                self.j.append(rec)
            except JournalError:
                pass
            if self.report_disarm is not None and not self.report_disarm(rec):
                self._page_once("DISARM_REPORT_FAILED")  # the api shows armed until it hears; the gateway is not

    def _marker(self, on: bool) -> None:
        p = self.data_dir / "armed"
        try:
            if on:
                p.write_text(to_utc_iso(self.now()) + "\n", encoding="utf-8")
            else:
                p.unlink(missing_ok=True)
        except OSError:
            self._page_once("ARMED_MARKER_UNWRITABLE")

    def pre_arm_codes(self, rec: ArmingRecord, account: Account | None) -> list[str]:
        codes: list[str] = []
        if account is None:
            return ["ACCOUNT_UNREADABLE"]
        codes += arming_violations(rec, self.now(), account.account_number, Environment.LIVE, self.policy)
        if ledger.verify_chain(self.j.path):
            codes.append("JOURNAL_CHAIN_BROKEN")
        if not self.j.healthy:
            codes.append("JOURNAL_FAILURE")
        if eod.blocked(self.data_dir):
            codes.append("RECONCILE_BLOCK")
        if not self.contracts_ok():
            codes.append("CONTRACT_MISMATCH")
        if not self.lease.acquire():
            codes.append("LEASE_NOT_HELD")
        if not self.reconcile_clean:
            codes.append("RECONCILE_UNCLEAN")
        if self._session() is None and self.calendar is None:
            codes.append("CALENDAR_NOT_COVERED")
        if self.latches.active(self.ny_date()):
            codes.append("LATCHED")
        return codes

    def _read_arm(self, account: Account | None) -> None:
        try:
            doc = self.arm_source()
        except Exception:  # noqa: BLE001 — an arming source that cannot be read arms nothing: entries off
            self.arm_source_ok = False
            self._page_once("ARM_SOURCE_UNREACHABLE")
            return
        self.arm_source_ok = True
        if doc is None:
            if self.arming is not None:  # the owner disarmed through the api (or the window ended there)
                self.arming = None
                self._marker(False)
            return
        raw = canonical_json(dict(doc))
        if raw == self.arm_seen:
            return
        self.arm_seen = raw
        try:
            rec = ArmingRecord.from_dict(doc)
        except ArmingError:
            self.arm_refused = ["ARM_INVALID"]
            self._page_once("ARM_REFUSED")
            return
        if self.arming is not None and rec.issued_at <= self.arming.issued_at:
            return
        codes = self.pre_arm_codes(rec, account)
        if codes:
            self.arm_refused = codes
            self.page("ARM_REFUSED")
            return
        try:
            self.j.append(dict(doc))
        except JournalError:
            self.arm_refused = ["JOURNAL_FAILURE"]
            return
        self.arming, self.arm_refused, self.disarmed = rec, [], {}
        self._marker(True)

    # ---- time and calendar ---------------------------------------------------------------------------------------
    def ny_now(self) -> dt.datetime:
        return self.now().astimezone(et(dt.date(2000, 1, 1), "00:00").tzinfo)

    def ny_date(self) -> dt.date:
        return self.ny_now().date()

    def _session(self) -> Any:
        if self.calendar is None:
            return None
        try:
            return self.calendar.session_for(self.ny_date())
        except FailClosedError:
            return None

    def _calendar_ok(self) -> bool:
        if self.calendar is None:
            return False
        try:
            self.calendar.session_for(self.ny_date())
        except FailClosedError:
            return False
        return True

    # ---- the broker view -----------------------------------------------------------------------------------------
    def _view(self) -> Account | None:
        try:
            account = self.b.account()
            clock = self.b.clock()
            self.positions = {p.symbol: p for p in self.b.positions()}
            self.open_orders = self.b.open_orders()
        except TransportError:
            return None
        try:
            self.skew.observe(clock.timestamp, self.now())
        except ClockError:
            self.disarm(DisarmReason.CLOCK_SKEW)
        self.last_view = self.now()
        return account

    def view_fresh(self) -> bool:
        return self.last_view is not None and (self.now() - self.last_view).total_seconds() <= STALE_VIEW_S

    # ---- stream --------------------------------------------------------------------------------------------------
    def on_trade_update(self, u: TradeUpdate) -> None:
        with self.lock:
            ob = self.oms.s.ob
            cid = u.order.client_order_id if u.order.client_order_id in ob.legs else ob.by_broker_id.get(u.order.id)
            if cid is not None and ob.legs[cid].request.same_terms(u.order):
                ob.evidence(cid, u.order, "STREAM")

    def on_stream_state(self, up: bool) -> None:
        with self.lock:
            self.stream_healthy = up
            if up:
                self.oms.s.resolver.sweep()  # events sent while disconnected are not replayed: re-read by id

    # ---- the poll ------------------------------------------------------------------------------------------------
    def poll(self) -> None:
        with self.lock:
            lease_ok = self.lease.acquire()
            if self.calendar is None or not self._calendar_ok():
                self.calendar = self.market.calendar()
            self.market_halt = self.market.market_halt()
            account = self._view()
            self._read_arm(account)
            if not self.contracts_ok():
                self.disarm(DisarmReason.CONTRACT_MISMATCH)
            self.oms.s.resolver.sweep()
            if account is not None:
                for t in list(self.oms.active()):
                    self.oms.sync(t, self.positions, self.open_orders)
                self.kill.apply(list(self.engines), self.positions, self.open_orders, self.market_halt)
                rep = reconcile(self.oms, self.positions, self.open_orders)
                self.reconcile_clean, self.reconcile_codes = rep.clean, rep.codes
                for c in rep.codes:
                    self._page_once(c)
                if not rep.clean and self.arming is not None:
                    self.disarm(DisarmReason.RECONCILE_MISMATCH)
                self._latches(account)
                self._session_rules()
                self._expiry_rules()
            if self.arming is not None and self.now() >= self.arming.expires_at:
                self.arming = None
                self._marker(False)
            if not lease_ok and self.arming is not None:
                self._page_once("LEASE_LOST")
            if not self.j.healthy:
                self.j.try_recover()

    def _latches(self, account: Account) -> None:
        arm = self.arming
        if arm is None:
            return
        realised: dict[str, Decimal] = {}
        today = self.ny_date().isoformat()
        for t in self.oms.trades.values():
            if t.date == today:
                realised[t.engine] = realised.get(t.engine, Decimal(0)) + t.realised()
        try:
            active = self.latches.check(
                self.ny_date(),
                self.now(),
                equity=account.equity,
                last_equity=account.last_equity,
                per_day=arm.per_day_max_loss_usd,
                per_week=arm.per_week_max_loss_usd,
                per_trade=arm.per_trade_max_loss_usd,
                engine_realised=realised,
                correlated_usd=self.lim.correlated_loss_usd,
            )
        except (OSError, ValueError):
            active = ["latch:unreadable"]
        if active:
            self.disarm(DisarmReason.LATCH)

    def _session_rules(self) -> None:
        """Intraday only: every trade is flat by the close minus `flat_before_close` (earlier on a half day)."""
        s = self._session()
        if s is None:
            return
        if self.now() >= s.close - self.lim.flat_before_close:
            for t in list(self.oms.active()):
                self.oms.flatten(t, "SESSION_END", self.positions, self.open_orders)

    def _expiry_rules(self) -> None:
        if self.calendar is None:
            return
        s = self._session()
        if s is None or self.now() < et(s.date, self.lim.option_flat_et):
            return
        for t in list(self.oms.active()):
            if t.option and self._is_expiry(t.symbol):
                self.oms.flatten(t, "EXPIRY_FLAT", self.positions, self.open_orders)

    def _is_expiry(self, contract: str) -> bool:
        if self.calendar is None:
            return True  # unknown is treated as the expiry day: the stricter rule
        try:
            return is_expiry_day(occ_expiry(contract), self.ny_date(), self.calendar)
        except FailClosedError:
            return True

    def dne_sweep(self) -> list[str]:
        """Do-not-exercise on every option still held that expires today (H8). Returns the contracts instructed."""
        with self.lock:
            if self.calendar is None:
                self.calendar = self.market.calendar()
            if self.calendar is None:
                self.page("DNE_SWEEP_NO_CALENDAR")
                return []
            out = []
            try:
                held = self.b.positions()
            except TransportError:
                self.page("DNE_SWEEP_BROKER_UNREADABLE")
                return []
            for p in expiring_today(held, self.ny_date(), self.calendar):
                try:
                    self.b.do_not_exercise(p.symbol)
                    out.append(p.symbol)
                except Exception:  # noqa: BLE001 — one refusal must not stop the others; it is paged
                    self.page("DNE_REFUSED")
            return out

    # ---- intents -------------------------------------------------------------------------------------------------
    def heartbeat(self, engine: str) -> None:
        with self.lock:
            self.hb.beat(engine)

    def submit(self, intent: Mapping[str, Any], engine: str) -> Result:
        with self.lock:
            return self._submit(dict(intent), engine)

    def _submit(self, intent: dict[str, Any], engine: str) -> Result:
        problems = contracts.errors("intent", intent)
        if problems:
            return Result("refused", ["INTENT_INVALID"])
        if intent["engine"] != engine:
            return Result("refused", ["ENGINE_NOT_AUTHENTICATED"])
        if engine not in self.engines:
            return Result("refused", ["ENGINE_UNKNOWN"])
        try:
            verify_intent_id(intent)
            _, day, _ = parse_intent_id(intent["intent_id"])
        except IdError as e:
            return Result("refused", list(e.codes))
        if day != self.ny_date():
            return Result("refused", ["INTENT_NOT_TODAY"])
        if intent["account_ref"] != self.account_ref:
            return Result("refused", ["ACCOUNT_REF_MISMATCH"])
        prior = self.intents.get(intent["intent_id"])
        if prior is not None:
            diff = compare_terms(prior, intent)
            if diff:
                self.page("DUPLICATE_TERMS_DIFFER")
                return Result("refused", ["DUPLICATE_TERMS_DIFFER"])  # H3
            return Result("duplicate", [], {"intent_id": intent["intent_id"]})
        entry = intent["kind"] == "entry"
        try:
            self.j.append(intent)
        except JournalError:
            if entry:
                return Result("refused", ["JOURNAL_FAILURE"])  # H4: entries stop; exits still go out
        self.intents[intent["intent_id"]] = intent
        res = self._entry(intent) if entry else self._manage(intent)
        if res.status == "accepted" and self.arrival is not None:
            occ = intent["occ"]
            try:
                self.arrival(intent["intent_id"], None if occ else intent["symbol"], occ)
            except Exception:  # noqa: BLE001 — a TCA mark never affects an order
                self._page_once("ARRIVAL_MARK_FAILED")
        return res

    def _symbol(self, intent: Mapping[str, Any]) -> str:
        return str(intent["occ"] if intent["asset_class"] == "option" else intent["symbol"])

    def _entry(self, intent: dict[str, Any]) -> Result:
        option = intent["asset_class"] == "option"
        symbol = self._symbol(intent)
        account = self._view()  # read fresh for this order (C6)
        ac = AssetClass.OPTION if option else AssetClass.STOCK
        order, prot = intent["order"], intent["protection"]
        limit = Decimal(str(order["limit_price"]))
        stop = Decimal(str(prot["stop_price"]))
        q = self.quotes.quote(symbol, option)
        committed = sum(
            (
                (t.avg_entry or t.entry_limit) * (t.held or t.qty) * t.multiplier
                for t in self.oms.active(intent["engine"])
            ),
            Decimal(0),
        )
        gross = sum(
            (
                abs(p.qty) * p.avg_entry_price * (100 if p.asset_class is AssetClass.OPTION else 1)
                for p in self.positions.values()
            ),
            Decimal(0),
        )
        sym_usd = sum(
            (t.entry_limit * t.qty * t.multiplier for t in self.oms.active() if t.symbol == symbol), Decimal(0)
        )
        unresolved = sum(1 for leg in self.oms.s.ob.unresolved() if leg.engine == intent["engine"])
        ctx = guard.EntryContext(
            now=self.now(),
            arming=self.arming,
            disarmed_codes=[*self.disarmed, *([] if self.arm_source_ok else ["ARM_SOURCE_UNREACHABLE"])],
            account=account,
            env=Environment.LIVE,
            policy=self.policy,
            kill=self.kill.reading(intent["engine"], self.market_halt),
            latches=self.latches.active(self.ny_date(), intent["engine"]),
            lease_ok=self.lease.ok(),
            reconcile_clean=self.reconcile_clean,
            broker_view_fresh=account is not None and self.view_fresh(),
            heartbeat_ok=self.hb.ok(intent["engine"]),
            session=self._session(),
            calendar_ok=self._calendar_ok(),
            quote=q,
            engine_committed_usd=committed,
            gross_usd=gross,
            symbol_usd=sym_usd,
            open_positions=sum(1 for p in self.positions.values() if p.qty != 0),
            engine_unresolved=unresolved,
            orders_last_minute=self.oms.s.orders_last_minute(),
            holds_symbol=symbol in self.positions or self.oms.find(intent["engine"], symbol) is not None,
            expiry_day=option and self._is_expiry(symbol),
            market_halt=self.market_halt,
        )
        ask = guard.EntryAsk(
            engine=intent["engine"],
            option=option,
            side=intent["side"],
            qty=int(intent["qty"]),
            limit_price=limit,
            stop_price=stop,
            engine_max_loss=Decimal(str(intent["risk"]["max_loss_usd"])),
        )
        d = guard.entry(ask, ctx, self.lim)
        if not d.ok or d.size is None:
            return Result("refused", list(d.codes) or ["SIZE_ZERO"])
        qty = d.size.qty
        cid = client_order_id(intent["intent_id"], "entry", 0)
        stop_limit = None if prot["stop_limit_price"] is None else Decimal(str(prot["stop_limit_price"]))
        req: OrderRequest
        if option:
            req = OrderRequest(cid, symbol, "buy", qty, "limit", "day", ac, limit_price=to_tick(limit, ac, "down"))
        else:
            trig = None if order["stop_price"] is None else Decimal(str(order["stop_price"]))
            req = entry_request(cid, symbol, qty, order["type"], limit, trig, stop, stop_limit, order["tif"])
        t = Trade(
            trade_id=intent["intent_id"],
            engine=intent["engine"],
            asset_class=ac,
            symbol=symbol,
            underlying=intent["symbol"],
            date=self.ny_date().isoformat(),
            qty=qty,
            entry_cid=cid,
            entry_limit=req.limit_price or limit,
            stop_price=stop,
            stop_limit=stop_limit,
            ttl_s=order["ttl_s"],
            entry_sent_at=to_utc_iso(self.now()),
        )
        try:
            self.oms.open_trade(t, req)
        except EntryJournalRefused:
            t.state = "aborted"
            self.oms.save(t)
            return Result("refused", ["JOURNAL_FAILURE"])
        except FailClosedError as e:
            t.state = "aborted"
            self.oms.save(t)
            return Result("refused", list(e.codes))
        except Exception as e:  # noqa: BLE001 — the lease refusal and anything else is a refusal with a code
            t.state = "aborted"
            self.oms.save(t)
            return Result("refused", [getattr(e, "code", "SEND_FAILED")])
        return Result("accepted", [], {"intent_id": t.trade_id, "qty": qty, "state": t.state})

    def _manage(self, intent: dict[str, Any]) -> Result:
        symbol = self._symbol(intent)
        t = self.oms.find(intent["engine"], symbol)
        if t is None:
            return Result("refused", ["NO_TRADE"])
        if self._view() is None:
            return Result("refused", ["BROKER_UNREADABLE"])
        try:
            if intent["kind"] == "protect":
                code = self.oms.move_stop(
                    t, Decimal(str(intent["protection"]["stop_price"])), self.positions, self.open_orders
                )
                return Result("accepted" if not code else "refused", [code] if code else [])
            if intent["kind"] == "flatten":
                done = self.oms.flatten(t, intent["reason_code"], self.positions, self.open_orders)
            else:
                lp = intent["order"]["limit_price"]
                done = self.oms.exit(
                    t,
                    int(intent["qty"]),
                    None if lp is None else Decimal(str(lp)),
                    intent["reason_code"],
                    self.positions,
                    self.open_orders,
                )
        except Exception as e:  # noqa: BLE001 — an exit that could not run is retried by the engine; never a crash
            return Result("refused", [getattr(e, "code", "EXIT_FAILED")])
        return Result("accepted", [], {"flat": done, "state": t.state})

    # ---- the internal relay for market-data (it may not reach the trading host) ------------------------------------
    def _cached(self, key: str, ttl_s: float, fetch: Callable[[], Any]) -> Any:
        with self._relay_lock:
            hit = self._relay.get(key)
            if hit is not None and (self.now() - hit[0]).total_seconds() < ttl_s:
                return hit[1]
        val = fetch()
        with self._relay_lock:
            self._relay[key] = (self.now(), val)
        return val

    def relay_calendar(self, start: dt.date, end: dt.date) -> list[dict[str, str]]:
        """The broker's calendar rows, as given (read-only relay; no key leaves this process). Raises TransportError."""
        if end < start or (end - start).days > 400:
            raise ValueError("CALENDAR_RANGE")
        rows: list[dict[str, str]] = self._cached(f"cal:{start}:{end}", 3600, lambda: self.b.calendar(start, end))
        return rows

    def relay_clock(self) -> dict[str, Any]:
        def fetch() -> dict[str, Any]:
            c = self.b.clock()
            return {
                "timestamp": c.timestamp.isoformat(),
                "is_open": c.is_open,
                "next_open": c.next_open.isoformat(),
                "next_close": c.next_close.isoformat(),
            }

        doc: dict[str, Any] = self._cached("clock", 1.0, fetch)
        return doc

    # ---- health --------------------------------------------------------------------------------------------------
    def health_doc(self, version: str) -> dict[str, Any]:
        with self.lock:
            ts = to_utc_iso(self.now())
            checks = [
                ("journal", self.j.healthy, "JOURNAL_FAILURE"),
                ("broker_view", self.view_fresh(), "BROKER_VIEW_STALE"),
                ("reconcile", self.reconcile_clean, "RECONCILE_UNCLEAN"),
                ("lease", self.lease.ok(), "LEASE_NOT_HELD"),
                ("stream", self.stream_healthy, "STREAM_DOWN_POLLING"),
                ("calendar", self._calendar_ok(), "CALENDAR_NOT_COVERED"),
            ]
            status = "ok" if all(ok for _, ok, _ in checks) else "degraded"
            if not self.j.healthy:
                status = "down"
            return {
                "schema": "quantdesk/health@1",
                "service": "execution",
                "version": version,
                "contracts_sha256": _bundle(),
                "status": status,
                "checks": [
                    {"name": n, "status": "ok" if ok else "degraded", "code": None if ok else c, "observed_at": ts}
                    for n, ok, c in checks
                ],
                "ts": ts,
            }


def _bundle() -> str | None:
    try:
        return contracts.assert_lock()
    except FailClosedError:
        return None


def vendored_dir() -> Path:
    """The vendored bundle: inside the wheel as `_contracts`, or the repository's `contracts/` in a checkout."""
    here = Path(__file__).resolve().parent
    for c in (here / "_contracts", here.parent.parent / "contracts"):
        if (c / contracts.LOCK_NAME).is_file():
            return c
    return here / "_contracts"


def _contracts_ok() -> bool:
    """Core's bundle matches its lock, and (in a source checkout or the image) the vendored copy matches core's."""
    try:
        digest = contracts.assert_lock()
    except FailClosedError:
        return False
    v = vendored_dir()
    if v.is_dir():
        try:
            return contracts.assert_lock(v) == digest
        except FailClosedError:
            return False
    return True


__all__ = ["Gateway", "MarketView", "Result", "StopLoss"]
