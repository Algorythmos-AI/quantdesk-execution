"""Building the live gateway from its secrets, paths and settings. Only `__main__` calls this."""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import sys
from typing import Any

from quantdesk_core.alerts import Alerts, Pager
from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import Environment
from quantdesk_core.safety import AccountPolicy, live_flag_from

from quantdesk_execution import __version__
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.config import ExecutionSecrets, Settings
from quantdesk_execution.gateway import Gateway
from quantdesk_execution.lease.lease import Lease, PostgresLeaseStore
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.oms.sender import Sender
from quantdesk_execution.oms.trades import TradeStore
from quantdesk_execution.outbox.journal import Journal
from quantdesk_execution.outbox.store import Outbox
from quantdesk_execution.quotes import MarketData
from quantdesk_execution.risk.latches import Latches


def log(event: str, **fields: Any) -> None:
    """One structured JSON line per event, no secrets (callers pass codes and counts only)."""
    sys.stdout.write(json.dumps({"ts": dt.datetime.now(dt.UTC).isoformat(), "event": event, **fields}) + "\n")
    sys.stdout.flush()


def page_key(code: str, now: dt.datetime) -> str:
    """E2: keyed by the New York date, so a condition that persists pages again each session, and a fresh fault after
    a restart next week is never silenced by an old latch on the /data volume."""
    return f"{code.lower()}:{now.astimezone(ET).date().isoformat()}"


WARN_PAGES: frozenset[str] = frozenset({"STOP_MOVE_WAITING", "STOP_UNDERSIZED"})


def page_priority(code: str) -> int:
    """5 (urgent) for every page but the warnings (3), which no entry waits on. A page about one trade carries
    the trade's number after its code."""
    return 3 if re.sub(r"_T\d+$", "", code) in WARN_PAGES else 5


def resolve_text(code: str, *, lapsed: bool = False) -> str:
    """What the owner reads when a paged condition ends: it cleared, or (a lost lease with no arming and nothing
    open any more) it no longer applies though it did not clear."""
    return f"execution: {code.lower()} {'no longer applies' if lapsed else 'cleared'}"


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class BrokerMarket:
    """The calendar from the broker (the trading host is execution's own egress), halts from market-data."""

    def __init__(self, broker: AlpacaBroker, md: MarketData, now: Any) -> None:
        self.b, self.md, self.now = broker, md, now

    def market_halt(self) -> bool:
        return self.md.market_halt()

    def entitlement_ok(self) -> bool:
        return self.md.entitlement_ok()

    def calendar(self) -> Calendar | None:
        today = self.now().date()
        start, end = today - dt.timedelta(days=10), today + dt.timedelta(days=45)
        try:
            return Calendar(self.b.calendar(start, end), start, end)
        except Exception:  # noqa: BLE001 — no calendar is no entries (M4), never a weekday guess
            return None


def build(
    settings: Settings, environ: dict[str, str], *, job: bool = False
) -> tuple[Gateway, AlpacaBroker, ExecutionSecrets]:
    """The gateway. With `job` (a scheduled job, a second process beside `serve`) the journal is read-only and the
    lease is never taken, so nothing the job does can send or cancel an order (one writer per account, H2)."""
    live_flag_from(environ, "QD_LIVE")  # #715: a value that is not plainly off refuses to start; nothing turns it on
    secrets = ExecutionSecrets.load()  # files under /run/secrets only (#680: one key, no fallback)
    p = settings.paths
    try:
        pager: Pager | None = Pager(Alerts.from_secrets(p.data / "alerts", proxy=settings.proxy_url))
    except Exception:  # noqa: BLE001 — no pager is logged loudly; trading safety does not depend on it
        pager = None
        log("pager_unavailable")

    def key(code: str) -> str:
        return page_key(code, utcnow())

    def page(code: str) -> None:
        log("page", code=code)
        if pager is not None:
            try:
                pager.fire(key(code), "QD execution", f"execution: {code.lower()}", page_priority(code))
            except Exception:  # noqa: BLE001 — PageLostError: surfaced again by Pager.check at the next entry
                log("page_lost", code=code)

    def resolve(code: str) -> None:
        log("resolved", code=code)
        if pager is not None:
            pager.resolve(key(code), "QD execution", resolve_text(code))

    def lapsed(code: str) -> None:
        log("lapsed", code=code)
        if pager is not None:
            pager.resolve(key(code), "QD execution", resolve_text(code, lapsed=True))

    def held(code: str) -> None:
        log("page_held", code=code)

    broker = AlpacaBroker(
        secrets.qd_alpaca_live_key_id, secrets.qd_alpaca_live_secret_key, Environment.LIVE, proxy=settings.proxy_url
    )
    journal = Journal(p.journal, read_only=job)
    outbox = Outbox(journal, settings.account_ref, utcnow)

    def connect() -> Any:
        import psycopg

        return psycopg.connect(
            host=settings.db_host,
            dbname=settings.db_name,
            user=settings.db_user,
            password=secrets.qd_execution_db_password.get_secret_value(),
            autocommit=True,
            connect_timeout=5,
        )

    lease = Lease(PostgresLeaseStore(connect), settings.account_ref, settings.holder)
    sender = Sender(broker, outbox, lease, page=page)
    md = MarketData(settings.market_data_url)
    api = ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key)
    oms = OMS(sender, TradeStore(p.trades), md, now=utcnow, page=page)
    gw = Gateway(
        broker=broker,
        oms=oms,
        journal=journal,
        lease=lease,
        quotes=md,
        market=BrokerMarket(broker, md, utcnow),
        policy=AccountPolicy.from_file(p.account_policy),
        account_ref=settings.account_ref,
        engines=settings.engines,
        data_dir=p.data,
        kill_root=p.kill_root,
        arm_source=lambda: api.arm_record(settings.account_ref),
        report_disarm=api.report_disarm,
        resolve=resolve,
        lapsed=lapsed,
        held=held,
        controls=api.close_deliveries,
        pager_check=pager.check if pager is not None else None,
        arrival=md.arrival,
        latches=Latches(p.latches),
        page=page,
        now=utcnow,
    )
    log("built", version=__version__)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return gw, broker, secrets
