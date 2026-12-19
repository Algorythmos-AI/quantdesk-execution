"""Building the live gateway from its secrets, paths and settings. Only `__main__` calls this."""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from quantdesk_core.alerts import Alerts, Pager
from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import Environment, read_broker_keys
from quantdesk_core.errors import FailClosedError
from quantdesk_core.safety import AccountPolicy, live_flag_from

from quantdesk_execution import __version__
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.config import ExecutionSecrets, Settings
from quantdesk_execution.gateway import FEED_PAGES, Gateway, PagerUnavailable
from quantdesk_execution.gateway import page_priority as feed_priority
from quantdesk_execution.lease.connect import connect as lease_connect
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
# B1: notices at 4, like the feed pages: a lost one never turns entries off (only a lost priority-5 page does)
NOTICE_PAGES: frozenset[str] = frozenset({"OVERNIGHT_HOLD", "EOD_RESULT_UNWRITTEN"})  # H4: evidence only


PAGE_LEDGER = "pages.jsonl"  # H4: one line per page, under the data folder


def page_priority(code: str) -> int:
    """5 (urgent) for every page but the warnings (3), which no entry waits on, and the pages about the order-event
    feed to the api (4, `gateway.page_priority`), which must never turn entries off. A page about one trade carries
    the trade's number after its code."""
    if code in FEED_PAGES:
        return feed_priority(code)
    if code in NOTICE_PAGES:
        return 4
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


# D-032 (design 6.3): a live page reads as it always has; a page from any other env starts with that env's word in
# capitals (core's scrubber keeps it). A lookup, not a comparison: no code here branches on the env (design 6.5)
_UNPREFIXED: Final = {Environment.LIVE: ""}


def page_text(env: Environment, text: str) -> str:
    """The page text for the policy's `env`: unchanged on live, prefixed with the env's word otherwise. Never a
    number or a symbol."""
    return _UNPREFIXED.get(env, f"{env.value.upper()}: ") + text


def fire(pager: Pager, key: str, code: str, env: Environment) -> None:
    """One page of the gateway, at its `page_priority`: 5, except the warnings (3) and the feed pages (4)."""
    pager.fire(key, "QD execution", page_text(env, f"execution: {code.lower()}"), page_priority(code))


