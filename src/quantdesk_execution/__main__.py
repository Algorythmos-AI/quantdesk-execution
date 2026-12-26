"""`python -m quantdesk_execution <command>`. Exit codes tell the truth (#724):

    0  done, and nothing was refused        2  usage error
    1  failed (an error, or the check could not be completed)
    3  refused: the check ran and the answer is no (not armed-ready, a reconcile mismatch, ...)

Commands: `serve` (the gateway), `init` (start the journal once), `pager-check` (09:05 NY: one quiet test per paging
channel, written to /data/pager-check.json), `arm-window-check` (09:20 NY), `eod-reconcile`
(16:45 NY), `expiry-sweep` (11:55 and 14:55 NY; acts from close - 65 min), `account-fields` (the owner's, by hand:
prints the six margin fields of `GET /v2/account`, numbers only), `health` (the image's HEALTHCHECK: reads
/data/health.json).
"""

from __future__ import annotations

import datetime as dt
import json
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol

from quantdesk_core.errors import FailClosedError

OK, FAILED, USAGE, REFUSED = 0, 1, 2, 3
# L1: the serve loop's wait between polls. A poll makes three routine reads (account, open orders, positions) and the
# broker clock every 30 s, so at 2 s the poll alone takes 92 of the routine pool's 100 reads a minute
# (broker/budget.py), and the resolver's lookups (at most 5 a minute) bring routine reads to about 97. What is left is
# small on purpose: an entry asked with the window used up is refused, not delayed. With the trade stream down the
# wait is the same, never shorter: a 1 s wait would ask for 182.
POLL_STREAM_UP_S: Final = 2.0
POLL_STREAM_DOWN_S: Final = 2.0
TICK_S: Final = 60.0  # the once-a-minute work beside the poll: the off-host ping and the publish


def poll_wait_s(stream_healthy: bool) -> float:
    return POLL_STREAM_UP_S if stream_healthy else POLL_STREAM_DOWN_S


