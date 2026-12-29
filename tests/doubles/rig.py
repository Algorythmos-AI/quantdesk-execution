"""A test rig: the real gateway, OMS, outbox, journal, guard and kill controller around the broker double, an
in-memory lease store, fixed quotes and a calendar. The clock moves only when a sleep is asked for."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import Environment
from quantdesk_core.ids import canonical_json, intent_id, intent_terms
from quantdesk_core.kill import KillFiles, KillState
from quantdesk_core.safety import AccountPolicy

from doubles.fake_broker import ACCOUNT, FakeBroker
from quantdesk_execution.auto_arm import first_night
from quantdesk_execution.gateway import (
    PAGER_CHANNELS,
    PAGER_CHECK_FILE,
    PAGER_CHECK_SCHEMA,
    Gateway,
    pager_check_passed,
)
from quantdesk_execution.lease.lease import Held, Lease
from quantdesk_execution.oms.manager import OMS, OmsConfig
from quantdesk_execution.oms.sender import Sender
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.outbox.journal import Journal
from quantdesk_execution.outbox.store import Outbox
from quantdesk_execution.risk.latches import Latches
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.types import Quote

DAY = dt.date(2026, 12, 1)  # a Tuesday
T0 = dt.datetime(2026, 12, 1, 10, 30, tzinfo=ET)
OCC = "ABC261204C00020000"  # expires Friday 2026-12-04


def calendar() -> Calendar:
    rows = []
    d = dt.date(2026, 11, 23)
    while d <= dt.date(2026, 12, 31):
        if d.weekday() < 5 and d not in (dt.date(2026, 11, 26), dt.date(2026, 12, 25)):
            close = "13:00" if d in (dt.date(2026, 11, 27), dt.date(2026, 12, 24)) else "16:00"
            rows.append({"date": d.isoformat(), "open": "09:30", "close": close})
        d += dt.timedelta(days=1)
    return Calendar(rows, dt.date(2026, 11, 23), dt.date(2026, 12, 31))


class Clock:
    def __init__(self, t: dt.datetime) -> None:
        self.t = t
        self.on_sleep: list[Callable[[], None]] = []

    def __call__(self) -> dt.datetime:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += dt.timedelta(seconds=s)
        for f in list(self.on_sleep):
            f()


class MemoryLeaseStore:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.rows: dict[str, list[Any]] = {}
        self.down = False

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        if self.down:
            raise ConnectionError("db down")
        now = self.clock()
        row = self.rows.get(account_ref)
        if row is None:
            self.rows[account_ref] = [holder, 1, now + ttl]
        elif row[0] == holder and row[2] > now:
            row[2] = now + ttl
        elif row[2] <= now or row[0] == holder:
            self.rows[account_ref] = [holder, row[1] + 1, now + ttl]
        else:
            return None
        r = self.rows[account_ref]
        return Held(r[1], r[2])

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        if self.down:
            raise ConnectionError("db down")
        r = self.rows.get(account_ref)
        return None if r is None else (r[0], r[1], r[2] > self.clock())


class Quotes:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.q: dict[str, dict[str, Any]] = {}

    def set(
        self,
        symbol: str,
        bid: str,
        ask: str,
        *,
        feed: str | None = None,
        age_s: float = 0.1,
        halted: bool = False,
        ts: dt.datetime | None = None,
        halt_state: str | None = None,
        last: str | None = None,
    ) -> None:
        self.q[symbol] = {
            "halt_state": halt_state or ("halted" if halted else "trading"),
            "last": Decimal(last) if last else None,
            "bid": Decimal(bid),
            "ask": Decimal(ask),
            "feed": feed,
            "age": age_s,
            "halted": halted,
            "ts": ts,
        }

    def quote(self, symbol: str, option: bool) -> Quote | None:
        d = self.q.get(symbol)
        if d is None:
            return None
        ts = d["ts"] or self.clock() - dt.timedelta(seconds=d["age"])
        return Quote(
            symbol,
            d["bid"],
            d["ask"],
            ts,
            d["feed"] or ("opra" if option else "sip"),
            d["halted"] or d["halt_state"] != "trading",
            halt_state=d["halt_state"],
            last_trade=d["last"],
        )


@dataclass
class Market:
    halt: bool = False
    entitled: bool = True

    def entitlement_ok(self) -> bool:
        return self.entitled

    cal: Calendar | None = field(default_factory=calendar)

    def market_halt(self) -> bool:
        return self.halt

    def calendar(self) -> Calendar | None:
        return self.cal


class Rig:
    def __init__(
        self,
        tmp: Path,
        *,
        now: dt.datetime = T0,
        engines: tuple[str, ...] = ("gap_hunter", "options_clone"),
        cfg: OmsConfig | None = None,
        limits: Limits | None = None,
    ) -> None:
        self.tmp = tmp
        self.clock = Clock(now)
        self.b = FakeBroker(self.clock)
        self.b.sessions = calendar()
        self.pages: list[str] = []
        self.quotes = Quotes(self.clock)
        self.market = Market()
        self.lease_store = MemoryLeaseStore(self.clock)
        self.data = tmp / "data"
        self.control = tmp / "control"
        self.control.mkdir(parents=True, exist_ok=True)
        self.arm_record: dict[str, Any] | None = None
        self.arm_down = False
        self.disarm_reports: list[dict[str, Any]] = []
        self.arrivals: list[tuple[str, str | None, str | None]] = []
        self.close_requests: list[dict[str, Any]] = []
        self.data.mkdir(parents=True, exist_ok=True)
        self.engines = engines
        self.cfg = cfg or OmsConfig(sell_timeout_s=2.0, poll_s=0.5, h1_timer_s=10.0)
        self.limits = limits
        # W1: a holder id is unique per process in production (`holder_id`); serve keeps one across `restart` here,
        # and every scheduled job gets its own, so nothing can pass by comparing a job's holder with serve's
        self.holder = "execution.serve"
        self.jobs_built = 0
        self.contracts_ok = True
        self.init_journal = True
        self.no_pager = False  # build a gateway with no pager at all (W3)
        self.predecessor: Any = None  # runtime.Pages as the predecessor hold reads it (None: none wired)
        self.pager_channels: tuple[str, ...] = PAGER_CHANNELS  # the channels the gateway's own pager was built with
        self.pager_verified = True  # A9: `arm()` writes a passing 09:05 pager check for the clock's day first
        self.logs: list[tuple[str, dict[str, Any]]] = []
        self.policy = AccountPolicy(
            env=Environment.LIVE, account_ref="live-main", account_number=ACCOUNT, deny=frozenset({"PA3VG00001"})
        )
        self.build()
        self.verify_pager()

    def page(self, code: str) -> None:
        self.pages.append(code)
        m = re.fullmatch(r"(.+)_T\d+", code)
        if m:  # a page about one trade carries its number; tests also see the bare code
            self.pages.append(m.group(1))

    def build(self, job: bool = False) -> None:
        jp = self.data / "journal" / "execution.jsonl"
        if not jp.exists() and not job and self.init_journal:
            Journal.create(jp, "live-main", self.clock())  # what `python -m quantdesk_execution init` does
        self.journal = Journal(jp, read_only=job)
        self.outbox = Outbox(self.journal, "live-main", self.clock)
        if job:
            self.jobs_built += 1
        holder = f"execution.job{self.jobs_built}" if job else self.holder
        self.lease = Lease(self.lease_store, "live-main", holder, monotonic=lambda: self.clock().timestamp())
        if job:
            self.lease.acquire = lambda: False  # type: ignore[method-assign]  # a job never takes the lease
        self.sender = Sender(
            self.b, self.outbox, self.lease, page=self.page, sleep=self.clock.sleep, confirm_polls=4, poll_s=0.25
        )
        self.oms = OMS(
            self.sender,
            TradeStore(self.data / "trades"),
            self.quotes,
            now=self.clock,
            page=self.page,
            cfg=self.cfg,
            sleep=self.clock.sleep,
        )
        self.gw = Gateway(
            broker=self.b,
            oms=self.oms,
            journal=self.journal,
            lease=self.lease,
            quotes=self.quotes,
            market=self.market,
            policy=self.policy,
            account_ref="live-main",
            engines=self.engines,
            data_dir=self.data,
            kill_root=self.control,
            arm_source=self._arm_source,
            latches=Latches(self.data / "latches"),
            page=self.page,
            now=self.clock,
            limits=self.limits,
            contracts_ok=lambda: self.contracts_ok,
            report_disarm=self._report,
            controls=lambda: list(self.close_requests),
            arrival=self._arrival,
            monotonic=lambda: self.clock().timestamp(),
            pager_check=None if self.no_pager else self._pager_ok,
            predecessor=self.predecessor,
            pager_channels=self.pager_channels,
            log=self._log,
            polls=not job,
        )

        self.gw.disarm_told.spawn = lambda run: run()  # inside the poll that sends it; the service uses a thread

    def verify_pager(self, at: dt.datetime | None = None, **channels: str) -> None:
        """A9: write what the 09:05 pager check writes, by default a pass (both channels accepted) taken now. Nothing
        when `pager_verified` is False."""
        if not self.pager_verified:
            return
        t = (at or self.clock()).astimezone(dt.UTC)
        doc = {
            "schema": PAGER_CHECK_SCHEMA,
            "ny_date": t.astimezone(ET).date().isoformat(),
            "ts": t.isoformat(),
            "channels": {c: "accepted" for c in PAGER_CHANNELS} | channels,
        }
        (self.data / PAGER_CHECK_FILE).write_text(json.dumps(doc), encoding="utf-8")

    def _pager_ok(self) -> None:
        """A pager whose check finds nothing lost (tests replace `gw.pager_check` to lose a page)."""

    def _log(self, event: str, **fields: Any) -> None:
        self.logs.append((event, fields))

    def _arm_source(self) -> dict[str, Any] | None:
        if self.arm_down:
            raise ConnectionError("api unreachable")
        return self.arm_record

    def _report(self, rec: Any) -> bool:
        self.disarm_reports.append(dict(rec))
        return True

    def _arrival(self, intent_id: str, symbol: str | None, occ: str | None) -> bool:
        self.arrivals.append((intent_id, symbol, occ))
        return True

    def restart(self) -> None:
        """A new process on the same disk and the same broker."""
        self.build()

    # ---- owner actions ---------------------------------------------------------------------------------------
    def arm_doc(self, **over: Any) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema": "quantdesk/control@1",
            "type": "arm",
            "account_ref": "live-main",
            "env": "live",
            "budgets": [{"engine": e, "usd": 5000} for e in self.engines],
            "per_trade_max_loss_usd": 200,
            "per_day_max_loss_usd": 500,
            "per_week_max_loss_usd": 1000,
            "max_positions": 4,
            "max_gross_usd": 20000,
            "issued_at": (self.clock() - dt.timedelta(minutes=5)).isoformat(),
            "expires_at": self._arm_end().isoformat(),
            "actor": "owner",
        }
        doc.update(over)
        return doc

    def _arm_end(self) -> dt.datetime:
        ny = self.clock().astimezone(ET)
        return min(ny + dt.timedelta(hours=6), ny.replace(hour=16, minute=30, second=0, microsecond=0))

    lifts_one_entry = True  # what `arm()` does when it is not told: see `lift_one_entry`

    def lift_one_entry(self) -> None:
        """The state in which the limit of one entry a day, of one contract, is off: an earlier clean automatic night
        on record, and the owner's own file."""
        day = self.clock().astimezone(ET).date() - dt.timedelta(days=1)
        first_night.write(self.data, first_night.PASSED, self.clock(), day)
        cap = self.data / "policy" / first_night.CAP_FILE
        cap.parent.mkdir(exist_ok=True)
        cap.write_text("off")

    def arm(self, *, lift_one_entry: Any = None, **over: Any) -> None:
        """The owner's arming. By default the limit of one entry a day, of one contract, is lifted first, because most
        tests here are about other rules and need several lots or trades. `lift_one_entry=False` arms with the limit
        in force, as on a host without the owner's file (tests/unit/test_one_entry_every_arming.py)."""
        if self.lifts_one_entry if lift_one_entry is None else lift_one_entry:
            self.lift_one_entry()
        if (
            self.pager_verified
            and pager_check_passed(self.data, self.clock().astimezone(ET).date(), self.clock()) is None
        ):
            self.verify_pager()
        for e in self.engines:
            self.gw.heartbeat(e)
        self.gw.poll()  # reconcile once so the arming's reconcile check has a view
        self.arm_record = json.loads(json.dumps(self.arm_doc(**over)))
        self.gw.poll()

    def kill(self, state: int, engine: str | None = None) -> None:
        kf = KillFiles(self.control, engine or self.engines[0], engines=self.engines)
        kf.set(KillState(state), "engine" if engine else "root", "owner", "TEST", self.clock())

    def beat(self) -> None:
        for e in self.engines:
            self.gw.heartbeat(e)

    # ---- engine intents --------------------------------------------------------------------------------------
    def intent(
        self,
        kind: str = "entry",
        *,
        engine: str = "gap_hunter",
        symbol: str = "ABC",
        option: bool = False,
        occ: str | None = None,
        qty: int = 10,
        limit: float | None = 20.0,
        stop: float | None = 19.0,
        stop_limit: float | None = None,
        otype: str = "limit",
        trigger: float | None = None,
        ttl: int | None = 60,
        decision_ts: str | None = None,
        max_loss: float = 200,
        reason: str = "SETUP",
        day: dt.date | None = None,
        target: str | None = None,
    ) -> dict[str, Any]:
        no_prot = kind in ("exit", "flatten") or stop is None
        prot = None if no_prot else {"stop_price": stop, "stop_limit_price": stop_limit}
        doc: dict[str, Any] = {
            "schema": "quantdesk/intent@1",
            "engine": engine,
            "account_ref": "live-main",
            "asset_class": "option" if option else "stock",
            "symbol": symbol,
            "occ": (occ or OCC) if option else None,
            "side": "buy" if kind == "entry" else "sell",
            "kind": kind,
            "order": {
                "type": otype,
                "limit_price": limit if otype in ("limit", "stop_limit") else None,
                "stop_price": trigger if otype in ("stop_limit", "stop") else None,
                "tif": "day",
                "ttl_s": ttl,
            },
            "qty": qty,
            "protection": prot,
            "risk": {
                "max_loss_usd": max_loss,
                "decision_price": limit or 20.0,
                "decision_ts": decision_ts or self.clock().isoformat(),
            },
            "reason_code": reason,
            "created_at": self.clock().isoformat(),
        }
        if kind == "cancel":
            for k in ("order", "qty", "protection"):
                doc.pop(k)
            doc["target_intent_id"] = target
        doc["intent_id"] = intent_id(engine, day or self.clock().date(), canonical_json(intent_terms(doc)))
        return doc

    def fill_sells_when_sleeping(self, symbol: str, kind: str = "limit", price: str | None = None) -> None:
        """The market takes our working sells of `kind` (at their limit, or at `price`) whenever the gateway waits."""

        def take() -> None:
            for x in self.b.working(symbol):
                if x.type == kind and x.side == "sell":
                    self.b.fill(x.id, price or str(x.limit))

        self.clock.on_sleep.append(take)

    def submit(self, doc: dict[str, Any], engine: str | None = None) -> Any:
        return self.gw.submit(doc, engine or doc["engine"])

    def trade(self, intent_doc: dict[str, Any]) -> Trade:
        return self.oms.trades[intent_doc["intent_id"]]

    def entered(self, *, qty: int = 10, fill: bool = True, **kw: Any) -> tuple[dict[str, Any], Trade]:
        """An armed stock entry, filled completely: the OTO leg is live."""
        self.quotes.set(kw.get("symbol", "ABC"), "19.99", "20.01")
        doc = self.intent(qty=qty, **kw)
        r = self.submit(doc)
        assert r.status == "accepted", r.codes
        t = self.trade(doc)
        if fill:
            self.b.fill(t.entry_cid, "20.00")
            self.gw.poll()
        return doc, t
