"""S-2: the owner removes a standing latch's file while what tripped it still holds.

The latch is in force again at the next poll, and an arming that is already waiting for that poll is refused (LATCHED):
none is taken first and disarmed after. Nothing holds an arming back once the condition is over and the file is gone.

`unprotected` holds while a trade the gateway could not protect (given up, or closed for a first stop that came late)
is still open, and while a trade has had no stop working for the polls that trip it. `blind_exits` is an event, not a
condition: the old count alone does not trip it again, and the day's count is kept, so the next blind exit that engine
posts that New York day trips it at once, another trade's or a later attempt of a trade already counted.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.night import NightRig, latched, option_trade, run, run_until, sells
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
OCC_2 = "ABC261204C00021000"
OCC_3 = "ABC261204C00022000"
BOTH = ("gap_hunter", ENGINE)


def _at(hour: int, minute: int, day: int = 1) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=ET)


def _exit(r: NightRig, occ: str = OCC, limit: float = 2.5, reason: str = "TARGET") -> Any:
    r.clock.sleep(1)
    return r.submit(r.intent("exit", engine=ENGINE, option=True, occ=occ, qty=1, limit=limit, stop=None, reason=reason))


def _no_sell_or_stop(r: NightRig, types: tuple[str, ...], error: Exception) -> None:
    real = r.b.place

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in types:
            raise error
        return real(req)

    r.b.place = place  # type: ignore[method-assign]


# ---- each condition, holding ------------------------------------------------------------------------------------
def _engine_silent(tmp: Path) -> NightRig:
    r = NightRig(tmp)
    r.arm()
    option_trade(r, engine=ENGINE)
    run(r, 620, beat=("gap_hunter",))
    return r


def _exit_not_flat(tmp: Path) -> NightRig:
    r = NightRig(tmp)
    r.arm()
    option_trade(r, engine=ENGINE)
    _exit(r)
    run(r, 320)
    return r


def _sell_refused(tmp: Path) -> NightRig:
    r = NightRig(tmp)
    r.arm()
    option_trade(r, engine=ENGINE)
    _no_sell_or_stop(r, ("limit", "market"), BrokerRejected(403, "no"))
    for i in range(3):
        _exit(r, limit=1.9 - i / 100, reason=f"OUT{i}")
    run(r, 10)
    return r


def _held_past_close(tmp: Path) -> NightRig:
    r = NightRig(tmp, now=_at(15, 30))
    r.arm()
    option_trade(r, engine=ENGINE)
    run_until(r, _at(16, 1))
    r.clock.t = _at(10, 0, day=2)  # the next session, the contract still held
    r.verify_pager()
    run(r, 10)
    return r


def _late_and_open(tmp: Path) -> NightRig:
    """F7: every stop send is lost, the trade is noted late, and nobody takes the closer's sells."""
    r = NightRig(tmp)
    r.arm()
    _no_sell_or_stop(r, ("stop", "stop_limit"), TransportError("timeout"))
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    run(r, 100, every=2)
    assert r.trade(doc).held == 1
    return r


def _given_up_and_open(tmp: Path) -> NightRig:
    """The broker ends the stop and refuses every new one; nobody takes the closer's sells."""
    r = NightRig(tmp)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    run(r, 30)
    assert t.protect_given_up and t.held == 1
    return r


def _bare(tmp: Path) -> NightRig:
    """No stop working at the two polls that trip the latch; the manager has not given the trade up yet."""
    r = NightRig(tmp)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    run(r, 4, every=2)
    assert not t.protect_given_up and not r.b.resting_stops(OCC)
    return r


HOLDING: dict[str, tuple[str, Callable[[Path], NightRig], tuple[str, ...]]] = {
    "engine_silent": ("engine_silent", _engine_silent, ("gap_hunter",)),
    "exit_not_flat": ("exit_not_flat", _exit_not_flat, BOTH),
    "sell_refused": ("sell_refused", _sell_refused, BOTH),
    "held_past_close": ("held_past_close", _held_past_close, BOTH),
    "unprotected_late": ("unprotected", _late_and_open, BOTH),
    "unprotected_given_up": ("unprotected", _given_up_and_open, BOTH),
    "unprotected_bare": ("unprotected", _bare, BOTH),
}


def _remove(r: NightRig, kind: str) -> None:
    """The owner removes the file. It is the only latch in force."""
    assert r.gw.latches.active(r.gw.ny_date()) == [kind] and not r.gw.armed()
    (r.gw.latches.root / kind).unlink()


def _new_arming_waits(r: NightRig) -> None:
    """The owner's new arming is at its source; the next poll is the first to read it."""
    r.arm_record = json.loads(json.dumps(r.arm_doc(issued_at=r.clock().isoformat())))


def _arm_rows(r: NightRig) -> int:
    return sum(1 for x in r.journal.records() if x.get("schema") == "quantdesk/control@1" and x.get("type") == "arm")


