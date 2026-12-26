"""Joined: the owner's disarm at the console while the order service itself closes a trade, and a disarm of the order
service's own that is made outside a poll, in the parts that make one (the standing stops, the lost lease store, the end
of the day). The first ends no close and is no fault; no order waits for the api because of the second."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.safety import DisarmReason

from doubles.night import NightRig, PatientRig, option_trade, run, sells
from doubles.rig import OCC
from quantdesk_execution import disarm_report, jobs
from quantdesk_execution.auto_arm import marker, night
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.outbox.journal import Journal, JournalError
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _first_night, enter, taken_and_confirmed
from unit.test_auto_arm_owner_stop import _at, _close, _disarms, _held, _his, _job, _rows
from unit.test_database_lost import Store

# ---- (g) his own disarm while the gateway closes a trade by itself --------------------------------------------------------
# what closes it: for how long the test looks, and the latch that closer trips (none: nothing is wrong with the service)
CLOSERS: dict[str, tuple[int, str | None]] = {
    "session_end": (180, None),
    "database_lost": (180, "LATCH_DATABASE_LOST"),
    "engine_silent": (680, "LATCH_ENGINE_SILENT"),
}
# seconds after which he disarms: long before the close is due, in the last polls before it and, at the session's end, while
# it is tried. A closer with a latch disarms by itself in the poll that begins the close: from then on there is none of his
MOMENTS = {"session_end": (10, 115, 130), "database_lost": (10, 40), "engine_silent": (10, 590)}


def _night(tmp_path: Path, *, fills: bool) -> tuple[Any, Any, Store]:
    """The first automatic night, one trade held under its stop, a lease store that can be lost."""
    r = _first_night(tmp_path)
    store = Store(r.clock)
    store.rows = r.lease_store.rows
    r.gw.lease.store = store
    r.gw.hb.monotonic = lambda: r.clock().timestamp()
    taken_and_confirmed(r)
    doc, res = enter(r, "ABC")
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "20.00")
    _go(r, 15)
    if fills:
        r.fill_sells_when_sleeping("ABC", "limit", "19.95")
    return r, t, store


def _go(r: Any, seconds: float, *, silent: bool = False) -> None:
    end = r.clock() + dt.timedelta(seconds=seconds)
    while r.clock() < end:
        proto.later(r, 5)
        r.quotes.set("ABC", "19.99", "20.01")
        for e in ("options_clone",) if silent else ("gap_hunter", "options_clone"):
            r.gw.heartbeat(e)
        r.gw.poll()


def _through(r: Any, store: Store, closer: str, his: float | None) -> None:
    """The closer's whole scene, with his disarm `his` seconds after it began."""
    silent, seconds = closer == "engine_silent", CLOSERS[closer][0]
    _at(r, 15, 53) if closer == "session_end" else _at(r, 11, 0)
    _go(r, 5)
    store.down = closer == "database_lost"
    if his is not None:
        _go(r, his, silent=silent)
        assert r.gw.armed()
        _disarms(r)
    _go(r, seconds - (his or 0), silent=silent)
    store.down = False
    _go(r, 100)


@pytest.mark.parametrize("fills", [True, False])
@pytest.mark.parametrize(("closer", "his"), [(c, s) for c, moments in MOMENTS.items() for s in moments])
def test_joined_his_disarm_ends_no_close_of_the_gateway_s_own(
    tmp_path: Path, closer: str, his: float, fills: bool
) -> None:
    """The trade is closed for the same reason, or with a market that takes no sell stands under its stop again, as
    without his disarm. His act is in the night's record, and nowhere a row in his name."""
    _, latch = CLOSERS[closer]
    ends = []
    for name, moment in (("alone", None), ("his", his)):
        folder = tmp_path / name
        folder.mkdir()
        r, t, store = _night(folder, fills=fills)
        _through(r, store, closer, moment)
        sold = sum(x.filled for x in sells(r, "ABC"))
        ends.append((t.state, t.held, t.exit_reason, sold, len(r.b.resting_stops("ABC"))))
        assert _his(r) is (moment is not None)
    assert ends[0] == ends[1]
    assert ends[1][1:] == ((0, t.exit_reason, t.qty, 0) if fills else (t.qty, t.exit_reason, 0, 1))
    assert {x["reason_code"] for x in _rows(r)} <= ({"LATCH"} if latch else set())
    m = marker.read(r.data)
    # a latch is a fault of the service's own and leaves its marker, with nothing armed too (`test_joined_night.py`, (a))
    assert (m.code if m.present else None) == latch


