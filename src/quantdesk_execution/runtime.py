"""Building the live gateway from its secrets, paths and settings. Only `__main__` calls this."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from quantdesk_core.alerts import Alerts, Pager
from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import Environment, read_broker_keys
from quantdesk_core.errors import FailClosedError
from quantdesk_core.safety import AccountPolicy, live_flag_from

from quantdesk_execution import __version__, auto_arm
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.config import ExecutionSecrets, Settings
from quantdesk_execution.gateway import FEED_PAGES, Gateway, PagerUnavailable
from quantdesk_execution.gateway import page_priority as feed_priority
from quantdesk_execution.lease.bounded import LIMIT_S as LEASE_LIMIT_S
from quantdesk_execution.lease.bounded import BoundedStore
from quantdesk_execution.lease.connect import connect as lease_connect
from quantdesk_execution.lease.lease import Lease, LeaseStore, PostgresLeaseStore
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.oms.sender import Sender
from quantdesk_execution.oms.trades import TradeStore
from quantdesk_execution.outbox.journal import Journal
from quantdesk_execution.outbox.store import Outbox
from quantdesk_execution.quiet import QuietPages
from quantdesk_execution.quotes import MarketData
from quantdesk_execution.risk.latches import Latches


def log(event: str, **fields: Any) -> None:
    """One structured JSON line per event, no secrets (callers pass codes and counts only). Never raises: a stdout that
    is broken must not end a poll, nor keep a page or a sell from going out."""
    with contextlib.suppress(Exception):
        sys.stdout.write(json.dumps({"ts": dt.datetime.now(dt.UTC).isoformat(), "event": event, **fields}) + "\n")
        sys.stdout.flush()


def page_key(code: str, now: dt.datetime) -> str:
    """E2: keyed by the New York date, so a condition that persists pages again each session, and a fresh fault after
    a restart next week is never silenced by an old latch on the /data volume."""
    return f"{code.lower()}:{now.astimezone(ET).date().isoformat()}"


WARN_PAGES: frozenset[str] = frozenset({"STOP_MOVE_WAITING", "STOP_UNDERSIZED"})
# B1: notices at 4, like the feed pages: a lost one never turns entries off (only a lost priority-5 page does)
# H4: evidence only. AUTO_NIGHT_NOT_CLEAN: automatic arming is off until the owner looks; nothing is open or armed
NOTICE_PAGES: frozenset[str] = frozenset({"OVERNIGHT_HOLD", "EOD_RESULT_UNWRITTEN", "AUTO_NIGHT_NOT_CLEAN"})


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
    stops a page.

    QP: with `quiet`, a page's key says whether it may be sent without sound in the owner's quiet hours
    (`QuietPages.suffix`). The code, the priority and the ledger line do not change.

    QP: a page, and the end of one, is handed to the pager first, which is memory only. The log line and the ledger line
    follow it: a disk that hangs, or a log that breaks, holds back neither the page nor the loss of an earlier one."""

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
        quiet: QuietPages | None = None,
    ) -> None:
        self.pager, self.key, self.log, self.env = pager, key, log, env
        self.quiet = quiet
        self.ledger, self.proc, self._now = ledger, proc, now or utcnow
        self._lost: Exception | None = None
        # the pager's watchdog sweeps, counted: started, and the number of the last one that finished
        self._sweep_mu = threading.Lock()
        self._sweeps_started = self._sweeps_done = 0
        if pager is not None:
            self._count_sweeps(pager)

    def _count_sweeps(self, pager: Pager) -> None:
        """Count core's watchdog sweeps (`Pager._sweep`, called by its watchdog thread every `tick_s`, which claims
        overdue markers and turns each claim into the PageLostError the next `check` raises). Only a sweep that ran
        to its end counts as done. The gateway's predecessor hold ends only after a sweep that started once the last
        foreign marker was seen gone has finished (`swept_since`). Pinned on the real core by the tests."""
        inner = getattr(pager, "_sweep", None)
        if not callable(inner):  # no sweep to count: no sweep is ever done, so a hold whose marker went stays on
            self.log("pager_sweeps_unseen")
            return

        def sweep() -> None:
            with self._sweep_mu:
                self._sweeps_started += 1
                n = self._sweeps_started
            inner()
            with self._sweep_mu:
                self._sweeps_done = max(self._sweeps_done, n)

        pager._sweep = sweep  # type: ignore[method-assign]

    def sweep_seq(self) -> int:
        """How many watchdog sweeps have started."""
        with self._sweep_mu:
            return self._sweeps_started

    def swept_since(self, seq: int) -> bool:
        """A sweep that started after `sweep_seq()` returned `seq` has finished. Never without a pager."""
        with self._sweep_mu:
            return self._sweeps_done > seq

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
            self._log_line("page_ledger_unwritten", code=code or "")

    def _log_line(self, event: str, **fields: Any) -> None:
        with contextlib.suppress(Exception):  # a log that breaks keeps no page, and no line of the ledger
            self.log(event, **fields)

    def _hand(self, call: Callable[[Pager], None], code: str, event: str, line: str, priority: int) -> None:
        """To the pager, and then what is written of it: the log's `event`, the ledger's `line`, and a loss."""
        lost: Exception | None = None
        if self.pager is not None:
            try:
                call(self.pager)
            except Exception as e:  # noqa: BLE001 — PageLostError, of an earlier page
                lost = e
        self._log_line(event, code=code)
        self._ledger(line, code, priority)
        if lost is not None:
            self._keep(lost, code)

    def page(self, code: str) -> None:
        def call(pager: Pager) -> None:
            mark = self.quiet.suffix(code) if self.quiet is not None else ""
            fire(pager, self.key(code) + mark, code, self.env)

        self._hand(call, code, "page", "page", page_priority(code))

    def resolve(self, code: str) -> None:
        """A paged condition ended. One call ends it under the plain key and under the one marked quiet: core clears
        every latch of `<key>` and of `<key>@...`."""
        text = page_text(self.env, resolve_text(code))
        self._hand(lambda p: p.resolve(self.key(code), "QD execution", text), code, "resolved", "resolve", 2)

    def lapsed(self, code: str) -> None:
        """A paged condition that no longer applies though it did not clear (`resolve_text`, lapsed)."""
        text = page_text(self.env, resolve_text(code, lapsed=True))
        self._hand(lambda p: p.resolve(self.key(code), "QD execution", text), code, "lapsed", "lapsed", 2)

    def rings_now(self, code: str) -> bool:
        """QP: a page already sent today that must be sent again, to ring (`QuietPages.rings_now`). Never raises."""
        return self.quiet is not None and self.quiet.rings_now(code)

    def held(self, code: str) -> None:
        """A DAMPED condition held back (`Gateway._repage`): logged only."""
        self.log("page_held", code=code)

    def _keep(self, e: Exception, code: str) -> None:
        self._lost = e
        self._log_line("page_lost", code=code)
        self._ledger("lost", None, 5)  # core names no page: `code` is the page that heard of an earlier loss

    def close(self, timeout_s: float) -> bool:
        """A scheduled job's last call: deliver what its pager still holds (core's `Pager.close`, at most `timeout_s`)
        so a page is never left in a queue when the process exits, then try its spool once more (one more send per
        spooled page, outside `timeout_s`: a job's timeout must leave room for both). True when a page did
        not go out: a priority-5 page was lost (kept here, or raised by the close or the flush), or any page is still
        spooled. A job's spool is its own (`alerts_root`) and nothing flushes it until the next job runs, hours later,
        so a spooled page counts as not delivered. Logged. Never raises.

        core 0.3.1, with the jobs' role: `Pager.close` itself raises for a priority-5 page of this process still
        spooled and unsent, as well as for one lost outright. That is the verdict the spool count gives, folded into
        the same one bool and one log line, so a page is never counted twice (core counts it once in `Pager.lost`;
        should the flush below report it again, it lands in the same bool). One case is stricter than 0.3.0: a page
        the retry flush below then sends was already counted at the close, and the job still exits 1 (a late page,
        a false alarm on the fail-closed side; the exception is never swallowed)."""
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

    def unclaimed_foreign(self) -> list[str]:
        """The ids of priority-5 pages on this pager's root that another instance raised (a predecessor of this role,
        a 0.3.0 one without an owner, or one whose marker cannot be read) and whose 60 s marker is still there: sent
        on no channel yet, and not yet claimed by anyone. This process may claim such a page only after the grace
        (120 s, core 0.3.1), so until then the gateway takes no entry (`Gateway._predecessor_pages`). Reads core's
        marker files (`<root>/spool/.p5/<id>.json`, pinned by the tests on the real core). No pager: none (W3 holds
        entries). Raises OSError when the markers cannot be listed (the gateway holds entries)."""
        if self.pager is None:
            return []
        a = self.pager.alerts
        out: list[str] = []
        for f in sorted((a.root / "spool" / ".p5").glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue  # sent or claimed since it was listed
            except (OSError, ValueError):
                data = None
            mine = isinstance(data, dict) and data.get("owner") == a.owner and data.get("instance") == a.instance
            if not mine:
                out.append(f.stem)
        return out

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
    its own: core's Pager sweeps the root's priority-5 markers and claims each one it finds overdue, so a job's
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


# core 0.3.1: every Alerts names the role of its process (`owner`). A priority-5 page's 60 s marker records the role
# and the instance that raised it; that instance claims it at 60 s, any other (a restarted successor, a sibling, a
# second role) only at 120 s, and its Pager's `close` counts its own spooled, unsent priority-5 pages as lost.
GATEWAY_ROLE: Final = "exec-gateway"
JOBS_ROLE: Final = "exec-jobs"


def alerts_role(*, job: bool) -> str:
    """The role a process's Alerts passes as `owner`: the serving gateway's, or the scheduled jobs' (`build`'s
    `job`). The 09:05 pager check is a job too (`probe_alerts`)."""
    return JOBS_ROLE if job else GATEWAY_ROLE


def pager_alerts(data: Path, proxy: str | None, *, job: bool) -> Alerts:
    """The Alerts under a process's own Pager: its own root (`alerts_root`) and its own role (`alerts_role`)."""
    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=alerts_role(job=job))


