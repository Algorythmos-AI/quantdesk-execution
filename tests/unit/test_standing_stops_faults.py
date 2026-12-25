"""S-1: a fault inside the standing stops (risk/standing.py) never stands in front of the poll's own work.

The standing stops are checked once a poll. A check that raises is a fault of that check alone:

* the poll goes on, and what it does by itself to close a position (the session-end flatten, the expiry-day flatten,
  the do-not-exercise sweep) goes out as it does with no fault. The standing stops are checked after those rules.
* the other checks, and the closer of the first-fill rule for the other trades, still run at that poll.
* it is logged and paged (STANDING_CHECK_FAILED) once while it lasts, at the priority that wakes the owner, and the
  page is resolved when it has ended.
* a check the broker's own refusal of a read kept from judging is asked again at the next poll and disarms nothing;
  any other fault means a stop that is not being checked, and an armed gateway is disarmed for it (LATCH, marked a
  fault), as it is for a latch file that cannot be written.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.night import NightRig, disarm_codes, latched, option_trade, run, run_until, sells, wakes
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
OCC_2 = "ABC261204C00021000"
PAGE = "STANDING_CHECK_FAILED"
CHECKS = (
    "_first_stops",
    "_silent_engines",
    "_exits_not_flat",
    "_sells_refused",
    "_held_past_close",
    "_closed_unprotected",
)
FAULTS = (RuntimeError("a fault of the check's own"), KeyError("x"), BrokerRejected(403, "read refused"))


def _at(hour: int, minute: int, day: int = 1) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=ET)


def _break(r: NightRig, check: str, fault: Exception) -> None:
    def broken(*_: object, **__: object) -> None:
        raise fault

    setattr(r.gw.standing, check, broken)


def _told(where: Any, name: str, calls: list[str]) -> None:
    """Every call of the method `name` is added to `calls`, and made."""
    real = getattr(where, name)

    def call(*a: Any, **kw: Any) -> Any:
        calls.append(name)
        return real(*a, **kw)

    setattr(where, name, call)


def _refuse_the_read_of(r: NightRig, broker_id: str) -> list[bool]:
    """The broker refuses (403) every read of one order until the returned switch is cleared. Everything else, the
    account's own view too, is answered."""
    real, on = r.b.get, [True]

    def get(broker_order_id: str, **kw: Any) -> Any:
        if on[0] and broker_order_id == broker_id:
            raise BrokerRejected(403, "read refused")
        return real(broker_order_id, **kw)

    r.b.get = get  # type: ignore[method-assign]
    return on


def _held(tmp_path: Path, day: str) -> tuple[NightRig, Trade]:
    """Armed, one contract under its stop: this afternoon, or bought the day before its last trading day."""
    r = NightRig(tmp_path, now=_at(15, 30) if day == "session_end" else _at(15, 0, day=3))
    r.arm()
    return r, option_trade(r, engine=ENGINE)


def _to_the_flatten(r: NightRig, day: str) -> None:
    """The polls of the last half hour before, and a moment into, the flatten the day asks for."""
    if day == "expiry":
        r.clock.t = _at(14, 40, day=4)  # the flatten of an expiring contract is due at 14:45
    run_until(r, _at(15, 52) if day == "session_end" else _at(14, 47, day=4))


def _closed_as_with_no_fault(r: NightRig, t: Trade, day: str) -> None:
    (sold,) = sells(r, OCC)  # one collared sell, as when nothing is wrong
    assert sold.type == "limit" and r.outbox.legs[sold.cid].kind == "flatten"
    assert t.state == "closed" and t.held == 0 and r.b.held_qty(OCC) == 0
    assert t.exit_reason == ("SESSION_END" if day == "session_end" else "EXPIRY_FLAT")


# ---- the poll's own rules go out -------------------------------------------------------------------------------
@pytest.mark.parametrize("day", ["session_end", "expiry"])
@pytest.mark.parametrize("check", CHECKS)
def test_s1_a_fault_in_one_check_never_keeps_the_days_flatten_from_going_out(
    tmp_path: Path, check: str, day: str
) -> None:
    r, t = _held(tmp_path, day)
    _break(r, check, FAULTS[0])
    r.fill_sells_when_sleeping(OCC)
    _to_the_flatten(r, day)  # no poll raises
    _closed_as_with_no_fault(r, t, day)


@pytest.mark.parametrize("day", ["session_end", "expiry"])
def test_guard_s1_a_fault_in_the_closer_never_keeps_the_days_flatten_from_going_out(tmp_path: Path, day: str) -> None:
    r, t = _held(tmp_path, day)
    r.gw.oms.note(t, "STOP_NOT_CONFIRMED_IN_TIME")  # the closer has this trade to close

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("a fault of the closer's own")

    r.gw.oms._give_up = broken  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(OCC)
    _to_the_flatten(r, day)
    _closed_as_with_no_fault(r, t, day)
    assert latched(r, "unprotected")  # and what the closer's failure does not touch still trips


@pytest.mark.parametrize("day", ["session_end", "expiry"])
def test_s1_after_a_restart_a_refused_read_of_the_entry_order_never_keeps_the_flatten_from_going_out(
    tmp_path: Path, day: str
) -> None:
    r, t = _held(tmp_path, day)
    entry = r.b.rec(t.entry_cid).id
    r.restart()  # what ended orders said is not on disk: the first-stop check reads the entry again
    t = r.oms.trades[t.trade_id]
    _refuse_the_read_of(r, entry)
    r.fill_sells_when_sleeping(OCC)
    _to_the_flatten(r, day)
    _closed_as_with_no_fault(r, t, day)