@pytest.mark.parametrize("what", ["session_end", "short_outage"])
def test_joined_a_night_he_disarmed_while_the_gateway_worked_is_held_with_no_marker_and_no_row(
    tmp_path: Path, what: str
) -> None:
    """Nothing was wrong with the service: a close at the session's end, and a store lost for less than the 45 s. This holds
    for a close without a latch only: a latch is a fault of the service, also after his disarm, and leaves its
    marker (`test_joined_his_disarm_ends_no_close_of_the_gateway_s_own`)."""
    r, t, store = _night(tmp_path, fills=True)
    if what == "short_outage":
        store.down = True
        _go(r, 20)
        _disarms(r)
        _go(r, 10)
        store.down = False
        _go(r, 30)
        assert t.active and len(r.b.resting_stops("ABC")) == 1
        _at(r, 15, 53)
        _go(r, 180)
    else:
        _through(r, store, "session_end", 115)
    assert not t.active and t.exit_reason == "SESSION_END" and sum(x.filled for x in sells(r, "ABC")) == t.qty
    _close(r)
    assert _his(r) and night.read(r.data).status == night.ENDED and _rows(r) == [] and r.disarm_reports == []
    _held(r, _job(r))
    assert _rows(r) == []


# ---- (h) a disarm outside a poll ------------------------------------------------------------------------------------------
def _seen(r: Any) -> list[str]:
    """What left, in order: a report to the api, and every order the broker was sent."""
    seen: list[str] = []

    def report(_rec: Any) -> bool:
        seen.append("report")
        return True

    r.gw.report_disarm = report
    r.b.on_place.append(lambda q: seen.append(f"{q.side} {q.type}"))
    return seen


def _option(r: Any, kind: str) -> Any:
    limit, otype = (1.9, "limit") if kind == "exit" else (None, "market")
    r.beat()
    r.clock.sleep(0.01)
    return r.submit(
        r.intent(kind, engine="options_clone", option=True, occ=OCC, qty=1, limit=limit, stop=None, otype=otype)
    )


def _owed(r: Any) -> str:
    return str((r.data / disarm_report.FILE).read_text())


def test_joined_a_stop_given_up_in_an_engine_s_flatten_is_told_by_the_next_poll(tmp_path: Path) -> None:
    """The standing stops' own latch, found inside the engine's request and not taken by the disk, disarms there: nothing
    waits for the api."""
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    run(r, 10)
    for _ in range(3):
        r.b.cancel(t.stop_broker_id)
        run(r, 5)
    seen = _seen(r)

    def refuse(req: Any) -> None:
        if req.side == "sell":
            raise BrokerRejected(403, "refused")

    def full(*_: Any, **__: Any) -> None:
        raise OSError(28, "No space left on device")

    r.b.on_place.append(refuse)
    r.gw.latches.trip = full  # type: ignore[method-assign]
    _option(r, "flatten")
    assert t.protect_given_up and not r.gw.armed() and "LATCH" in _owed(r)
    assert "sell limit" in seen and "report" not in seen
    r.b.on_place.remove(refuse)
    run(r, 5)
    assert seen.count("report") == 1 and seen.index("sell limit") < seen.index("report")


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("outage", [0, 60])
def test_joined_an_exit_whose_row_cannot_be_written_is_sold_before_the_api_hears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, outage: int
) -> None:
    """The journal fails at the engine's exit, with the lease store there and with it lost past the 45 s: the disarm waits
    on the disk for the next poll, the sell does not."""
    r = NightRig(tmp_path)
    store = Store(r.clock)
    store.rows = r.lease_store.rows
    r.gw.lease.store = store
    r.arm()
    option_trade(r)
    run(r, 10)
    seen = _seen(r)
    store.down = outage > 0
    run(r, outage)
    told = seen.count("report")
    assert told == (outage > 0)  # the outage's own latch, in its poll
    seen.clear()

    def full(self: Journal, _doc: Any) -> int:
        self._fail("full")
        raise JournalError("full")

    monkeypatch.setattr(Journal, "append", full)
    _option(r, kind)
    assert "report" not in seen and "JOURNAL_FAILURE" in _owed(r)
    r.quotes.set(OCC, "1.95", "2.05")
    run(r, 5)
    assert "sell limit" in seen and seen.count("report") == 1 and seen.index("sell limit") < seen.index("report")


