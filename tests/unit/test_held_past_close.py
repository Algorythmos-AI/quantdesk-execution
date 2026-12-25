"""A position held past the session close.

Today the gateway does nothing about it: its session-end flatten (ten minutes before the close) keeps trying, and a
trade nobody bought back is simply still open after the close, the gateway armed until its arming runs out. The only
notice is the fit ping's OVERNIGHT_HOLD page (jobs.py), which reports and changes nothing.

Required of the gateway: a position of a trade still held after the session close disarms, with a reason code that
names the cause, also when nothing was armed at that moment.

The reason code asserted here, HELD_PAST_CLOSE, is a proposal: it is in no contract yet.

What these tests cannot say: that the next night's arming is then refused. An arming ends on the day it was issued and
a new arming clears the disarms (gateway.py, `_read_arm`), and nothing at this commit arms by itself. The tests ask
for what such a check would read: the journal's disarm row and the report to the api.

The tests named `test_guard_...` pass today and must still pass with the rule in place.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from quantdesk_core.clock import ET

from doubles.night import NightRig, disarm_codes, option_trade, run_until, sells, wakes
from doubles.rig import OCC
from quantdesk_execution.oms.trades import Trade

REASON = "HELD_PAST_CLOSE"  # proposed
PAGE = f"DISARMED_{REASON}"


def _at(hour: int, minute: int, second: int = 0, day: int = 1) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, second, tzinfo=ET)


CLOSE = _at(16, 0)


def _late_trade(tmp_path: Path, **arm: str) -> tuple[NightRig, Trade]:
    """Half an hour before the close: armed, one option contract under its stop. Nobody takes a sell."""
    r = NightRig(tmp_path, now=_at(15, 30))
    r.arm(**arm)
    t = option_trade(r)
    assert r.gw._close_at() == CLOSE
    return r, t


def _sold_at(r: NightRig) -> dt.datetime:
    """When the broker filled the sell that closed the contract."""
    (sold,) = [x for x in sells(r, OCC) if x.status == "filled"]
    assert sold.type == "limit" and sold.filled_at is not None
    return sold.filled_at


# ---- required: red today ---------------------------------------------------------------------------------------
def test_a_position_held_past_the_session_close_disarms_with_a_reason_code_that_names_the_cause(tmp_path: Path) -> None:
    r, t = _late_trade(tmp_path)
    run_until(r, CLOSE - dt.timedelta(seconds=15))
    assert t.held == 1 and REASON not in disarm_codes(r)  # the session-end flatten is trying; not past the close yet
    run_until(r, CLOSE + dt.timedelta(seconds=30))
    assert t.state == "open" and t.held == 1 and r.b.held_qty(OCC) == 1  # held past the close
    assert disarm_codes(r).count(REASON) == 1  # the journal's disarm row names the cause
    assert [d["reason_code"] for d in r.disarm_reports].count(REASON) == 1  # and the api is told
    assert not r.gw.armed()
    run_until(r, CLOSE + dt.timedelta(minutes=20))
    assert disarm_codes(r).count(REASON) == 1  # one row, not one a poll
    assert r.pages.count(PAGE) == 1 and wakes(PAGE)


def test_a_position_held_past_the_close_disarms_also_when_nothing_was_armed(tmp_path: Path) -> None:
    r, t = _late_trade(tmp_path, expires_at=_at(15, 45).isoformat())  # the arming ends a quarter hour before the close
    run_until(r, CLOSE - dt.timedelta(seconds=15))
    assert r.gw.arming is None and not r.gw.armed()  # nothing is armed
    assert t.held == 1 and REASON not in disarm_codes(r)
    run_until(r, CLOSE + dt.timedelta(seconds=30))
    assert t.state == "open" and t.held == 1
    assert disarm_codes(r).count(REASON) == 1, "held past the close with nothing armed: no disarm row"
    assert [d["reason_code"] for d in r.disarm_reports].count(REASON) == 1
    run_until(r, CLOSE + dt.timedelta(minutes=20))
    assert disarm_codes(r).count(REASON) == 1


def test_a_position_found_held_the_morning_after_a_close_nobody_watched_disarms_too(tmp_path: Path) -> None:
    r, t = _late_trade(tmp_path)
    r.restart()  # the process is gone over the close and starts the next morning, before the open
    r.clock.t = _at(8, 0, day=2)
    t = r.oms.trades[t.trade_id]
    run_until(r, _at(8, 1, day=2))
    assert t.state == "open" and t.held == 1 and not r.gw._in_session()
    assert disarm_codes(r).count(REASON) == 1, "a position held since before yesterday's close: no disarm row"


# ---- guards: green today, and still green with the rule ---------------------------------------------------------
def test_guard_flat_at_the_close_disarms_nothing(tmp_path: Path) -> None:
    r, t = _late_trade(tmp_path)
    before = disarm_codes(r)
    r.fill_sells_when_sleeping(OCC)  # the session-end flatten's first sell is taken
    run_until(r, CLOSE + dt.timedelta(minutes=20))
    assert t.state == "closed" and t.held == 0 and r.b.held_qty(OCC) == 0
    assert _sold_at(r) < CLOSE
    assert disarm_codes(r) == before and not r.disarm_reports and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_a_trade_closed_in_the_last_seconds_before_the_close_disarms_nothing(tmp_path: Path) -> None:
    r, t = _late_trade(tmp_path)
    before = disarm_codes(r)
    run_until(r, CLOSE - dt.timedelta(seconds=30))
    assert t.state == "open" and t.held == 1  # ten minutes of flatten, still held
    r.fill_sells_when_sleeping(OCC)  # and then a sell is taken
    run_until(r, CLOSE + dt.timedelta(minutes=20))
    assert t.state == "closed" and t.held == 0
    assert _sold_at(r) < CLOSE
    assert disarm_codes(r) == before and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_no_trade_at_the_close_disarms_nothing(tmp_path: Path) -> None:
    r = NightRig(tmp_path, now=_at(15, 30))
    r.arm()
    before = disarm_codes(r)
    run_until(r, CLOSE + dt.timedelta(minutes=20))
    assert disarm_codes(r) == before and not r.disarm_reports and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)