class Pages:
    """The gateway's `page`, `resolve` and `pager_check` over core's Pager.

    A Pager hands the loss of a priority-5 page (PageLostError) to its next caller, once: `fire`, `resolve` or
    `check`, whichever comes first. The gateway hears of it only through `check`, in its entry gate. So a loss handed
    to `page` or `resolve` (a page about the order-event feed, fired once a publish, is the likeliest next caller) is
    kept here and raised by the next `check`: it turns entries off exactly as if the gate had been the first to ask.
    Without a pager, pages are only logged, and `check` raises PagerUnavailable: no entries (W3).

    H4 (design 19.0): with `ledger`, one JSON line per page, resolve and loss is appended there (`pages.jsonl`): its
    time, the process (`serve` or `job`), what it was, the code and its priority. Core's pager settles each channel on
    its own threads and tells no caller which channel took a page, so `channel` is null and `outcome` is `queued`
    (or `no_pager`); a loss this process hears of is its own line (`lost`, with a null code: core's pager does not
    say which page was lost). Never a symbol, price or account number, and a ledger that cannot be written never
    stops a page."""

    def __init__(
        self,
        pager: Pager | None,
        key: Callable[[str], str],
        log: Callable[..., None],
        env: Environment,
        *,
        ledger: Path | None = None,
        proc: str = "serve",
        now: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.pager, self.key, self.log, self.env = pager, key, log, env
        self.ledger, self.proc, self._now = ledger, proc, now or utcnow
        self._lost: Exception | None = None

    def _ledger(self, event: str, code: str | None, priority: int | None) -> None:
        if self.ledger is None:
            return
        try:
            line = json.dumps(
                {
                    "ts": self._now().isoformat(),
                    "proc": self.proc,
                    "event": event,
                    "code": code,
                    "priority": priority,
                    "channel": None,
                    "outcome": "lost" if event == "lost" else ("queued" if self.pager is not None else "no_pager"),
                },
                sort_keys=True,
            )
            fd = os.open(self.ledger, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
            try:
                os.write(fd, (line + "\n").encode())  # one write: lines from serve and a job never interleave
            finally:
                os.close(fd)
        except Exception:  # noqa: BLE001 — evidence only: a page is never stopped by its ledger
            self.log("page_ledger_unwritten", code=code or "")

    def page(self, code: str) -> None:
        self.log("page", code=code)
        self._ledger("page", code, page_priority(code))
        if self.pager is not None:
            try:
                fire(self.pager, self.key(code), code, self.env)
            except Exception as e:  # noqa: BLE001 — PageLostError, of an earlier page
                self._keep(e, code)

    def resolve(self, code: str) -> None:
        self.log("resolved", code=code)
        self._ledger("resolve", code, 2)
        if self.pager is not None:
            try:
                self.pager.resolve(self.key(code), "QD execution", page_text(self.env, resolve_text(code)))
            except Exception as e:  # noqa: BLE001 — PageLostError, of an earlier page
                self._keep(e, code)

    def lapsed(self, code: str) -> None:
        """A paged condition that no longer applies though it did not clear (`resolve_text`, lapsed)."""
        self.log("lapsed", code=code)
        self._ledger("lapsed", code, 2)
        if self.pager is not None:
            try:
                self.pager.resolve(self.key(code), "QD execution", page_text(self.env, resolve_text(code, lapsed=True)))
            except Exception as e:  # noqa: BLE001 — PageLostError, of an earlier page
                self._keep(e, code)

    def held(self, code: str) -> None:
        """A DAMPED condition held back (`Gateway._repage`): logged only."""
        self.log("page_held", code=code)

    def _keep(self, e: Exception, code: str) -> None:
        self._lost = e
        self.log("page_lost", code=code)
        self._ledger("lost", None, 5)  # core names no page: `code` is the page that heard of an earlier loss

    def close(self, timeout_s: float) -> bool:
        """A scheduled job's last call: deliver what its pager still holds (core's `Pager.close`, at most `timeout_s`)
        so a page is never left in a queue when the process exits, then try its spool once more (one more send per
        spooled page, outside `timeout_s`: a job's timeout must leave room for both). True when a page did
        not go out: a priority-5 page was lost (kept here, or raised by the close or the flush), or any page is still
        spooled. A job's spool is its own (`alerts_root`) and nothing flushes it until the next job runs, hours later,
        so a spooled page counts as not delivered. Logged. Never raises."""
        lost, self._lost = self._lost is not None, None
        if self.pager is not None:
            try:
                self.pager.close(timeout_s)
            except Exception:  # noqa: BLE001 — PageLostError: a priority-5 page sent on no channel
                lost = True
            try:
                lost = self.pager.alerts.flush().lost > 0 or lost
                left = self.pager.alerts.spool_count()
            except Exception:  # noqa: BLE001 — a spool that cannot be read or flushed: not delivered either
                left = 1
            if left:
                lost = True
                self.log("pages_spooled_at_exit", count=left)
        if lost:
            self.log("page_lost", code="JOB_EXIT")
            self._ledger("lost", None, 5)
        return lost

    def check(self) -> None:
        """Raise a kept loss, once; otherwise the pager's own check. No pager raises PagerUnavailable, every time."""
        e, self._lost = self._lost, None
        if e is not None:
            raise e
        if self.pager is None:
            raise PagerUnavailable
        self.pager.check()


def pager_channels(pager: Pager | None) -> tuple[str, ...]:
    """R1 (A9): the channels the gateway's own pager was built with, as core reports them (`("pushover", "telegram")`,
    or `("telegram",)` when the Pushover pair was missing, malformed or absent); none without a pager. An arming
    needs both (`Gateway.pre_arm_codes`)."""
    return tuple(pager.alerts.channels_configured) if pager is not None else ()


def alerts_root(data: Path, *, job: bool) -> Path:
    """Where a process keeps its pages' spool, latches and 60 s markers (core's `Alerts` root). A scheduled job has
    its own: core 0.3.0's Pager sweeps the root's priority-5 markers and claims each one it finds overdue, so a job's
    Pager on the gateway's root could take a loss the gateway must hear of (PAGE_LOST) and drop it when the job
    exits. The 09:05 pager check is not such a job: it builds no Pager and only probes (`jobs.pager_check`)."""
    return data / ("alerts-jobs" if job else "alerts")


def journal_account_codes(journal: Journal, account_ref: str) -> list[str]:
    """QD-DEC-0005 item 5: the journal belongs to one account. Its first line (the genesis `init` wrote) must name
    this process's account ref, or the process refuses to start (JOURNAL_ACCOUNT_MISMATCH): the trades, latches and
    orders in it are another account's. A journal not there yet has no header (JOURNAL_MISSING refuses arming); a
    first line that cannot be read, or names no ref, is not this account's."""
    if journal.missing:
        return []
    try:
        records = journal.records()
    except Exception:  # noqa: BLE001 — a journal whose first line cannot be read is not proven to be this account's
        return ["JOURNAL_ACCOUNT_MISMATCH"]
    if not records or records[0].get("account_ref") != account_ref:
        return ["JOURNAL_ACCOUNT_MISMATCH"]
    return []


def build(
    settings: Settings, environ: dict[str, str], *, job: bool = False
) -> tuple[Gateway, AlpacaBroker, ExecutionSecrets, Pages]:
    """The gateway, and its pages (a job closes them before it exits). With `job` (a scheduled job, a second process
    beside `serve`) the journal is read-only, the lease is never taken, so nothing the job does can send or cancel an
    order (one writer per account, H2), and its pages use their own alerts root (`alerts_root`).

    QD-DEC-0005: the broker adapter is built with the owner's policy for this account ref and sends nothing until its
    own read of the account passes it (`AlpacaBroker.account_verified`); the journal must be this account's."""
    live_flag_from(environ, "QD_LIVE")  # #715: a value that is not plainly off refuses to start; nothing turns it on
    secrets = ExecutionSecrets.load()  # files under /run/secrets only (#680: one key, no fallback)
    p = settings.paths
    try:
        policy = AccountPolicy.from_file(p.account_policy)
    except FailClosedError:
        raise
    except Exception:  # noqa: BLE001 — any other fault in the owner's file is a refusal (exit 3), never a crash loop
        raise FailClosedError("ACCOUNT_POLICY_INVALID", "the account policy could not be read") from None
    if settings.account_ref != policy.account_ref:  # D-032: one account, named in the owner's policy
        raise FailClosedError("ACCOUNT_REF_NOT_ALLOWED", "QD_ACCOUNT_REF is not the policy's account")
    # D-032: the environment is the policy's, and only the policy's; core reads that env's key pair and refuses
    # when it is absent or when the other env's pair is also usable (BROKER_KEY_ABSENT, BROKER_KEY_AMBIGUOUS)
    key_id, secret_key = read_broker_keys(policy.env)
    journal = Journal(p.journal, read_only=job)
    if codes := journal_account_codes(journal, settings.account_ref):
        raise FailClosedError(codes, "the journal is another account's")
    try:
        pager: Pager | None = Pager(Alerts.from_secrets(alerts_root(p.data, job=job), proxy=settings.proxy_url))
    except Exception:  # noqa: BLE001 — no pager: logged, and the gateway takes no entry (PAGER_UNAVAILABLE, W3)
        pager = None
        log("pager_unavailable")

    pages = Pages(
        pager,
        lambda code: page_key(code, utcnow()),
        log,
        policy.env,
        ledger=p.data / PAGE_LEDGER,
        proc="job" if job else "serve",
    )

    broker = AlpacaBroker(
        key_id,
        secret_key,
        policy.env,
        proxy=settings.proxy_url,
        account_check=lambda number: policy.violations(settings.account_ref, number),
    )
    outbox = Outbox(journal, settings.account_ref, utcnow)

    def connect() -> Any:
        return lease_connect(
            host=settings.db_host,
            dbname=settings.db_name,
            user=settings.db_user,
            password=secrets.qd_execution_db_password.get_secret_value(),
        )

    lease = Lease(PostgresLeaseStore(connect), settings.account_ref, settings.holder)
    sender = Sender(broker, outbox, lease, page=pages.page)
    md = MarketData(settings.market_data_url)
    api = ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key)
    oms = OMS(sender, TradeStore(p.trades), md, now=utcnow, page=pages.page)
    gw = Gateway(
        broker=broker,
        oms=oms,
        journal=journal,
        lease=lease,
        quotes=md,
        market=BrokerMarket(broker, md, utcnow),
        policy=policy,
        account_ref=settings.account_ref,
        engines=settings.engines,
        data_dir=p.data,
        kill_root=p.kill_root,
        arm_source=lambda: api.arm_record(settings.account_ref),
        report_disarm=api.report_disarm,
        resolve=pages.resolve,
        lapsed=pages.lapsed,
        held=pages.held,
        controls=api.close_deliveries,
        pager_check=pages.check,
        pager_channels=pager_channels(pager),
        log=log,
        arrival=md.arrival,
        latches=Latches(p.latches),
        page=pages.page,
        now=utcnow,
    )
    log("built", version=__version__, env=policy.env.value)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return gw, broker, secrets, pages