@pytest.mark.parametrize("reason", list(DisarmReason))
def test_joined_only_a_job_tells_the_api_at_once(tmp_path: Path, reason: DisarmReason) -> None:
    r = NightRig(tmp_path)
    r.arm()
    r.gw.disarm(reason)
    assert r.disarm_reports == [] and reason.value in _owed(r)
    r.gw.poll()
    assert len(r.disarm_reports) == 1
    was = _owed(r)
    r.build(job=True)
    r.gw.disarm(reason)
    assert len(r.disarm_reports) == 2 and _owed(r) == was


def test_joined_the_end_of_day_job_leaves_the_gateway_s_reports_alone(tmp_path: Path) -> None:
    """What the serving process still owes is its own: the job beside it neither sends nor loses it, and what the job tells
    itself never stands in that file."""
    r = NightRig(tmp_path)
    r.arm()
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    owed = _owed(r)
    r.clock.t = r.clock.t.astimezone(ET).replace(hour=16, minute=45)
    r.build(job=True)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert r.disarm_reports == [] and _owed(r) == owed
    at_the_send: list[str] = []

    def report(_rec: Any) -> bool:
        at_the_send.append(_owed(r))
        return True

    r.gw.report_disarm = report
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)
    assert at_the_send == [owed] and _owed(r) == owed


# ---- a loss after he ended an automatic arming, with its trade still open -------------------------------------------------
CENT = Decimal("0.01")


def _ended(tmp_path: Path, by: str, *, then_restart: bool) -> tuple[Any, Any, dict[str, Decimal]]:
    """One trade of the automatic night, held under its stop, and the arming ended by the owner. The limits returned are
    the journal's: the night's own `arm` row."""
    r, t, _ = _night(tmp_path, fills=False)
    assert r.gw.arming.actor == "auto.standing"
    rows = [x for x in r.journal.records() if x.get("type") == "arm" and x["issued_at"] >= "2026-12-01"]
    limits = {k: Decimal(str(rows[-1][f"per_{k}_max_loss_usd"])) for k in ("day", "week")}
    assert len(rows) == 1 and 0 < limits["day"] < limits["week"]
    if by == "kill_1":
        r.kill(1)
    elif by == "disarm":
        _disarms(r)
    _go(r, 10)
    if then_restart:
        r.restart()
        _go(r, 15)
    assert not r.gw.armed() or (by == "nobody" and not then_restart)
    assert t.held == t.qty > 0 and len(r.b.resting_stops("ABC")) == 1 and not r.gw.latches.active(r.gw.ny_date())
    return r, t, limits


def _loses(r: Any, kind: str, limits: dict[str, Decimal], short_of: Decimal) -> list[str]:
    """The account's loss reaches the day's limit, or the week's by the days before it, less `short_of`."""
    today = limits["day"] if kind == "day" else limits["day"] / 2
    if kind == "week":  # Monday's books: the rest of the week's limit. The day's own is not reached
        r.gw.latches.record_day(r.gw.ny_date() - dt.timedelta(days=1), today - limits["week"])
    r.b.equity = r.b.last_equity - (today - short_of)
    _go(r, 15)
    return list(r.gw.latches.active(r.gw.ny_date()))


@pytest.mark.parametrize("then_restart", [False, True])
@pytest.mark.parametrize("kind", ["day", "week"])
@pytest.mark.parametrize("by", ["nobody", "kill_1", "disarm"])
def test_joined_a_loss_after_he_ended_the_automatic_arming_latches_at_its_journalled_limit(
    tmp_path: Path, by: str, kind: str, then_restart: bool
) -> None:
    for name, short_of, latches in (("inside", CENT, []), ("at", Decimal(0), [kind])):
        folder = tmp_path / name
        folder.mkdir()
        r, _, limits = _ended(folder, by, then_restart=then_restart)
        assert _loses(r, kind, limits, short_of) == latches, (name, r.pages)
        assert not latches or not r.gw.armed()