# ---- required ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("case", HOLDING)
def test_s2_a_file_removed_while_its_condition_holds_is_back_at_the_next_poll_and_no_arming_is_taken_first(
    tmp_path: Path, case: str
) -> None:
    kind, scene, beat = HOLDING[case]
    r = scene(tmp_path)
    before = _arm_rows(r)
    _remove(r, kind)
    _new_arming_waits(r)
    run(r, 2, every=2, beat=beat)  # one poll
    assert latched(r, kind)
    assert r.gw.arm_refused == ["LATCHED"] and not r.gw.armed()
    assert _arm_rows(r) == before  # never accepted: not taken and then disarmed


def _two_blind(tmp: Path) -> NightRig:
    r = NightRig(tmp)
    r.arm()
    for occ in (OCC, OCC_2, OCC_3):
        option_trade(r, engine=ENGINE, occ=occ)
    for occ in (OCC, OCC_2):
        assert _exit(r, occ, 2.5, "EXIT_BLIND").status == "accepted"  # nobody takes them
    run(r, 5)
    return r


@pytest.mark.parametrize(("occ", "reason"), [(OCC, "EXIT_BLIND_R1"), (OCC_3, "EXIT_BLIND")])
def test_s2_after_a_removal_the_next_blind_exit_of_the_day_trips_the_latch_at_once(
    tmp_path: Path, occ: str, reason: str
) -> None:
    r = _two_blind(tmp_path)
    _remove(r, "blind_exits")
    r.restart()  # the day's count is on disk
    run(r, 10)
    assert not latched(r, "blind_exits")
    assert _exit(r, occ, 2.4, reason).status == "accepted"
    assert latched(r, "blind_exits")  # at once: no poll in between
    assert any(x.limit is not None and float(x.limit) == 2.4 for x in sells(r, occ))  # and the exit went out


def test_s2_a_check_that_could_not_judge_does_not_say_the_condition_is_over(tmp_path: Path) -> None:
    r = _exit_not_flat(tmp_path)

    def refused() -> None:
        raise BrokerRejected(403, "read refused")

    r.gw.standing._exits_not_flat = refused  # type: ignore[method-assign]
    run(r, 5)
    _remove(r, "exit_not_flat")
    before = _arm_rows(r)
    _new_arming_waits(r)
    run(r, 5)
    assert r.gw.arm_refused == ["LATCHED"] and not r.gw.armed() and _arm_rows(r) == before


# ---- guards: green today -----------------------------------------------------------------------------------------
def test_guard_s2_after_a_removal_the_old_blind_exits_alone_do_not_trip_the_latch_again(tmp_path: Path) -> None:
    r = _two_blind(tmp_path)
    _remove(r, "blind_exits")
    _new_arming_waits(r)
    doc = next(dict(d) for d in r.gw.intents.values() if d["reason_code"] == "EXIT_BLIND")
    for _ in range(12):
        run(r, 5)
        r.submit(doc)  # the same exit posted again is no new blind exit
    assert not latched(r, "blind_exits") and r.gw.armed()


def test_guard_s2_once_the_condition_is_over_and_the_file_removed_the_next_arming_is_taken(tmp_path: Path) -> None:
    r = _exit_not_flat(tmp_path)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")  # the trade ends at its stop
    run(r, 5)
    assert r.b.held_qty(OCC) == 0
    _remove(r, "exit_not_flat")
    _new_arming_waits(r)
    run(r, 5)
    assert r.gw.armed() and not latched(r, "exit_not_flat")


@pytest.mark.parametrize("case", ["exit_not_flat", "sell_refused", "held_past_close"])
def test_guard_s2_a_file_removed_while_the_service_is_down_is_back_at_the_first_poll_and_no_arming_is_taken_first(
    tmp_path: Path, case: str
) -> None:
    kind, scene, beat = HOLDING[case]
    r = scene(tmp_path)
    before = _arm_rows(r)
    _remove(r, kind)
    r.restart()
    _new_arming_waits(r)
    run(r, 2, every=2, beat=beat)
    assert latched(r, kind) and not r.gw.armed() and _arm_rows(r) == before


@pytest.mark.parametrize("case", HOLDING)
def test_gs6_a_file_removed_while_its_condition_holds_is_not_paged_as_over_at_polls_that_cannot_judge_it(
    tmp_path: Path, case: str
) -> None:
    kind, scene, beat = HOLDING[case]
    r = scene(tmp_path)
    page, resolved = f"LATCH_{kind.upper()}", list[str]()
    r.gw.resolve = resolved.append
    assert r.pages.count(page) == 1
    _remove(r, kind)
    for _ in range(4):  # the account is not read; the last view stands
        r.b.fail_reads = 1
        run(r, 2, every=2, beat=beat)
    run(r, 6, every=2, beat=beat)
    assert latched(r, kind) and page not in resolved
    # the past close scene is a day on, and a new day pages a lasting fault again (`Gateway._new_day`)
    assert r.pages.count(page) == (2 if kind == "held_past_close" else 1)


def test_gs6_a_bare_trade_is_not_taken_as_over_at_a_poll_that_was_not_read(tmp_path: Path) -> None:
    r = _bare(tmp_path)
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    _remove(r, "unprotected")
    r.gw.standing.poll(fresh=False)  # before the manager gives the trade up, which trips the latch by itself
    assert "LATCH_UNPROTECTED" not in resolved
