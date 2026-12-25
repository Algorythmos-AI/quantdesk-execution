"""The scheduled jobs (jobs.yaml), each a function returning an exit code (#724)."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import threading
import time
import weakref
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, NamedTuple, Protocol

from quantdesk_core.alerts import PROBE_VERDICTS
from quantdesk_core.clock import ET, REGULAR_CLOSE, to_utc_iso
from quantdesk_core.errors import FailClosedError
from quantdesk_core.hc import HealthChecks

from quantdesk_execution.auto_arm import clean, marker
from quantdesk_execution.broker.base import Broker, BrokerError, TransportError
from quantdesk_execution.gateway import (
    DNE_RETRY_S,
    PAGER_CHANNELS,
    PAGER_CHECK_FILE,
    PAGER_CHECK_SCHEMA,
    Gateway,
)
from quantdesk_execution.reconcile import deliveries, eod
from quantdesk_execution.risk.latches import durable_remove, durable_write
from quantdesk_execution.types import BrokerOrder, Position

OK, FAILED, REFUSED = 0, 1, 3
HC_SLUG = "qd-execution"


def _no_log(event: str, **fields: Any) -> None:
    return None


def dead_mans_switch(log: Callable[..., None], proxy: str | None = None) -> HealthChecks | None:
    """healthchecks.io, pinged by the serve loop every minute: success while fit, /fail with a reason (#636, B1). The
    check's 2-minute grace is configured off the host (quantdesk-infra monitoring/healthchecks.md). Without the ping key
    (`qd_hc_ping_key`) the gateway still runs, and says so in its log: the off-host watchdog then pages on silence."""
    try:
        return HealthChecks.from_secrets("execution", proxy=proxy)
    except Exception:  # noqa: BLE001
        log("hc_unavailable")
        return None


# W1: beside health.json, the lease the process writing it holds (its holder, and its fencing token or null), stamped
# like it: health@1 is a closed contract, so the lease cannot ride in the health document itself
HEALTH_LEASE_FILE: Final = "health-lease.json"


def write_health(gw: Gateway, path: Path, version: str) -> None:
    doc = gw.health_doc(version)
    token = gw.lease.token if gw.lease.held() else None
    held = {"ts": doc["ts"], "status": "ok", "holder": gw.lease.holder, "token": token}
    durable_write(path.with_name(HEALTH_LEASE_FILE), json.dumps(held))
    durable_write(path, json.dumps(doc))


# The 09:20 check's second read of the lease row comes this long after a first one that failed. The job starts cold: its
# first read connects and sets the connection up, which can take longer than the store waits (LIMIT_S, 2 s) and goes on
# meanwhile. The second read has to come before the store would end that call (LINK_S, 10 s after it began).
LEASE_RETRY_S: Final = 7.0


def readiness_codes(gw: Gateway, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """Why an arming would be refused now, computed from reads only: no poll, no sync, no send, no cancel.

    The refusals an arming applies too come from `Gateway.common_arm_codes` (W6), with today's coverage read from a
    calendar fetched now (this process holds none). Only here: BROKER_UNREADABLE (the account read failed),
    NO_SESSION_TODAY (no session today, or no calendar at all) and `serve_codes`: GATEWAY_NOT_RUNNING, or serve's own
    RECONCILE_UNCLEAN and CALENDAR_NOT_COVERED."""
    try:
        acct = gw.b.account()
    except TransportError:
        return ["BROKER_UNREADABLE"]
    cal = gw.market.calendar()
    covered, session = False, False
    if cal is not None:
        try:
            session = cal.session_for(gw.ny_date()) is not None
            covered = True
        except FailClosedError:
            pass
    codes = gw.common_arm_codes(acct, calendar_covered=covered)
    if cal is None or (covered and not session):
        codes.append("NO_SESSION_TODAY")
    codes += serve_codes(gw, sleep)
    return list(dict.fromkeys(codes))


# W1: serve's own checks that an arming applies too, by their health@1 name. The lease is not among them: its
# liveness is read from the lease store and the journal, and a renewal that failed once at 09:19 must not page.
# A check missing from serve's document is reported as failing: a document without it proves nothing.
SERVE_CHECKS: Final = {
    "reconcile": "RECONCILE_UNCLEAN",
    "calendar": "CALENDAR_NOT_COVERED",
    "calendar_fresh": "CALENDAR_STALE",
}


def _last_lease(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    for r in reversed(records):
        if r.get("schema") == "quantdesk/control@1" and r.get("type") == "lease":
            return dict(r)
    return None


def _lease_row(gw: Gateway, sleep: Callable[[float], None]) -> tuple[str, int, bool] | None:
    """The row as the store has it. A read that fails is tried once more: a slow first answer is no reason to page. A
    row that was read, whatever it says, is not asked for again."""
    try:
        return gw.lease.store.current(gw.account_ref)
    except Exception:  # noqa: BLE001 — the second one speaks for the store
        sleep(LEASE_RETRY_S)
        return gw.lease.store.current(gw.account_ref)


def serve_codes(gw: Gateway, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """W1: is the serving gateway running? A job's own holder id is its own (unique per process, E11), so it is never
    compared with the lease's. Running means both:

    - the lease store's row for the account is held and unexpired, and its (holder, fencing token) is the last
      `lease` record in the journal: the row belongs to the process that writes this journal;
    - serve's health document is fresh and not down, by the image HEALTHCHECK's own rule (`__main__._health`:
      written in the last 60 s, not stamped ahead of the clock). serve writes it after every poll, every 1 to 5 s;
    - the lease written beside it (HEALTH_LEASE_FILE, fresh by the same rule) names that same holder and token: the
      process writing the health holds the lease (a second serve that started inside the lease's life and could
      not take it writes its own holder and no token).

    Any read that fails (the lease row's twice, `_lease_row`), or a document that makes no sense, is
    GATEWAY_NOT_RUNNING (fail closed). When serve is running, its reconcile and calendar checks (SERVE_CHECKS) are reported as their arming codes."""
    from quantdesk_execution.__main__ import OK as HEALTH_OK
    from quantdesk_execution.__main__ import _health

    path = gw.data_dir / "health.json"
    try:
        cur = _lease_row(gw, sleep)
        last = _last_lease(gw.j.records())
        if cur is None or last is None or not cur[2]:
            return ["GATEWAY_NOT_RUNNING"]
        if last.get("account_ref") != gw.account_ref or (cur[0], cur[1]) != (last.get("holder"), last.get("token")):
            return ["GATEWAY_NOT_RUNNING"]
        if _health(path, now=gw.now()) != HEALTH_OK:
            return ["GATEWAY_NOT_RUNNING"]
        lease_path = path.with_name(HEALTH_LEASE_FILE)
        if _health(lease_path, now=gw.now()) != HEALTH_OK:
            return ["GATEWAY_NOT_RUNNING"]
        writer = json.loads(lease_path.read_text(encoding="utf-8"))
        if (writer["holder"], writer["token"]) != (cur[0], cur[1]):
            return ["GATEWAY_NOT_RUNNING"]
        status = {c["name"]: c["status"] for c in json.loads(path.read_text(encoding="utf-8"))["checks"]}
        return [code for name, code in SERVE_CHECKS.items() if status.get(name) != "ok"]
    except Exception:  # noqa: BLE001 — the store, the journal or the health document unreadable: not running
        return ["GATEWAY_NOT_RUNNING"]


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


def arm_window_check(gw: Gateway, sleep: Callable[[float], None] = time.sleep) -> int:
    """09:20 NY: would an arming be accepted? Read-only. 0 ready, 3 not ready (each reason logged and paged)."""
    from quantdesk_execution.runtime import log

    codes = readiness_codes(gw, sleep)
    log("arm_window_check", ready=not codes, codes=codes)
    if codes:
        gw.page("ARM_WINDOW_NOT_READY")
        return REFUSED
    return OK


class Prober(Protocol):
    """What the pager check needs of core's `Alerts`: one quiet test per channel (`Alerts.probe`)."""

    def probe(self) -> dict[str, str]: ...


def pager_check(
    data_dir: Path,
    alerts: Callable[[], Prober],
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    log: Callable[..., None] = _no_log,
) -> int:
    """09:05 NY, Monday to Friday (A9): one `Alerts.probe()`, one quiet test per channel (Telegram silent; Pushover
    `users/validate.json` and a priority -1 message), never a priority 4 or 5 page (decision 4). Its verdict is written
    to `<data>/pager-check.json` atomically (temp file, fsync, rename): the New York date, the time the check started
    (UTC ISO-8601 with an offset) and one verdict per channel (`accepted`, `refused`, `unreachable`,
    `not_configured`). Arming and the 09:20 check read it (`gateway.pager_check_passed`, PAGER_UNVERIFIED).

    It shares the gateway's alerts root on purpose (it tests the gateway's channels) but builds no Pager, no gateway,
    no broker and no lease, and calls nothing but `probe()`. core's probe reads each channel's refusal hold there and
    writes one file: `spool/pushover/.last`, the time of its Pushover requests, so that a page the gateway spooled for
    Pushover still waits its 5 s retry gap after the probe. It never flushes, claims or writes a spooled page, a latch
    or a 60 s marker.

    The earlier verdict is removed (unlink, folder fsync) before anything is built or probed, so a run that fails, is
    killed at its 120 s timeout or cannot write never leaves an earlier pass from the same day standing: a missing
    file refuses arming. An `Alerts` that cannot be built (a bad Telegram pair) or a probe that raises still writes a
    failing verdict.

    0 both channels accepted; 3 the check ran and a channel did not accept (the unit's dead-man ping says /fail);
    1 the earlier verdict could not be removed (nothing is probed; it is replaced by a failing verdict where the
    folder allows a rename, so arming then reads a failure; where the folder refuses both, an earlier pass from the
    same New York day stays readable to arming and only this exit 1 says so) or the new one could not be written."""
    started = now().astimezone(dt.UTC)
    path = data_dir / PAGER_CHECK_FILE

    def verdict(channels: dict[str, str]) -> str:
        doc = {
            "schema": PAGER_CHECK_SCHEMA,
            "ny_date": started.astimezone(ET).date().isoformat(),
            "ts": to_utc_iso(started),
            "channels": channels,
        }
        return json.dumps(doc, sort_keys=True)

    try:
        durable_remove(path)
    except OSError as e:
        log("pager_check_unremovable", error=e.__class__.__name__)
        with contextlib.suppress(OSError):  # by rename; if this fails too, the old pass stays and only the exit says so
            durable_write(path, verdict(dict.fromkeys(PAGER_CHANNELS, "unreachable")))
        return FAILED
    try:
        prober = alerts()
    except Exception as e:  # noqa: BLE001 — no Alerts (a bad Telegram pair): nothing could be tested
        log("pager_check_unavailable", error=e.__class__.__name__)
        got: dict[str, str] = {}
        fallback = "not_configured"
    else:
        fallback = "unreachable"
        try:
            got = dict(prober.probe())
        except Exception as e:  # noqa: BLE001 — a probe that raises proved nothing
            log("pager_check_failed", error=e.__class__.__name__)
            got = {}
    channels = {c: v if (v := got.get(c)) in PROBE_VERDICTS else fallback for c in PAGER_CHANNELS}
    passed = all(v == "accepted" for v in channels.values())
    try:
        durable_write(path, verdict(channels))
    except OSError:
        log("pager_check_unwritable")  # the earlier verdict is already gone: a missing file refuses arming
        return FAILED
    log("pager_check", ny_date=started.astimezone(ET).date().isoformat(), passed=passed, **channels)
    return OK if passed else REFUSED


# a read of the end-of-day run that got no answer is asked once more, this much later
EOD_AGAIN_S: Final = 2.0
# and not when the run is older than this: from a second try begun by then on, at most five calls are left (the
# positions again, the fills, the account, the cash flows and the option events), and the run is under 3 minutes
EOD_AGAIN_BY_S: Final = 110.0


class _Asks:
    """How the end-of-day run reads the broker: once, and once more when no answer came (`TransportError.no_answer`:
    a timeout, no connection or a dropped one, a proxy's refusal, a 5xx, a 429). Never after a refusal, nor for an
    answer that cannot be used."""

    def __init__(self, gw: Gateway) -> None:
        self.sleep, self.monotonic = gw.oms.sleep, gw.monotonic
        self.began = self.monotonic()

    def __call__[T](self, read: Callable[[], T]) -> T:
        try:
            return read()
        except TransportError as e:
            if not e.no_answer or self.monotonic() - self.began + EOD_AGAIN_S > EOD_AGAIN_BY_S:
                raise
        self.sleep(EOD_AGAIN_S)
        return read()


def eod_reconcile(gw: Gateway, broker: Broker, data_dir: Path) -> int:
    """16:45 NY: the reconcile and its result file (`_eod_run`), then the first automatic night is judged."""
    started = gw.ny_now()  # the day and the hour, here and once: midnight or the close during a read changes neither
    out: dict[str, Any] = {"started": started}
    code = _eod_run(gw, broker, data_dir, out)
    return _auto_night(gw, data_dir, started.date(), code, out.get("held"))


def _eod_run(gw: Gateway, broker: Broker, data_dir: Path, out: dict[str, Any]) -> int:
    """16:45 NY: journal fills vs the broker's FILL activities. A mismatch pages and blocks the next arming.

    EODF: fills that agree are not enough. From the session's close on, a position the broker still holds, or a trade
    of ours still open (`eod.open_trades`), is EOD_NOT_FLAT: paged, the next arming blocked and the exit code as for a
    mismatch. So is an open order at the broker whose client id is in our journal, whatever its leg or its trade says
    (`eod.open_of_ours`). Only the account and the positions are read before the block and the page, and the open
    orders too when those show nothing open. An entry given up as absent is over only when they were read and do not
    hold it, and the positions, read once more after them, still show nothing. No read or write that fails after
    these takes the outcome away. When several things are true each is paged, and the first of these is the outcome: a
    mismatch, not flat, the fills or the account not read or another account's (EOD_RECONCILE_BROKER_UNREADABLE), the
    positions not read (EOD_POSITIONS_UNREADABLE). The last two are failed runs: never OK, and no block. Before the close something still open is not judged: no page and no block for it,
    and not OK either (refused, EOD_RECONCILE_FAILED). The day and the hour are those of the run's start.

    The account, the positions, the open orders and the fills are each asked once more, 2 s later, when no answer
    came (`_Asks`); the slowest run is under 3 minutes (docs/reconcile.md section 2).

    A block that cannot be written is paged (EOD_BLOCK_UNWRITTEN) after its own page. A part of the day's
    record that fails on a night with an outcome above is paged (EOD_RECONCILE_FAILED); on a flat one it is raised.

    H4: every run writes `eod/<date>.json`, whatever its outcome, an exception included (written, then re-raised).
    A figure it could not read is null there, never 0. A result file that cannot be written pages; it fails a run
    that was otherwise OK. `out["held"]` is for the judgement of the night: the positions this run read, None when it
    could not."""
    started: dt.datetime = out["started"]
    out.update(code="EOD_RECONCILE_FAILED", res=None, held=None)
    try:
        with getattr(broker, "one_run", contextlib.nullcontext)():
            exit_code = _eod_reconcile(gw, broker, _Asks(gw), data_dir, started, out)
    except BaseException:
        _eod_result(gw, data_dir, started, out)
        raise
    return exit_code if _eod_result(gw, data_dir, started, out) or exit_code != OK else FAILED


def _lost_page(data_dir: Path, day: dt.date) -> bool | None:
    """Was a page of this service lost on `day`: True, False ("none known lost") or None ("not known", which is
    not clean). The source, with what it can and cannot see, is `auto_arm.clean.own_pages_lost`."""
    return clean.own_pages_lost(data_dir, day)


def _suspend(gw: Gateway, data_dir: Path, code: str) -> None:
    """Write the suspended marker for a stop this job found. A marker that cannot be written is paged."""
    try:
        marker.write(data_dir, code, gw.now())
    except Exception:  # noqa: BLE001 — told by its page, never raised over the run's outcome
        gw.log("auto_suspend_unwritten", code=code)
        gw.page("AUTO_SUSPEND_UNWRITTEN")


def _auto_night(gw: Gateway, data_dir: Path, day: dt.date, code: int, held: list[Position] | None) -> int:
    """The first automatic night's judgement (`auto_arm.clean`), after the reconcile and its result file. Nothing
    is read or written on a night with no automatic arming, once the first night has passed, or before that day's
    close (the job run by hand in the session). `held`: the positions the run has read, None when it could not; nothing
    is asked of the broker here. A night that is not clean is paged (a notice; its reasons are logged). One that the owner
    ended himself, or whose end is not known, is only logged (`held`). A verdict that
    could not be written pages and fails a run that was otherwise OK."""
    if not clean.due(data_dir, day):
        return code
    gw.calendar = gw.market.calendar() or gw.calendar
    close = gw.close_at()
    if not clean.over(day, gw.now(), close):
        gw.log("auto_night", judged=False, reasons=["SESSION_NOT_OVER"])
        return code
    try:
        records, journal_ok = gw.j.records(), not gw.j.problems
    except Exception:  # noqa: BLE001 — a journal that cannot be read is not a clean night
        records, journal_ok = None, False
    out = clean.settle_night(
        data_dir,
        day,
        gw.now(),
        positions=held,
        reconcile_ok=code == OK,
        journal_ok=journal_ok,
        records=records,
        lost_page=_lost_page(data_dir, day),
        close=close,
        result_unknown=any(t.result_unknown and t.date == day.isoformat() for t in gw.oms.trades.values()),
    )
    if out.verdict is not None:
        v = out.verdict
        why_held = {"held": list(v.held)} if v.held else {}
        gw.log("auto_night", judged=True, clean=v.clean, traded=v.traded, reasons=list(v.reasons), **why_held)
        if not v.clean:
            gw.page(clean.NOT_CLEAN)
    if not out.written:
        gw.page("AUTO_NIGHT_UNWRITTEN")
        return FAILED if code == OK else code
    return code


def _eod_reconcile(
    gw: Gateway, broker: Broker, ask: _Asks, data_dir: Path, started: dt.datetime, out: dict[str, Any]
) -> int:
    day = started.date()
    refused = _another_account(broker, ask)
    held, read = ([], False) if refused else _positions(broker, ask)
    # what is known decides, also when the positions were not read. Only our own account's say that a contract is gone
    symbols = {p.symbol for p in held} if read and broker.account_verified else None
    trades, outbox = list(gw.oms.trades.values()), gw.oms.s.ob
    # first what is open whatever the open orders say: it does not wait for their read
    something_open = bool(held) or bool(eod.open_trades(trades, outbox, symbols, set(), started))
    not_flat = something_open and _not_flat(gw, data_dir, started, out)
    if not read and not refused:
        gw.page("EOD_POSITIONS_UNREADABLE")
    # one read of the open orders, for the decision below and for the orphans
    orders, working = (None, None) if refused else _open_orders(broker, ask)
    out["orphans"] = _orphans(gw, orders)
    read_again = True
    if not something_open:  # then an order of ours among them, or an entry given up as absent
        ours = eod.open_of_ours(outbox, orders or [])
        something_open = bool(ours) or bool(eod.open_trades(trades, outbox, symbols, working, started))
        if not something_open and any(t.active for t in trades):
            # an absent entry would be let go: it can have been filled between the two reads, so the positions again
            held, read_again = _positions(broker, ask)
            symbols = {p.symbol for p in held} if read_again else None
            something_open = bool(held) or bool(eod.open_trades(trades, outbox, symbols, working, started))
        not_flat = something_open and _not_flat(gw, data_dir, started, out)
        if not read_again:
            gw.page("EOD_POSITIONS_UNREADABLE")
    out["held"] = held if read and read_again else None  # what the night is judged by: these reads, no other
    unreadable, errors = (True, []) if refused else _eod_records(gw, broker, ask, data_dir, day, out)
    for code in getattr(broker, "account_refused", ()):  # the policy's codes, as the service pages them at its start
        gw.page(code)
    res: eod.EodResult | None = out["res"]
    if res is not None and not res.ok:
        out["code"] = "RECONCILE_MISMATCH"
        _block_and_page(gw, out, "RECONCILE_MISMATCH", lambda: eod.write_block(data_dir, res))
        _suspend(gw, data_dir, "RECONCILE_MISMATCH")  # also with no arming: the next automatic night stays off
        exit_code = REFUSED
    elif not_flat:
        exit_code = REFUSED
    elif unreadable:
        out["code"] = "EOD_RECONCILE_BROKER_UNREADABLE"
        exit_code = FAILED
    elif something_open:  # before the close: no fault, and not OK. No page, no block, the code of a run not done
        if errors:
            raise errors[0]
        exit_code = REFUSED
    elif not read:  # not known to be flat: never OK
        out["code"] = "EOD_POSITIONS_UNREADABLE"
        exit_code = FAILED
    elif errors:  # a flat night whose record could not be made: raised, as any fault of a job is
        raise errors[0]
    else:
        out["code"] = "OK"
        exit_code = OK
    if unreadable:
        gw.page("EOD_RECONCILE_BROKER_UNREADABLE")
    if errors:  # the outcome above stands; a part of the day's record is missing, and the owner is told that too
        _log_eod_errors(errors)
        gw.page("EOD_RECONCILE_FAILED")
    return exit_code


def _another_account(broker: Broker, ask: _Asks) -> bool:
    """QD-DEC-0005: a job starts unverified, so this run's own read of the account is put to the owner's policy, as
    the service's is at its start. True: the key opened another account, and nothing of it is read or judged. An
    account that cannot be read is not refused: what its key shows as held still counts, `_eod_records` reads it once
    more, and until a read passes the run is never OK."""
    if broker.account_verified:
        return False
    try:
        ask(broker.account)
    except Exception:  # noqa: BLE001 — not read, so nothing is known of it
        return bool(getattr(broker, "account_refused", ()))
    return not broker.account_verified


def _not_flat(gw: Gateway, data_dir: Path, started: dt.datetime, out: dict[str, Any]) -> bool:
    """Something is still held or open. Before the close that is not judged (False). From then on the night is not
    flat, and its block and page go out here, at once: nothing read or written after this can take them away."""
    if _before_close(gw, started):
        return False
    out["code"], out["not_flat"] = eod.NOT_FLAT, True
    _block_and_page(gw, out, eod.NOT_FLAT, lambda: eod.write_not_flat_block(data_dir, started.date()))
    return True


def _before_close(gw: Gateway, now: dt.datetime) -> bool:
    """True only when the calendar says that at `now`, the run's start, the day's session had yet to close (13:00 on
    a half day). No session closes after 16:00, so the 16:45 run asks nobody. With no session that day, or no calendar
    that answers for it, the night is judged: the stricter way."""
    if now.time() >= REGULAR_CLOSE:
        return False
    try:
        cal = gw.market.calendar()
        session = None if cal is None else cal.session_for(now.date())
    except Exception:  # noqa: BLE001 — nothing says that the session is still open
        return False
    return session is not None and now < session.close


def _block_and_page(gw: Gateway, out: dict[str, Any], code: str, write: Callable[[], None]) -> None:
    """The block, then at once its page: a run ended at any later step has done both. A block that cannot be written
    never takes the page with it; it is paged too (once a run) and noted for the result file, because then nothing
    refuses the next arming but the owner, who must know it."""
    told = out.get("block_unwritten", False)
    try:
        write()
        out["block_unwritten"] = False
    except Exception as e:  # noqa: BLE001 — told by EOD_BLOCK_UNWRITTEN, never raised over the outcome
        _log_eod_errors([e])
        out["block_unwritten"] = True
    gw.page(code)
    if out["block_unwritten"] and not told:
        gw.page("EOD_BLOCK_UNWRITTEN")


def _eod_records(
    gw: Gateway, broker: Broker, ask: _Asks, data_dir: Path, day: dt.date, out: dict[str, Any]
) -> tuple[bool, list[Exception]]:
    """The fills compared (`out["res"]`), the day's result for the week latch, and the deliveries. Returns whether
    the fills or the account could not be read (then nothing after them is done), and every other error. It raises
    nothing: what the run already knows must reach the owner whatever fails here."""
    try:
        fills = ask(lambda: broker.fills(day))
        if getattr(fills, "malformed", 0):  # a row that says no whole quantity: not a comparison to believe
            return True, []
        out["res"] = eod.compare(eod.journal_fills(gw.oms.s.ob, list(gw.oms.trades.values()), day), fills, day)
        acct = ask(broker.account)
    except BrokerError:  # unreachable, or refused (401/403)
        return True, []
    except Exception as e:  # noqa: BLE001 — kept for the caller, which decides what the run ends as
        return False, [e]
    if not broker.account_verified:  # read at last, and another account's: neither its fills nor its day are ours
        out["res"] = None
        return True, []
    errors: list[Exception] = []
    try:
        try:
            flows = broker.cash_flows(day)  # E24: deposits and withdrawals are not P&L
        except TransportError:
            flows = Decimal(0)
            gw.page("EOD_CASH_FLOWS_UNREADABLE")
        gw.latches.record_day(day, acct.equity - acct.last_equity - flows)
    except Exception as e:  # noqa: BLE001 — as above
        errors.append(e)
    try:
        try:
            events = broker.option_events(day)
        except TransportError:
            gw.page("EOD_OPTION_EVENTS_UNREADABLE")
            events = []
        if deliveries.record(data_dir, day, deliveries.from_events(events), deliveries.kinds(events)):
            gw.page("OPTION_DELIVERY")  # E14: protected by a plain stop next session; closed only by the owner
    except Exception as e:  # noqa: BLE001 — as above
        errors.append(e)
    return False, errors


def _log_eod_errors(errors: list[Exception]) -> None:
    from quantdesk_execution.runtime import log

    log("eod_reconcile_incomplete", errors=[e.__class__.__name__ for e in errors])


def _open_orders(broker: Broker, ask: _Asks) -> tuple[list[BrokerOrder] | None, set[str] | None]:
    """The broker's open orders, None when unreadable; and the client ids an entry given up as absent is looked for
    in, None also when a row of the answer names none: the entry's own order could be that row."""
    try:
        orders = ask(broker.open_orders)
        return orders, None if getattr(orders, "malformed", 0) else eod.working_ids(orders)
    except Exception:  # noqa: BLE001 — unknown, never "none", and never a reason the reconcile does not run
        return None, None


def _orphans(gw: Gateway, orders: list[BrokerOrder] | None) -> int | None:
    """H4: the open broker orders the journal does not hold, for the end-of-day file; None when unreadable."""
    if orders is None:
        return None
    try:
        return eod.orphans(gw.oms.s.ob, list(gw.oms.trades.values()), orders)
    except Exception:  # noqa: BLE001 — as above: unknown, never 0
        return None


def _positions(broker: Broker, ask: _Asks) -> tuple[list[Position], bool]:
    """EODF: the positions the broker holds at the end of the day, by this run's own read (a row of quantity zero is
    not one), and whether they were read whole: False when the read failed or a row of it was malformed. What did
    read is still held."""
    try:
        rows = ask(broker.positions)
        return [p for p in rows if p.is_held], not getattr(rows, "malformed", 0)
    except Exception:  # noqa: BLE001 — not known to be flat: never "none held"; the run fails for it
        return [], False


def _eod_result(gw: Gateway, data_dir: Path, started: dt.datetime, out: dict[str, Any]) -> bool:
    """Write `eod/<date>.json`, for the day of the run's start and stamped with it; on failure page
    EOD_RESULT_UNWRITTEN (a notice) and return False. Never raises."""
    try:
        eod.write_result(
            data_dir,
            started.date(),
            started,
            out["code"],
            res=out["res"],
            orphan_count=out.get("orphans"),
            block_unwritten=out.get("block_unwritten", False),
            not_flat=out.get("not_flat", False),
        )
    except Exception:  # noqa: BLE001 — evidence: its loss is paged, never raised over the reconcile's own outcome
        with contextlib.suppress(Exception):
            gw.page("EOD_RESULT_UNWRITTEN")
        return False
    return True


# the calendar dates deliveries-read reads, previous session through today, at most: a long holiday weekend is 5
DELIVERIES_MAX_DAYS: Final = 10


def deliveries_read(gw: Gateway, broker: Broker, data_dir: Path) -> int:
    """07:00 NY: the previous session's exercises and assignments, which Alpaca posts the next day (E14). Every
    calendar date from the previous session through today is read, so activity the broker dates on a holiday or a
    weekend between them is not missed (on Mon 28 Dec 2026: Thu 24 to Mon 28). All of it is recorded under the
    previous session's date. A span longer than DELIVERIES_MAX_DAYS is a calendar that cannot be right: paged, failed."""
    cal = gw.market.calendar()
    today = gw.ny_date()
    try:
        prev = cal.previous_session(today).date if cal is not None else None
    except FailClosedError:
        prev = None
    if prev is None or not 0 < (today - prev).days < DELIVERIES_MAX_DAYS:
        gw.page("DELIVERIES_NO_CALENDAR")
        return FAILED
    try:
        events = [e for n in range((today - prev).days + 1) for e in broker.option_events(prev + dt.timedelta(days=n))]
    except TransportError:
        gw.page("DELIVERIES_UNREADABLE")
        return FAILED
    if deliveries.record(data_dir, prev, deliveries.from_events(events), deliveries.kinds(events)):
        gw.page("OPTION_DELIVERY")
        return REFUSED
    return OK


# expiry-sweep's systemd limit (RuntimeMaxSec): jobs.yaml's `timeout_s`, which a test holds equal to this
EXPIRY_SWEEP_TIMEOUT_S: Final = 600
JOB_START_ALLOWANCE_S: Final = 30.0  # a job's start before its work (journal, lease store, pager), at most


def dne_reserve_s() -> float:
    """What expiry-sweep keeps back from its timeout so DNE_SWEEP_FAILED always goes out and the job closes: one broker
    call already under way when the time is checked (its connect and read timeouts), the page's direct send
    (JOIN_TIMEOUT_S), the job's close (JOB_PAGES_WAIT_S), one more flush per channel, and the job's start."""
    from quantdesk_core.alerts import JOIN_TIMEOUT_S

    from quantdesk_execution.__main__ import JOB_PAGES_WAIT_S
    from quantdesk_execution.broker.base import CALL_CONNECT_S, CALL_READ_S

    call = CALL_CONNECT_S + CALL_READ_S
    return call + JOIN_TIMEOUT_S + JOB_PAGES_WAIT_S + 2 * JOIN_TIMEOUT_S + JOB_START_ALLOWANCE_S


def expiry_sweep(
    gw: Gateway,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    timeout_s: float = EXPIRY_SWEEP_TIMEOUT_S,
    started: float | None = None,
) -> int:
    """11:55 and 14:55 NY (the backstop to the gateway's own sweep): on an expiry day, at or after the session's DNE
    time (close - 65 min: 14:55, or 11:55 on a 13:00 half day), do-not-exercise on every option still held that
    expires today (H8). F3: a failed positions read is tried again after each step of DNE_RETRY_S (5 tries over
    2 minutes); when every try failed, DNE_SWEEP_FAILED is paged and the job fails.

    The job keeps a budget: its timeout less `dne_reserve_s()`. No retry starts, and no further instruction is sent,
    once the budget is spent; the contracts not yet instructed are logged and DNE_SWEEP_FAILED is paged, so the page
    always goes out before the job is killed, however many contracts expire today. `started` is `monotonic`'s reading
    from before the job's account check (QD-DEC-0005): the time that check took comes off the budget."""
    end = (monotonic() if started is None else started) + timeout_s - dne_reserve_s()
    spent: list[bool] = []

    def in_time() -> bool:
        if monotonic() < end:
            return True
        spent.append(True)
        return False

    gw.calendar = gw.market.calendar() or gw.calendar
    # P-CAL: the job reads the broker clock too, so a calendar with no session today, or with another close than
    # the clock's, is found out here as it is in the poll: the sweep is timed off the earlier close, and with a
    # session the calendar lacks it is a failed try (DNE_SWEEP_FAILED after the retries), never a quiet "nothing"
    seen = gw.read_clock()
    close = gw.close_at()
    if close is not None and gw.now() < close - gw.lim.option_dne_before_close:
        return OK  # the 11:55 run on a full day, or the 14:55 run on a half day's morning: not yet
    # a calendar with no session today is believed only once the clock has been read: until then it is a failed try
    done = gw.dne_sweep(in_time=in_time) if seen or close is not None else None
    for wait in DNE_RETRY_S:
        if done is None and not spent and monotonic() + wait >= end:
            spent.append(True)  # no time for this wait and another try
        if done is not None or spent:
            break
        sleep(wait)
        seen = seen or gw.read_clock()
        done = gw.dne_sweep(in_time=in_time) if seen or gw.close_at() is not None else None
    if done is None:
        if gw.swept_today():
            return OK  # the gateway's own poll has finished today's sweep: nothing is left for this backstop
        # the contracts still to instruct, and whether the budget ended the tries rather than the retries running out
        gw.log("dne_sweep_failed", contracts=list(gw.dne_left), out_of_time=bool(spent))
        gw.page("DNE_SWEEP_FAILED")
        return FAILED
    return REFUSED if done else OK


PUBLISH_LOCK_S: Final = 0.5  # how long a publish waits for the gateway lock before it skips the beat
EVENT_ASIDE_MAX: Final = 100  # order events set aside as ahead of the api's clock, at most
EVENT_SKIP_AFTER: Final = 3  # refusals in a row, alone and as INVALID, after which one order event is passed over
EVENT_BATCH: Final = 500  # order events in one send (the api takes at most 500 and stores all or none)


class Published(NamedTuple):
    """What one publish did."""

    sends: int  # signed sends made
    more: bool = False  # the order events sent were a full batch the api took: more are waiting
    ok: bool = True  # the api took every send, and the journal could be read
    again: bool = False  # nothing was built: the gateway lock was busy, and the beat is still owed


def publish(gw: Gateway, api: Any, version: str, log: Callable[..., None] = _no_log) -> Published:
    """Snapshot, health and new order events to quantdesk-api (api convention: every 60 s, key gateway-1; O2: and
    after a journalled order event, `EventPublisher`). Never raises: the api being down changes nothing for
    trading; the events are sent again next time.

    The gateway lock is held only to build the snapshot and the health document from memory; no send is made under
    it. The snapshot and the health document go first, and only then is the journal read for the new order events
    (`publish_events`), so a journal that cannot be read never keeps the heartbeat from the api."""
    sends, ok = 0, True
    try:
        # the poll holds the gateway lock for as long as its broker reads take: the beat is skipped rather than
        # kept waiting behind it (the next event or the next tick sends the documents)
        feed = gw.feed
        if not gw.lock.acquire(timeout=PUBLISH_LOCK_S):
            if not feed.lock_busy:  # one line when it becomes busy and one when it clears, not one a beat
                feed.lock_busy = True
                log("publish_lock_busy")
            return Published(0, False, False, again=True)
        try:
            snap, health = gw.snapshot_doc(), gw.health_doc(version)
        finally:
            gw.lock.release()
        if feed.lock_busy:
            feed.lock_busy = False
            log("publish_lock_free")
        sends += 1
        ok = bool(api.ingest("snapshot", snap)) and ok
        sends += 1
        ok = bool(api.ingest("health", health)) and ok
    except Exception:  # noqa: BLE001
        return Published(sends, False, False)
    late = _send_aside(gw, api, log)
    ev = publish_events(gw, api, log=log)
    return Published(sends + late + ev.sends, ev.more, ok and ev.ok)


def publish_events(gw: Gateway, api: Any, limit: int = EVENT_BATCH, log: Callable[..., None] = _no_log) -> Published:
    """The oldest `limit` order events not yet published, in one send. The journal is read with the gateway lock
    released, and only its lines written since the last read (`Gateway.new_order_events`): the read does not grow
    with the journal, and a publish with nothing new does not open the file. `more` says the caller should send
    again at once: the batch was full and taken, or it was refused and the next send is a smaller one. Never raises.

    Only a 200 takes events off the waiting ones. The api stores a batch whole or not at all, and says so:

      * 409, a conflict: an event it holds under the same key differs from the journal's. Paged
        (ORDER_EVENTS_CONFLICT) and logged; the events wait.
      * 422, a refusal. Paged (ORDER_EVENTS_REFUSED) and logged; the events wait.
      * 413, the batch is too large: not paged while the batch can still be made smaller.

    After any of the three the batch is halved at each refusal and doubled at each batch taken, so the events before
    the refused one are delivered and that one ends up sent alone (from a full batch: up to 27 sends, up to 18 of them
    refused). Alone:

      * refused as INVALID (the event itself does not meet the api's contract) `EVENT_SKIP_AFTER` times in a row:
        the event after it is then sent, alone. Only when the api takes that one is the refused event passed over,
        paged (ORDER_EVENT_SKIPPED) and logged with its seq, and the feed goes on. When there is no later event, or
        the api does not take it either, nothing is passed over: an api that refuses every event has a fault that
        is not in one event, and the feed is held and paged like the last case.
      * refused as AHEAD_OF_CLOCK (its time is ahead of the api's clock): set aside at once and paged
        (ORDER_EVENT_AHEAD_OF_CLOCK), so the events after it are not kept waiting; it is not lost: `publish` sends
        the oldest event set aside again, alone, each time, until the api takes it (`_send_aside`). With
        `EVENT_ASIDE_MAX` set aside already, it is held like the next case.
      * a conflict, or any other refusal (an account or engine the api does not know: not about this event): never
        passed over. It is sent again at each publish, the events after it wait, and the page is repeated each day
        while it lasts. The snapshot and the health document do not wait for it.

    Events that are not taken for any reason, no answer and a 503 included, for `EVENT_HOLD_PAGE_S`, and at once on
    a 401 or a 403 (`NO_ACCESS`): paged (ORDER_EVENTS_UNDELIVERED) and logged once per wait. A journal whose new
    part cannot be read is paged at once (ORDER_EVENTS_JOURNAL_UNREADABLE) and counts as the same wait."""
    feed = gw.feed
    size = max(1, min(limit, feed.limit or limit))
    try:
        events = gw.new_order_events(size)
    except Exception:  # noqa: BLE001 — an unreadable journal: nothing to send now, and the publish is not ok
        with contextlib.suppress(Exception):
            _unreadable(gw, log)
        return Published(0, False, False)
    feed.unreadable = False
    if not events:
        feed.limit, feed.since, feed.told = None, None, False
        return Published(0)
    out, status = Published(1, False, False), None
    try:
        ans = api.ingest_events(events)
        status = ans.status
        if ans.taken:
            gw.mark_published(events)  # under its own lock, never the gateway's: an order path does not wait for it
            feed.limit = None if feed.limit is None or size * 2 >= limit else size * 2
            feed.held, feed.tries, feed.since, feed.told = None, 0, None, False
            return Published(1, len(events) >= size, True)
        if status in (409, 413, 422):
            out = _events_refused(gw, api, events, status, ans.code, log)
        _not_taken(gw, status, log)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            _not_taken(gw, status, log)
    return out


def _unreadable(gw: Gateway, log: Callable[..., None]) -> None:
    """The journal's new part cannot be read for the feed (a chain that breaks, a file that shrank or was replaced,
    a line too long): no order event reaches the api while it lasts, and the snapshot and the health document still
    do, so nothing else shows it. Paged at once (ORDER_EVENTS_JOURNAL_UNREADABLE), logged once each time it turns
    unreadable, and the
    wait is counted as for events that are sent and not taken (ORDER_EVENTS_UNDELIVERED after `EVENT_HOLD_PAGE_S`)."""
    feed = gw.feed
    if feed.since is None:
        feed.since = gw.now()  # before the page: the wait is counted even when the page cannot be sent
    first, feed.unreadable = not feed.unreadable, True
    gw.feed_page("ORDER_EVENTS_JOURNAL_UNREADABLE")
    if first:
        log("order_events_journal_unreadable")
    _not_taken(gw, None, log)


def _not_taken(gw: Gateway, status: int | None, log: Callable[..., None]) -> None:
    """Order events were sent and not taken. The wait is counted from the first such send; it ends when a batch is
    taken, an event is set aside or passed over, or nothing waits."""
    feed, now = gw.feed, gw.now()
    if feed.since is None:
        feed.since = now
    waited = (now - feed.since).total_seconds()
    if status in NO_ACCESS or waited >= EVENT_HOLD_PAGE_S:
        gw.feed_page("ORDER_EVENTS_UNDELIVERED")
        if not feed.told:
            feed.told = True
            log("order_events_undelivered", status=status, waited_s=int(waited))


def _send_aside(gw: Gateway, api: Any, log: Callable[..., None]) -> int:
    """The oldest order event set aside as ahead of the api's clock, sent again alone. Taken: done. Still ahead, or
    no answer: kept for the next publish. Refused for another reason (a conflict, or a 422 that is not about the
    clock): never dropped. It is paged like an event of the feed (ORDER_EVENTS_CONFLICT, ORDER_EVENTS_REFUSED),
    logged once with its seq, and goes behind the other events set aside so they are not kept waiting by it; it is
    sent again when its turn comes. Returns the sends made (0 or 1). Never raises."""
    feed = gw.feed
    if not feed.aside:
        return 0
    ev = feed.aside[0]
    try:
        ans = api.ingest_events([ev])
        if ans.taken:
            feed.aside.pop(0)
            feed.aside_told = [x for x in feed.aside_told if x is not ev]
            log("order_event_delivered_late", seq=int(ev["seq"]), aside=len(feed.aside))
        elif ans.status == 409 or (ans.status == 422 and ans.code != "AHEAD_OF_CLOCK"):
            feed.aside.append(feed.aside.pop(0))
            gw.feed_page("ORDER_EVENTS_CONFLICT" if ans.status == 409 else "ORDER_EVENTS_REFUSED")
            if not any(x is ev for x in feed.aside_told):
                feed.aside_told.append(ev)
                log("order_event_set_aside_refused", seq=int(ev["seq"]), status=ans.status, code=ans.code)
    except Exception:  # noqa: BLE001
        return 1
    return 1


def _events_refused(
    gw: Gateway, api: Any, events: list[dict[str, Any]], status: int, code: str, log: Callable[..., None]
) -> Published:
    """A batch the api refused whole (see `publish_events`). Logs carry counts and journal seqs only."""
    feed, first = gw.feed, int(events[0]["seq"])
    ahead = status == 422 and code == "AHEAD_OF_CLOCK"
    if len(events) == 1 and ahead and len(feed.aside) < EVENT_ASIDE_MAX:
        gw.mark_published(events)
        feed.aside.append(events[0])
        feed.limit, feed.held, feed.tries, feed.since, feed.told = None, None, 0, None, False
        gw.feed_page("ORDER_EVENT_AHEAD_OF_CLOCK")
        log("order_event_set_aside", seq=first, aside=len(feed.aside))
        return Published(1, True, False)  # the events after it go at once
    if len(events) > 1:
        if not ahead and status != 413:
            gw.feed_page("ORDER_EVENTS_CONFLICT" if status == 409 else "ORDER_EVENTS_REFUSED")
        feed.limit = len(events) // 2
        log("order_events_refused", status=status, code=code, first_seq=first, events=len(events))
        return Published(1, True, False)  # the next send, at once, is half of this one
    gw.feed_page("ORDER_EVENTS_CONFLICT" if status == 409 else "ORDER_EVENTS_REFUSED")
    feed.limit = 1
    feed.tries = feed.tries + 1 if feed.held is events[0] else 1
    feed.held = events[0]
    if feed.tries == 1:
        log("order_event_refused", status=status, code=code, seq=first)
    if status == 422 and code == "INVALID" and feed.tries >= EVENT_SKIP_AFTER:
        return _pass_over(gw, api, events[0], log)
    return Published(1, False, False)  # held: sent again at the next publish


def _pass_over(gw: Gateway, api: Any, ev: dict[str, Any], log: Callable[..., None]) -> Published:
    """`ev`, sent alone, was refused as INVALID `EVENT_SKIP_AFTER` times in a row. That makes it the event at fault
    only if the api takes another: the event after it is sent, alone. Taken: `ev` is passed over, paged and logged,
    and both leave the waiting ones. No later event, no answer or a refusal: nothing is passed over, and `ev` is
    sent again at the next publish (held)."""
    feed = gw.feed
    two = gw.new_order_events(2)
    if len(two) < 2 or two[0] is not ev:
        return Published(1, False, False)
    try:
        taken = api.ingest_events([two[1]]).taken
    except Exception:  # noqa: BLE001
        taken = False
    if not taken:
        return Published(2, False, False)
    gw.mark_published(two)
    tries = feed.tries
    feed.limit, feed.held, feed.tries, feed.since, feed.told = None, None, 0, None, False
    gw.feed_page("ORDER_EVENT_SKIPPED")
    log("order_event_skipped", seq=int(ev["seq"]), tries=tries)
    return Published(2, True, False)  # the events after the two go at once


EVENT_HOLD_PAGE_S: Final = 600.0  # order events not taken by the api for this long are paged
# Answers that are paged at once: the key is refused, and no wait will change that. A 503 is not among them: an api
# that is restarting answers it for a moment, and is paged like any other api that does not take the events, after
# EVENT_HOLD_PAGE_S.
NO_ACCESS: Final = frozenset({401, 403})
EVENT_PUBLISH_MIN_S: Final = 1.0  # O2: at most one event-triggered publish in this long
EVENT_SEND_SPACING_S: Final = 1.0  # the api client gives every signed send a second of its own
EVENT_CHECK_S: Final = 0.25  # how often the journal's length is looked at


class EventPublisher:
    """O2: a publish soon after an order or fill event, beside the one every 60 s.

    Every order step (sent, the broker's answer, a partial, a fill, a cancel, a refusal, a stop resting) is a
    journal record, so the journal's length growing is the event; while the journal is down the records wait in its
    backlog, so that length counts too. One thread (`run`) looks at the two numbers (read without a lock) every
    `check_s` and, when they changed, runs the same `publish` the 60 s tick runs. Nothing is called from the order
    path and nothing is queued: what is pending is that pair of numbers.

      * Debounce: after a publish the thread waits `min_interval_s`, and at least `send_spacing_s` per signed send
        the publish made (the api client stamps every send with its own second, so publishing faster than that
        would date requests ahead of the clock). Every event in that wait is covered by the one publish after it.
        So two event publishes start at least that far apart; the first after a quiet spell starts within
        `check_s` of its event.
      * Drain: a publish whose order events were a full batch the api took is followed at once by `drain` (the
        next batch of events only) after `send_spacing_s` per send just made (three seconds after the publish,
        then one a second), until a batch is short, a send fails, or the stop is set. A 60 s tick that falls in a
        drain is not lost: the drain's next step is a whole publish (snapshot, health, next batch), so the api
        never goes more than a tick and a few seconds without those two. After a restart every order event of
        the journal is sent again (the api answers a repeat as a duplicate), oldest first, 500 a second.
      * Single flight: `publish_now` (the 60 s tick calls it too) never runs twice at once; a second caller
        returns at once. So a slow or hung api holds at most one thread, and nothing piles up behind it. An event
        seen while a publish is in flight is not marked seen: it is published when that one ends.
      * A failed publish is not retried in a loop: the next event or the next 60 s tick sends again.
      * What went wrong leaves a trace: one `publish_failed` log line when publishes start failing and one
        `publish_recovered` when they stop, a `publish_skipped` line when the tick found a publish in flight, and
        the counters `published`, `failed`, `skipped`, `drained`, `errors`, `restarts`. The tick starts the
        watching thread again when it has ended (`publish_watcher_restarted`).
    """

    def __init__(
        self,
        publish: Callable[[], Published],
        seq: Callable[[], object],
        *,
        drain: Callable[[], Published] | None = None,
        log: Callable[..., None] = _no_log,
        min_interval_s: float = EVENT_PUBLISH_MIN_S,
        send_spacing_s: float = EVENT_SEND_SPACING_S,
        check_s: float = EVENT_CHECK_S,
    ) -> None:
        self._publish, self._drain, self._seq, self._log = publish, drain, seq, log
        self.min_interval_s, self.send_spacing_s, self.check_s = min_interval_s, send_spacing_s, check_s
        self._busy = threading.Lock()
        self._flag = threading.Lock()  # guards `_tick_missed` and the release of `_busy`
        self._stop = threading.Event()
        self._last_sends = 0
        self._failing = False
        self._tick_missed = False
        self._owed = False
        self.thread: threading.Thread | None = None
        self.published = 0  # publishes run, by the tick or by an event
        self.failed = 0  # publishes, or batches of a drain, the api did not take whole
        self.skipped = 0  # ticks that found a publish in flight
        self.drained = 0  # further batches sent after a full one
        self.caught_up = 0  # whole publishes run at the end of a flight for a tick that fell in its last step
        self.errors = 0  # errors in the watching thread's own loop
        self.restarts = 0  # times the tick found the watching thread ended and started it again

    def _once(self, send: Callable[[], Published]) -> Published:
        try:
            res = send()
        except Exception:  # noqa: BLE001 — publishing never takes anything else down
            res = Published(0, False, False)
        self._last_sends = res.sends
        if send is self._publish:
            # a beat skipped because the gateway lock was busy is owed: the watching thread runs it again at its
            # next look (every `check_s`), whether an event or the 60 s tick asked for it
            self._owed = res.again
        if not res.ok:
            self.failed += 1
            if not self._failing:
                self._log("publish_failed")
        elif self._failing:
            self._log("publish_recovered", failed=self.failed)
        self._failing = not res.ok
        return res

    def publish_now(self, source: str = "event") -> bool:
        """Run one publish, and the drain of a full batch after it, unless one is running. Never raises."""
        with self._flag:  # the flight is taken, or the tick is noted, in one step (see `_finish`)
            got = self._busy.acquire(blocking=False)
            self._tick_missed = not got and (source == "tick" or self._tick_missed)
        if not got:
            if source == "tick":
                self.skipped += 1
                self._log("publish_skipped", source=source)
            return False
        done = False
        try:
            res = self._once(self._publish)
            while True:
                stopped = False
                while res.more and self._drain is not None:
                    if self._stop.wait(res.sends * self.send_spacing_s):
                        stopped = True
                        break
                    res = self._once(self._publish if self._take_missed() else self._drain)
                    self.drained += 1
                if stopped:
                    break
                done = self._finish()
                if done or self._stop.wait(res.sends * self.send_spacing_s):
                    break
                res = self._once(self._publish)  # the tick that fell in the last step: one whole publish for it
                self.caught_up += 1
        finally:
            if not done:
                self.published += 1
                self._busy.release()
        return True

    def _take_missed(self) -> bool:
        with self._flag:
            missed, self._tick_missed = self._tick_missed, False
        return missed

    def _finish(self) -> bool:
        """End the flight unless a tick fell in it. The look and the release are one step under the lock a tick
        takes to note itself, so a tick lands either before (and is caught here) or after (and runs itself):
        never in between. False: a tick was noted, and the flight goes on with one whole publish for it."""
        with self._flag:
            if self._tick_missed and not self._stop.is_set():
                self._tick_missed = False
                return False
            self.published += 1
            self._busy.release()
            return True

    def run(self, stop: threading.Event) -> None:
        """Until `stop` is set: publish when the journal has grown, then wait out the debounce."""
        seen: object = None  # None: not read yet
        try:
            seen = self._seq()  # where the watching starts from: an event that lands before the first wait counts
        except Exception as e:  # noqa: BLE001 — a first read that raises never ends the watcher
            self.errors += 1
            self._log("publish_watcher_error", error=e.__class__.__name__)
        while not stop.wait(self.check_s):
            try:
                now = self._seq()
                # `seen` None (the first read failed): the first good read counts as a change, one publish, so an
                # event appended meanwhile does not wait for the next event or tick
                if now == seen and not self._owed:
                    continue
                if self.publish_now() and not self._owed:  # an owed beat is not debounced
                    seen = now  # read before the publish: an event that lands during it is published next time
                    stop.wait(max(self.min_interval_s, self._last_sends * self.send_spacing_s))
            except Exception as e:  # noqa: BLE001 — the watching thread goes on
                self.errors += 1
                self._log("publish_watcher_error", error=e.__class__.__name__)

    def start(self, stop: threading.Event) -> None:
        self._stop = stop  # before any thread runs: a drain started by the tick's publish ends at this stop too
        self.thread = threading.Thread(target=self.run, args=(stop,), name="event-publish", daemon=True)
        self.thread.start()

    def tick(self, stop: threading.Event) -> None:
        """The 60 s publish, on a thread of its own (it never holds the serve loop), through the same single
        flight. First the watching thread is started when it is not running: at the first tick, and again
        whenever it has ended."""
        if stop.is_set():
            return
        if self.thread is None or not self.thread.is_alive():
            if self.thread is not None:
                self.restarts += 1
                self._log("publish_watcher_restarted", restarts=self.restarts)
            self.start(stop)
        threading.Thread(target=self.publish_now, args=("tick",), name="tick-publish", daemon=True).start()

    def join(self, timeout_s: float) -> None:
        if self.thread is not None:
            self.thread.join(timeout_s)


def event_publisher(gw: Gateway, api: Any, version: str, log: Callable[..., None] = _no_log) -> EventPublisher:
    """The serve loop's publisher: `publish` and its drain on this gateway and api, watching the journal's length
    and its backlog."""
    return EventPublisher(
        lambda: publish(gw, api, version, log),
        lambda: (gw.j.seq, len(gw.j.backlog)),
        drain=lambda: publish_events(gw, api, log=log),
        log=log,
    )


FIT_FAIL_TICKS: Final = 2  # B1: /fail once this many of the last FIT_WINDOW ticks were unfit; one alone sends nothing
FIT_WINDOW: Final = 3
FIT_CLEAR_TICKS: Final = 2  # failing ends only after this many fit ticks in a row
FIT_LOCK_S: Final = 5.0  # the gateway lock busy longer than this: no ping this tick, either way
OVERNIGHT_HOLD: Final = "OVERNIGHT_HOLD"  # priority 4 (runtime.NOTICE_PAGES), once per New York day


class _Fit:
    """What the ping keeps between ticks, per gateway (memory only: a restart starts again at zero)."""

    __slots__ = ("clear", "failing", "held_paged", "last", "recent", "told")

    def __init__(self) -> None:
        self.recent: list[bool] = []  # the last FIT_WINDOW watching ticks: True where unfit
        self.failing = False
        self.last = ""  # the word of the last unfit tick while failing
        self.clear = 0  # fit ticks in a row while failing
        self.held_paged: object = None  # the New York day OVERNIGHT_HOLD was paged on
        self.told: set[str] = set()  # the exception classes already logged

    def reset(self) -> None:
        self.recent, self.failing, self.last, self.clear = [], False, "", 0


_FIT: weakref.WeakKeyDictionary[Gateway, _Fit] = weakref.WeakKeyDictionary()


def minute_tick(
    gw: Gateway, hc: Any, pub: EventPublisher, stop: threading.Event, log: Callable[..., None] = _no_log
) -> None:
    """The serve loop's once-a-minute work: the off-host ping (`fit_ping`, which never raises), then the publish."""
    fit_ping(gw, hc, log)
    pub.tick(stop)


def fit_ping(gw: Gateway, hc: Any, log: Callable[..., None] = _no_log) -> None:
    """B1: the off-host check `qd-execution` (#636) says whether the gateway is fit to manage positions.

    Not watching (disarmed and flat, `Gateway.watching`): a success ping while the journal is healthy, else nothing,
    as before, so a quiet weekend never pages. Watching (armed, or holding): `Gateway.fitness` gives the first failing
    reason word, or none. Failing starts once FIT_FAIL_TICKS of the last FIT_WINDOW ticks were unfit (so a gateway
    that flaps fails too; one unfit tick alone sends nothing) and sends `/fail` with the word every tick, the last
    word on a fit tick, until FIT_CLEAR_TICKS fit ticks in a row: then a success ping resolves the check. A position
    held after today's close is paged once a New York day at priority 4 (OVERNIGHT_HOLD), never failed. Reports only:
    it never disarms, flattens, or changes a latch or `entries_off`. Never raises: a fault is logged once per class
    (`fit_ping_failed`); a fit that cannot be read is FIT_UNREADABLE when armed or holding."""
    st = _Fit()  # until the gateway's own is found: a fault there is logged and the publish still runs
    try:
        st = _FIT.setdefault(gw, st)
        if not gw.lock.acquire(timeout=FIT_LOCK_S):
            return  # no word either way: silence pages off-host after its grace
        try:
            watching, word, after_close = _read_fit(gw, st, log)
        finally:
            gw.lock.release()
        _send(st, hc, healthy=gw.j.healthy, watching=watching, word=word)
        if after_close and st.held_paged != gw.ny_date():
            st.held_paged = gw.ny_date()
            gw.page(OVERNIGHT_HOLD)
    except Exception as e:  # noqa: BLE001 — the ping must never be what stops the publish or the loop
        _told(st, log, e)


def _told(st: _Fit, log: Callable[..., None], e: Exception) -> None:
    name = type(e).__name__
    if name not in st.told:
        st.told.add(name)
        with contextlib.suppress(Exception):
            log("fit_ping_failed", error=name)


def _read_fit(gw: Gateway, st: _Fit, log: Callable[..., None]) -> tuple[bool, str | None, bool]:
    try:
        return gw.fitness()
    except Exception as e:  # noqa: BLE001 — a fit that cannot be read is not a fit one
        _told(st, log, e)
    try:
        watching = gw.watching()
    except Exception:  # noqa: BLE001 — not even that: armed or holding cannot be ruled out
        watching = True
    return watching, "FIT_UNREADABLE" if watching else None, False


def _send(st: _Fit, hc: Any, *, healthy: bool, watching: bool, word: str | None) -> None:
    if not watching:
        st.reset()
        if hc is not None and healthy:
            hc.ping_async(HC_SLUG)  # off-host: silence pages within 2 minutes (#636)
        return
    st.recent = [*st.recent, word is not None][-FIT_WINDOW:]
    if not st.failing and sum(st.recent) >= FIT_FAIL_TICKS:
        st.failing, st.clear = True, 0
    if not st.failing:
        if word is None and hc is not None:
            hc.ping_async(HC_SLUG)
        return
    if word is not None:
        st.last, st.clear = word, 0
    else:
        st.clear += 1
        if st.clear >= FIT_CLEAR_TICKS:
            st.reset()
            if hc is not None:
                hc.ping_async(HC_SLUG)  # resolves the check
            return
    if hc is not None:
        hc.ping_async(HC_SLUG, "fail", st.last)