def serve_loop(
    stop: threading.Event,
    wait: Callable[[float], object] | None = None,
    *,
    poll: Callable[[], None],
    tick: Callable[[], None],
    stream_healthy: Callable[[], bool],
    log: Callable[..., None],
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """The gateway's loop until `stop` is set: one `poll`, then `tick` when TICK_S has passed since the last one (and
    on the first pass), then one `wait` of `poll_wait_s` seconds (`stop.wait` unless another is given, so setting `stop`
    ends the wait at once). An error in `poll` or `tick` is logged by its class name and the loop goes on to the same
    wait: it never dies and never spins."""
    wait = stop.wait if wait is None else wait
    last_tick: float | None = None
    while not stop.is_set():
        try:
            poll()
            if last_tick is None or monotonic() - last_tick >= TICK_S:
                tick()
                last_tick = monotonic()
        except Exception as e:  # noqa: BLE001 — the loop never dies; the broker-side stops are the backstop
            log("poll_failed", error=e.__class__.__name__)
        wait(poll_wait_s(stream_healthy()))


def _health(path: Path, max_age_s: float = 60.0, now: dt.datetime | None = None) -> int:
    """OK when the gateway wrote a health document in the last `max_age_s` and it is not down. A document stamped in
    the future is not believed (a clock that jumped)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        age = ((now or dt.datetime.now(dt.UTC)) - dt.datetime.fromisoformat(doc["ts"])).total_seconds()
    except (OSError, ValueError, KeyError, TypeError):
        return FAILED
    if age > max_age_s or age < -5 or doc.get("status") == "down":
        return FAILED
    return OK


JOB_PAGES_WAIT_S: Final = 15.0  # a job's last pages: at most this long to deliver them before it exits


class _JobPages(Protocol):
    def close(self, timeout_s: float) -> bool: ...


def finish_job(pages: _JobPages, code: int) -> int:
    """A job's exit: its pages are delivered first (a daemon pager thread dies with the process, page and all). A
    page that did not go out (a priority-5 page lost, or any page left in the job's own spool) turns a clean exit
    into FAILED, so the unit's own alert pages the owner from the host."""
    lost = pages.close(JOB_PAGES_WAIT_S)
    return FAILED if lost and code == OK else code


class _Pages(Protocol):
    def page(self, code: str) -> None: ...


class _Verifies(Protocol):
    account_refused: tuple[str, ...]

    def verify_account(self) -> bool: ...


def account_refused(broker: _Verifies, pages: _Pages, log: Callable[..., None]) -> bool:
    """QD-DEC-0005: the account this process's key opened is not the policy's one account (mismatch, denylisted,
    the wrong kind for the policy): logged and paged URGENT with the codes, never the number. True: the process
    refuses (exit REFUSED); nothing it holds has been or will be sent."""
    if not broker.account_refused:
        return False
    log("refused_to_start", codes=list(broker.account_refused))
    for code in broker.account_refused:
        pages.page(code)
    return True


def verify_to_send(broker: _Verifies, pages: _Pages, log: Callable[..., None]) -> int | None:
    """QD-DEC-0005: a job that sends (the expiry sweep) verifies the account first. None: verified, go on.
    REFUSED: the account was refused, or could not be read (a job has no later poll to try again on); paged."""
    if broker.verify_account():
        return None
    if not account_refused(broker, pages, log):
        log("refused_to_start", codes=["ACCOUNT_UNVERIFIED"])
        pages.page("ACCOUNT_UNVERIFIED")
    return REFUSED


def main(argv: list[str]) -> int:
    commands = (
        "serve",
        "init",
        "pager-check",
        "arm-window-check",
        "eod-reconcile",
        "deliveries-read",
        "expiry-sweep",
        "account-fields",
        "health",
    )
    if len(argv) != 1 or argv[0] not in commands:
        sys.stderr.write("usage: python -m quantdesk_execution " + "|".join(commands) + "\n")
        return USAGE
    from quantdesk_execution.config import Settings, environ, paths_from

    if argv[0] == "health":
        return _health(paths_from(environ()).health)
    try:
        settings = Settings.from_environ(environ())
    except FailClosedError as e:  # QD_ACCOUNT_REF unset: no default account (rule 8)
        sys.stdout.write(json.dumps({"event": "refused_to_start", "codes": list(e.codes)}) + "\n")
        return REFUSED
    if argv[0] == "init":  # E12: the one way a journal starts; refuses when one exists
        from quantdesk_core.ledger import LedgerWriteError

        from quantdesk_execution.outbox.journal import Journal

        try:
            Journal.create(settings.paths.journal, settings.account_ref, dt.datetime.now(dt.UTC))
        except LedgerWriteError:
            sys.stderr.write("a journal already exists (or cannot be written): nothing was changed\n")
            return REFUSED
        return OK
    if argv[0] == "pager-check":  # A9: core's Alerts and its probe only; no gateway, no Pager (see jobs.pager_check)
        from quantdesk_execution import jobs
        from quantdesk_execution.runtime import log, probe_alerts

        return jobs.pager_check(
            settings.paths.data,
            lambda: probe_alerts(settings.paths.data, settings.proxy_url),
            log=log,
        )
    from quantdesk_execution import __version__, jobs
    from quantdesk_execution.lease.locks import process_lock
    from quantdesk_execution.runtime import build, log

    try:
        gw, broker, secrets, pages = build(settings, dict(environ()), job=argv[0] != "serve")
    except FailClosedError as e:
        log("refused_to_start", codes=list(e.codes))
        return REFUSED
    started = time.monotonic()  # the sweep's budget counts its account check too
    run: dict[str, Callable[[], int]] = {
        "arm-window-check": lambda: jobs.arm_window_check(gw),
        "eod-reconcile": lambda: jobs.eod_reconcile(gw, broker, settings.paths.data),
        "deliveries-read": lambda: jobs.deliveries_read(gw, broker, settings.paths.data),
        # QD-DEC-0005: the one job that sends (do-not-exercise) verifies the account first, or exits refused
        "expiry-sweep": lambda: verify_to_send(broker, pages, log) or jobs.expiry_sweep(gw, started=started),
        # read-only: the six margin fields, numbers only (canary step 1)
        "account-fields": lambda: jobs.account_fields(broker, print),
    }
    if argv[0] in run:
        return finish_job(pages, run[argv[0]]())
    with process_lock(settings.paths.lock) as got:
        if not got:
            log("refused_to_start", codes=["GATEWAY_ALREADY_RUNNING"])
            return REFUSED
        gw.auto.started()  # only under the lock: a start that finds an automatic arming still in force suspends
        from quantdesk_core.config import read_broker_keys

        from quantdesk_execution.auto_arm import flat_view
        from quantdesk_execution.broker.stream import TradeUpdatesStream, ws_connector
        from quantdesk_execution.http_api import EngineKeys, Server

        # QD-DEC-0005: before the lease (the first poll) and the trade stream. Refused: page, and exit. Unreadable:
        # start unverified (entries off, arming refused, every send held) until a poll's own read passes.
        if not broker.verify_account():
            if account_refused(broker, pages, log):
                return finish_job(pages, REFUSED)
            log("account_unverified")
        stop = threading.Event()
        refused: list[int] = []
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        stream = TradeUpdatesStream(
            *read_broker_keys(broker.env),  # the adapter's env: the policy's (D-032)
            broker.env,
            gw.on_trade_update,
            on_state=gw.on_stream_state,
            connect=ws_connector(settings.proxy_url),
            log=log,
        )
        threading.Thread(target=stream.run, args=(stop,), name="trade-updates", daemon=True).start()
        srv = Server(gw, EngineKeys.parse(secrets.qd_engine_keys), __version__, settings.internal_port)
        srv.start()
        hc = jobs.dead_mans_switch(log, settings.proxy_url)
        from quantdesk_execution.api_client import ApiClient

        api = ApiClient(settings.api_url, settings.api_key_id, secrets.qd_publish_key)
        flat = flat_view.Writer(gw, settings.paths.data, log)

        def poll() -> None:
            gw.poll()
            jobs.write_health(gw, settings.paths.health, __version__)
            flat.write()  # only for a new good view of the broker, under that read's own time; never raises
            if not refused and account_refused(broker, pages, log):  # a poll's first read found another account
                refused.append(REFUSED)
                stop.set()

        pub = jobs.event_publisher(gw, api, __version__, log)  # O2: started by the first tick

        def tick() -> None:
            jobs.minute_tick(gw, hc, pub, stop, log)

        serve_loop(stop, poll=poll, tick=tick, stream_healthy=lambda: gw.stream_healthy, log=log)
        srv.stop()
        time.sleep(0.1)
        pub.join(2.0)  # it ends within one check; a publish stuck in the api is a daemon thread, left behind
        if refused:
            return finish_job(pages, REFUSED)
    return OK


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