def test_s1_a_fault_in_a_check_never_keeps_the_do_not_exercise_sweep_from_going_out(tmp_path: Path) -> None:
    r, t = _held(tmp_path, "expiry")
    for check in CHECKS:
        _break(r, check, FAULTS[0])
    r.clock.t = _at(14, 40, day=4)
    run_until(r, _at(14, 57, day=4))  # nobody takes a sell: at 14:55 the contract is still held
    assert t.held == 1 and r.b.dne == [OCC]


def test_s1_the_standing_stops_are_checked_after_the_polls_own_rules_and_before_its_disarm(tmp_path: Path) -> None:
    r, _ = _held(tmp_path, "session_end")
    order: list[str] = []

    _told(r.gw.standing, "poll", order)
    for name in ("_execution_stops", "_session_rules", "_expiry_rules", "_dne_rules", "_latches"):
        _told(r.gw, name, order)
    run(r, 5)
    assert order == ["_execution_stops", "_session_rules", "_expiry_rules", "_dne_rules", "poll", "_latches"]


# ---- the other checks still run ----------------------------------------------------------------------------------
@pytest.mark.parametrize("fault", FAULTS, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("check", CHECKS)
def test_s1_the_other_checks_run_at_the_poll_one_of_them_fails_at(tmp_path: Path, check: str, fault: Exception) -> None:
    r, _ = _held(tmp_path, "session_end")
    ran: list[str] = []
    for other in CHECKS:
        _told(r.gw.standing, other, ran)
    _break(r, check, fault)
    run(r, 5)
    assert sorted(ran) == sorted(set(CHECKS) - {check})


def test_s1_one_trades_refused_read_never_keeps_another_late_trade_from_its_closer(tmp_path: Path) -> None:
    r, t = _held(tmp_path, "session_end")
    entry = r.b.rec(t.entry_cid).id
    r.restart()
    _refuse_the_read_of(r, entry)
    # a second contract, filled at the broker 65 s before the first poll that sees it: its first stop is late
    r.quotes.set(OCC_2, "1.95", "2.05")
    run(r, 10)  # the arming is restored at the second poll
    doc = r.intent(engine=ENGINE, option=True, occ=OCC_2, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    late = r.trade(doc)
    r.b.fill(late.entry_cid, "2.00")
    r.fill_sells_when_sleeping(OCC_2)
    r.clock.sleep(65)
    run(r, 15)
    assert late.state == "closed" and r.b.held_qty(OCC_2) == 0
    assert latched(r, "unprotected")
    first = r.oms.trades[t.trade_id]
    assert first.held == 1 and len(r.b.resting_stops(OCC)) == 1 and not sells(r, OCC)


# ---- told once, and what it does to the arming -------------------------------------------------------------------
def test_s1_a_check_that_keeps_failing_is_paged_and_logged_once_and_resolved_when_it_ends(tmp_path: Path) -> None:
    r, _ = _held(tmp_path, "session_end")
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    real = r.gw.standing._exits_not_flat
    _break(r, "_exits_not_flat", FAULTS[0])
    run(r, 30)
    r.b.fail_reads = 1  # one poll on the last view: this check is not asked at it, and that ends nothing
    run(r, 30)
    assert r.pages.count(PAGE) == 1 and wakes(PAGE) and PAGE not in resolved
    assert [f for e, f in r.logs if e == "standing_check_failed"] == [
        {"check": "exit_not_flat", "error": "RuntimeError"}
    ]
    r.gw.standing._exits_not_flat = real  # type: ignore[method-assign]
    run(r, 30)
    assert r.pages.count(PAGE) == 1 and resolved.count(PAGE) == 1


def test_s1_a_closer_that_keeps_failing_is_paged_and_logged_once_and_resolved_when_it_ends(tmp_path: Path) -> None:
    r, t = _held(tmp_path, "session_end")
    r.gw.oms.note(t, "STOP_NOT_CONFIRMED_IN_TIME")
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    real = r.gw.oms._give_up

    def broken(*_: object, **__: object) -> None:
        raise FAULTS[0]

    r.gw.oms._give_up = broken  # type: ignore[method-assign]
    run(r, 60)
    assert r.pages.count(PAGE) == 1 and PAGE not in resolved
    assert [f for e, f in r.logs if e == "standing_check_failed"] == [{"check": "closer", "error": "RuntimeError"}]
    r.gw.oms._give_up = real  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(OCC)
    run(r, 60)
    assert t.state == "closed" and r.pages.count(PAGE) == 1 and resolved.count(PAGE) == 1


def test_s1_a_refused_read_is_told_and_leaves_the_gateway_armed_and_a_fault_of_the_checks_own_disarms(
    tmp_path: Path,
) -> None:
    r, t = _held(tmp_path, "session_end")
    entry = r.b.rec(t.entry_cid).id
    r.restart()
    before = disarm_codes(r)
    _refuse_the_read_of(r, entry)
    run(r, 60)
    assert r.pages.count(PAGE) == 1 and r.gw.armed() and disarm_codes(r) == before
    assert not r.gw.latches.active(r.gw.ny_date())  # not judged is not tripped, and not judged in time either
    _break(r, "_sells_refused", FAULTS[1])
    run(r, 60)
    assert disarm_codes(r) == [*before, "LATCH"] and not r.gw.armed()
    refused = r.submit(r.intent(engine="gap_hunter", symbol="ABC"))
    assert refused.status == "refused"
    assert {"DISARMED_LATCH", "LATCH_UNREADABLE"} <= set(refused.codes)  # a fault, not a loss
