"""The scheduled jobs (jobs.yaml), each a function returning an exit code (#724)."""

from __future__ import annotations

import json
from pathlib import Path

from quantdesk_execution.broker.base import Broker, TransportError
from quantdesk_execution.gateway import Gateway
from quantdesk_execution.reconcile import eod
from quantdesk_execution.risk.latches import durable_write

OK, FAILED, REFUSED = 0, 1, 3


def write_health(gw: Gateway, path: Path, version: str) -> None:
    durable_write(path, json.dumps(gw.health_doc(version)))


def arm_window_check(gw: Gateway) -> int:
    """09:20 NY: would an arming be accepted now? Runs the pre-arm checks without arming. 0 ready, 3 not ready."""
    gw.poll()
    if gw.arming is None:
        from quantdesk_execution.runtime import log

        log("arm_window_check", ready=False, codes=["NOT_ARMED", *gw.arm_refused])
        return REFUSED if gw.arm_refused or gw.reconcile_codes else OK
    return OK if gw.armed() else REFUSED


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
    gw.latches.record_day(day, acct.equity - acct.last_equity)
    if not res.ok:
        eod.write_block(data_dir, res)
        gw.page("RECONCILE_MISMATCH")
        return REFUSED
    return OK


def expiry_sweep(gw: Gateway) -> int:
    """15:12 NY on an expiry day: do-not-exercise on every option still held that expires today (H8)."""
    done = gw.dne_sweep()
    return REFUSED if done else OK
