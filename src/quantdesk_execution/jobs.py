"""The scheduled jobs (jobs.yaml), each a function returning an exit code (#724)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from quantdesk_core import ledger
from quantdesk_core.errors import FailClosedError
from quantdesk_core.hc import HealthChecks

from quantdesk_execution.broker.base import Broker, BrokerError, TransportError
from quantdesk_execution.gateway import DNE_RETRY_S, Gateway
from quantdesk_execution.reconcile import deliveries, eod
from quantdesk_execution.risk.guard import account_fact_codes
from quantdesk_execution.risk.latches import durable_write

OK, FAILED, REFUSED = 0, 1, 3
HC_SLUG = "qd-execution"


def dead_mans_switch(log: Callable[..., None], proxy: str | None = None) -> HealthChecks | None:
    """healthchecks.io, pinged by the serve loop every minute while the journal is healthy (#636). The check and its
    2-minute grace are configured off the host (quantdesk-infra monitoring/healthchecks.md). Without the ping key
    (`qd_hc_ping_key`) the gateway still runs, and says so in its log: the off-host watchdog then pages on silence."""
    try:
        return HealthChecks.from_secrets("execution", proxy=proxy)
    except Exception:  # noqa: BLE001
        log("hc_unavailable")
        return None


def write_health(gw: Gateway, path: Path, version: str) -> None:
    durable_write(path, json.dumps(gw.health_doc(version)))


def readiness_codes(gw: Gateway) -> list[str]:
    """Why an arming would be refused now, computed from reads only: no poll, no sync, no send, no cancel."""
    codes: list[str] = []
    try:
        acct = gw.b.account()
    except TransportError:
        return ["BROKER_UNREADABLE"]
    codes += gw.policy.violations(gw.account_ref, acct.account_number)
    if not acct.tradable:
        codes.append("ACCOUNT_NOT_TRADABLE")
    codes += account_fact_codes(acct, gw.lim)  # F5
    if ledger.verify_chain(gw.j.path):
        codes.append("JOURNAL_CHAIN_BROKEN")
    if eod.blocked(gw.data_dir):
        codes.append("RECONCILE_BLOCK")
    if not gw.contracts_ok():
        codes.append("CONTRACT_MISMATCH")
    try:
        if gw.latches.active(gw.ny_date()):
            codes.append("LATCHED")
    except (OSError, ValueError):
        codes.append("LATCHED")
    cal = gw.market.calendar()
    try:
        if cal is None or cal.session_for(gw.ny_date()) is None:
            codes.append("NO_SESSION_TODAY")
    except FailClosedError:
        codes.append("CALENDAR_NOT_COVERED")
    try:
        cur = gw.lease.store.current(gw.account_ref)
    except Exception:  # noqa: BLE001 — the lease store unreadable is not ready
        cur = None
    if cur is None or cur[0] != gw.lease.holder or not cur[2]:
        codes.append("GATEWAY_NOT_RUNNING")
    return codes


ACCOUNT_FIELDS: Final = (
    "equity",
    "buying_power",
    "options_buying_power",
    "regt_buying_power",
    "maintenance_margin",
    "last_maintenance_margin",
)


def account_fields(broker: Broker, out: Callable[[str], object]) -> int:
    """`python -m quantdesk_execution account-fields`: one read of `GET /v2/account` through the gateway's own adapter,
    printed as one JSON line of the six fields the margin check reads (numbers, or null when the broker did not send
    one). Numbers only: no account number, no status. Read-only; for the owner, before an arming (canary step 1)."""
    try:
        a = broker.account()
    except BrokerError:
        return FAILED
    vals = {k: getattr(a, k) for k in ACCOUNT_FIELDS}
    out(json.dumps({k: None if v is None else float(v) for k, v in vals.items()}))
    return OK


def arm_window_check(gw: Gateway) -> int:
    """09:20 NY: would an arming be accepted? Read-only. 0 ready, 3 not ready (each reason logged and paged)."""
    from quantdesk_execution.runtime import log

    codes = readiness_codes(gw)
    log("arm_window_check", ready=not codes, codes=codes)
    if codes:
        gw.page("ARM_WINDOW_NOT_READY")
        return REFUSED
    return OK


def eod_reconcile(gw: Gateway, broker: Broker, data_dir: Path) -> int:
    """16:45 NY: journal fills vs the broker's FILL activities. A mismatch pages and blocks the next arming."""
    day = gw.ny_date()
    try:
        got = broker.fills(day)
        acct = broker.account()
    except TransportError:
        gw.page("EOD_RECONCILE_BROKER_UNREADABLE")
        return FAILED
    res = eod.compare(eod.journal_fills(gw.oms.s.ob, list(gw.oms.trades.values()), day), got, day)
    try:
        flows = broker.cash_flows(day)  # E24: deposits and withdrawals are not P&L
    except TransportError:
        flows = Decimal(0)
        gw.page("EOD_CASH_FLOWS_UNREADABLE")
    gw.latches.record_day(day, acct.equity - acct.last_equity - flows)
    try:
        events = broker.option_events(day)
    except TransportError:
        gw.page("EOD_OPTION_EVENTS_UNREADABLE")
        events = []
    if deliveries.record(data_dir, day, deliveries.from_events(events), deliveries.kinds(events)):
        gw.page("OPTION_DELIVERY")  # E14: protected by a plain stop next session; closed only by the owner
    if not res.ok:
        eod.write_block(data_dir, res)
        gw.page("RECONCILE_MISMATCH")
        return REFUSED
    return OK


def deliveries_read(gw: Gateway, broker: Broker, data_dir: Path) -> int:
    """07:00 NY: the previous session's exercises and assignments, which Alpaca posts the next day (E14)."""
    cal = gw.market.calendar()
    try:
        prev = cal.previous_session(gw.ny_date()).date if cal is not None else None
    except FailClosedError:
        prev = None
    if prev is None:
        gw.page("DELIVERIES_NO_CALENDAR")
        return FAILED
    try:
        events = broker.option_events(prev) + broker.option_events(gw.ny_date())
    except TransportError:
        gw.page("DELIVERIES_UNREADABLE")
        return FAILED
    if deliveries.record(data_dir, prev, deliveries.from_events(events), deliveries.kinds(events)):
        gw.page("OPTION_DELIVERY")
        return REFUSED
    return OK


def expiry_sweep(gw: Gateway, sleep: Callable[[float], None] = time.sleep) -> int:
    """11:55 and 14:55 NY (the backstop to the gateway's own sweep): on an expiry day, at or after the session's DNE
    time (close - 65 min: 14:55, or 11:55 on a 13:00 half day), do-not-exercise on every option still held that
    expires today (H8). F3: a failed positions read is tried again after each step of DNE_RETRY_S (5 tries over
    2 minutes); when every try failed, DNE_SWEEP_FAILED is paged and the job fails."""
    gw.calendar = gw.market.calendar() or gw.calendar
    # P-CAL: the job reads the broker clock too, so a calendar with no session today, or with another close than
    # the clock's, is found out here as it is in the poll: the sweep is timed off the earlier close, and with a
    # session the calendar lacks it is a failed try (DNE_SWEEP_FAILED after the retries), never a quiet "nothing"
    seen = gw.read_clock()
    close = gw.close_at()
    if close is not None and gw.now() < close - gw.lim.option_dne_before_close:
        return OK  # the 11:55 run on a full day, or the 14:55 run on a half day's morning: not yet
    # a calendar with no session today is believed only once the clock has been read: until then it is a failed try
    done = gw.dne_sweep() if seen or close is not None else None
    for wait in DNE_RETRY_S:
        if done is not None:
            break
        sleep(wait)
        seen = seen or gw.read_clock()
        done = gw.dne_sweep() if seen or gw.close_at() is not None else None
    if done is None:
        if gw.swept_today():
            return OK  # the gateway's own poll has finished today's sweep: nothing is left for this backstop
        gw.page("DNE_SWEEP_FAILED")
        return FAILED
    return REFUSED if done else OK


def publish(gw: Gateway, api: Any, version: str) -> None:
    """Snapshot, new order events and health to quantdesk-api (api convention: every 60 s, key gateway-1).
    Never raises: the api being down changes nothing for trading; the events are sent again next time."""
    try:
        with gw.lock:
            snap, events, health = gw.snapshot_doc(), gw.new_order_events(), gw.health_doc(version)
        api.ingest("snapshot", snap)
        api.ingest("health", health)
        if events and api.ingest("order_events", events):
            with gw.lock:
                gw.mark_published(events)
    except Exception:  # noqa: BLE001
        return
