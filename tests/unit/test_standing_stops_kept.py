"""What the standing stops (risk/standing.py) promise beside the rule of each, which the tests of each stop do not pin.

* What a stop keeps is on disk: the first ask of an exit is on the trade's file, so the five minutes of
  `exit_not_flat` run on across a restart.
* An exit meant to leave lots starts no five minutes; the first exit of the whole trade does.
* A latch file that cannot be written when a stop trips is a fault told as one: LATCH_UNREADABLE is paged and an
  armed gateway is disarmed, as for a latch that cannot be read. The poll goes on.
* Nothing in a stop's own hook keeps an engine's exit from running.
* A trade the gateway gave up trips `unprotected` once: after the owner has removed the file, the same trade does not
  trip it again, in the same process or after a restart.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from doubles.night import NightRig, disarm_codes, latched, option_trade, run, run_until, sells
from doubles.rig import OCC

ENGINE = "options_clone"
FIVE_MIN = dt.timedelta(minutes=5)
JUST_UNDER = dt.timedelta(minutes=4, seconds=59)
A_FEW_POLLS = dt.timedelta(seconds=15)


def _exit(r: NightRig, qty: int, limit: float, reason: str = "TARGET") -> Any:
    return r.submit(r.intent("exit", engine=ENGINE, option=True, qty=qty, limit=limit, stop=None, reason=reason))


def _asked(tmp_path: Path) -> tuple[NightRig, Any, dt.datetime]:
    """Armed in session, one contract under its stop, and the engine's exit asked now: nobody takes the sell."""
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    asked = r.clock()
    res = _exit(r, 1, 1.9)
    assert res.status == "accepted" and res.detail["flat"] is False and t.held == 1
    return r, t, asked


def test_the_five_minutes_of_an_exit_not_flat_run_on_across_a_restart(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    run_until(r, asked + dt.timedelta(minutes=3))
    r.restart()  # a new process: the first ask is what the trade's file says
    t = r.oms.trades[t.trade_id]
    run_until(r, asked + JUST_UNDER)
    assert t.held == 1 and not latched(r, "exit_not_flat")
    run_until(r, asked + FIVE_MIN + A_FEW_POLLS)  # five minutes from the ask, two from the restart
    assert t.held == 1 and latched(r, "exit_not_flat")
    assert r.pages.count("LATCH_EXIT_NOT_FLAT") == 1


def test_an_exit_meant_to_leave_lots_starts_no_five_minutes_and_the_first_exit_of_the_whole_trade_does(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    _, t = r.entered()  # ten shares under the entry's own stop leg

    def sell(qty: int, reason: str) -> Any:
        doc = r.intent("exit", engine=t.engine, symbol="ABC", qty=qty, limit=19.9, stop=None, reason=reason)
        return r.submit(doc)

    assert t.state == "open" and t.held == 10 and len(r.b.resting_stops("ABC")) == 1
    part = r.clock()
    assert sell(5, "TRIM").status == "accepted"  # five of the ten: nobody takes it
    run_until(r, part + FIVE_MIN + dt.timedelta(minutes=5))
    assert t.held == 10 and not t.exit_asked_at and not latched(r, "exit_not_flat")
    whole = r.clock()
    assert sell(10, "TARGET").status == "accepted"  # all ten: the whole trade
    run_until(r, whole + JUST_UNDER)
    assert not latched(r, "exit_not_flat")
    run_until(r, whole + FIVE_MIN + A_FEW_POLLS)
    assert t.held == 10 and latched(r, "exit_not_flat")


def test_a_standing_stop_whose_latch_file_cannot_be_written_pages_and_disarms_as_an_unreadable_latch(
    tmp_path: Path,
) -> None:
    r, t, asked = _asked(tmp_path)
    before = disarm_codes(r)

    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    r.gw.latches.trip = full  # type: ignore[method-assign,assignment]
    run_until(r, asked + JUST_UNDER)
    assert r.gw.armed() and "LATCH_UNREADABLE" not in r.pages
    run_until(r, asked + FIVE_MIN + dt.timedelta(minutes=2))  # the stop trips at every poll and cannot be written
    assert not latched(r, "exit_not_flat")  # no file
    assert r.pages.count("LATCH_UNREADABLE") == 1 and not r.gw.armed()  # told as a fault, and never armed on it
    assert disarm_codes(r) == [*before, "LATCH"]  # one disarm row: the polls went on and wrote no second
    assert t.state == "open" and t.held == 1 and len(r.b.resting_stops(OCC)) == 1  # the trade is managed as before


def test_a_fault_in_the_stops_own_hook_never_keeps_an_engines_exit_from_running(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)

    def broken(*_: object) -> None:
        raise KeyError("a fault of the hook's own")

    r.gw.standing._asked = broken  # type: ignore[method-assign,assignment]
    r.fill_sells_when_sleeping(OCC)
    res = _exit(r, 1, 1.9)
    assert res.status == "accepted" and res.detail["flat"] is True
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and len(sells(r, OCC)) == 1
    assert "LATCH_UNREADABLE" in r.pages  # and it is told


def _given_up_and_closed(tmp_path: Path) -> tuple[NightRig, Any]:
    """A trade whose stop the broker ended and would not take again: given up, closed by the gateway's own closer,
    and the `unprotected` latch in force for it."""
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    r.fill_sells_when_sleeping(OCC)
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    run(r, 10, every=2)
    assert t.protect_given_up and t.state == "closed" and latched(r, "unprotected")
    r.b.refuse_stop_types = set()
    return r, t


def test_a_trade_given_up_trips_the_unprotected_latch_once_not_again_after_the_owner_removed_it(
    tmp_path: Path,
) -> None:
    r, _ = _given_up_and_closed(tmp_path)
    (r.gw.latches.root / "unprotected").unlink()  # the owner, once the cause is understood
    run(r, 60)
    assert not latched(r, "unprotected") and r.pages.count("LATCH_UNPROTECTED") == 1


def test_a_trade_given_up_and_closed_before_a_restart_does_not_trip_the_unprotected_latch_again(
    tmp_path: Path,
) -> None:
    r, _ = _given_up_and_closed(tmp_path)
    (r.gw.latches.root / "unprotected").unlink()
    r.restart()
    run(r, 60)
    assert not latched(r, "unprotected") and r.pages.count("LATCH_UNPROTECTED") == 1