def probe_alerts(data: Path, proxy: str | None) -> Alerts:
    """The 09:05 pager check's Alerts (`jobs.pager_check`): on the gateway's root, whose channels it tests, under the
    jobs' role. Its `probe` writes only `spool/pushover/.last` there (the gateway's spooled Pushover retry keeps its
    gap) and reads only the channels' refusal holds; it claims no marker, so the role changes nothing today; it is
    given so that nothing built on this root without a Pager of its own could ever claim the gateway's marker at
    60 s, ahead of the gateway: as another role it may only at 120 s, and leaves a tombstone the gateway collects."""
    return Alerts.from_secrets(alerts_root(data, job=False), proxy=proxy, owner=JOBS_ROLE)


def lease_store(store: LeaseStore, *, limit_s: float = LEASE_LIMIT_S) -> BoundedStore:
    """DB-0: the lease store as the gateway and the jobs use it, never waited for longer than the limit."""
    return BoundedStore(store, limit_s=limit_s)


def build(
    settings: Settings, environ: dict[str, str], *, job: bool = False
) -> tuple[Gateway, AlpacaBroker, ExecutionSecrets, Pages]:
    """The gateway, and its pages (a job closes them before it exits). With `job` (a scheduled job, a second process
    beside `serve`) the journal is read-only, the lease is never taken, so nothing the job does can send or cancel an
    order (one writer per account, H2), and its pages use their own alerts root (`alerts_root`) and role
    (`alerts_role`).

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
    quiet = QuietPages.of(settings.quiet_hours, utcnow)
    try:
        pager: Pager | None = Pager(quiet.install(pager_alerts(p.data, settings.proxy_url, job=job)))
    except Exception:  # noqa: BLE001 — no pager: logged, and the gateway takes no entry (PAGER_UNAVAILABLE, W3)
        pager = None
        log("pager_unavailable")
    log("quiet_hours", state=quiet.state, quiet_now=quiet.quiet_now())  # never the hours or the zone

    pages = Pages(
        pager,
        lambda code: page_key(code, utcnow()),
        log,
        policy.env,
        ledger=p.data / PAGE_LEDGER,
        proc="job" if job else "serve",
        quiet=quiet,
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

    lease = Lease(lease_store(PostgresLeaseStore(connect)), settings.account_ref, settings.holder)
    sender = Sender(broker, outbox, lease, page=pages.page)
    md = MarketData(settings.market_data_url)
    api = ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key)
    oms = OMS(sender, TradeStore(p.trades), md, now=utcnow, page=pages.page)
    latches = Latches(p.latches)
    chain = auto_arm.Chain(
        data_dir=p.data,
        trades_dir=p.trades,
        decisions_dir=p.auto_arm_decisions,
        kill_root=p.kill_root,
        engines=settings.engines,
        account_ref=settings.account_ref,
        latches=latches,
        now=utcnow,
        auto_state=api.last_auto,  # it came with this poll's `arm_source`: the chain makes no read of its own
        at_hand=api.last_auto,
        # a client of its own for each: these reports leave on threads of their own and share nothing with the polls' calls
        report_take=ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key).report_take,
        report_suspended=ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key).report_suspended,
        page=pages.page,
        log=log,
        serving=not job,  # a scheduled job beside the gateway takes no arming and judges no restart
    )  # `serve` calls its `started()` once it holds the process lock: building a gateway judges and writes nothing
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
        report_disarm=ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key).report_disarm,
        resolve=pages.resolve,
        lapsed=pages.lapsed,
        held=pages.held,
        rings_now=pages.rings_now,
        controls=api.close_deliveries,
        pager_check=pages.check,
        predecessor=pages,
        pager_channels=pager_channels(pager),
        log=log,
        arrival=md.arrival,
        latches=latches,
        page=pages.page,
        now=utcnow,
        auto=chain,
        polls=not job,
    )
    quiet.may_hold = gw.may_hold  # until here it was not known whether a trade is open: a danger rang
    log("built", version=__version__, env=policy.env.value)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return gw, broker, secrets, pages
