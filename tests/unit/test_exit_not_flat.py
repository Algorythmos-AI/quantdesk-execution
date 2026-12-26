"""An exit that has not made its trade flat after five minutes.

Today the gateway does nothing about it: an engine's exit whose sell does not fill is cancelled after its time, the
stop is rested again, and the trade stays open until the engine asks again. Only the engine pages.

Required of the gateway: when an engine's exit or flatten was first asked five minutes ago, in session, and its trade
is still not flat, it trips a standing latch of its own, `exit_not_flat`, exactly as the `unprotected` latch is
tripped (risk/latches.py): a file, in force until the owner removes it, read through `Latches.active`; it pages
LATCH_EXIT_NOT_FLAT once at the priority that wakes the owner; and it is disarmed for it as for any latch, by a
journalled disarm whose reason is LATCH. No new disarm reason, and nothing new in the control contract. It sends
nothing new because of this rule: what it already does for the trade (the stop rested again, a flatten's own tries)
carries on.

Every exit here is for the whole trade. An exit that is meant to leave lots (a partial) is not covered: the rule as
written does not say what "not flat" means for it.

The tests named `test_guard_...` pass today and must still pass with the rule in place.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from doubles.night import (
    NightRig,
    disarm_codes,
    holds_into_the_next_day,
    latch_page,
    latched,
    nothing_latched,
    option_trade,
    run_until,
    sells,
    wakes,
)
from doubles.rig import OCC
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
KIND = "exit_not_flat"  # the standing latch
PAGE = latch_page(KIND)  # LATCH_EXIT_NOT_FLAT
FIVE_MIN = dt.timedelta(minutes=5)
JUST_UNDER = dt.timedelta(minutes=4, seconds=59)
A_FEW_POLLS = dt.timedelta(seconds=15)


def _exit(r: NightRig, limit: float, reason: str = "TARGET") -> Any:
    """The engine asks to sell its whole contract at `limit`."""
    return r.submit(r.intent("exit", engine=ENGINE, option=True, qty=1, limit=limit, stop=None, reason=reason))


def _flatten(r: NightRig) -> Any:
    doc = r.intent("flatten", engine=ENGINE, option=True, qty=1, limit=None, stop=None, otype="market", reason="FLAT")
    return r.submit(doc)


def _asked(tmp_path: Path, *, flatten: bool = False) -> tuple[NightRig, Trade, dt.datetime]:
    """Armed in session, one contract under its stop, and the engine's exit (or flatten) asked now: the sell goes out
    and nobody takes it, so it is cancelled after its time and the stop rests again. Returns the time of the ask."""
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    asked = r.clock()
    res = _flatten(r) if flatten else _exit(r, 1.9)
    assert res.status == "accepted" and res.detail["flat"] is False
    assert t.state == "open" and t.held == 1 and len(sells(r, OCC)) == 1 and len(r.b.resting_stops(OCC)) == 1
    return r, t, asked


# ---- required: red today ---------------------------------------------------------------------------------------
def test_an_exit_first_asked_five_minutes_ago_with_its_trade_not_flat_trips_the_standing_latch(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    before = disarm_codes(r)
    run_until(r, asked + JUST_UNDER)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()
    run_until(r, asked + FIVE_MIN + A_FEW_POLLS)
    assert t.held == 1  # still not flat
    assert latched(r, KIND), "an exit asked five minutes ago, its trade not flat: no exit_not_flat latch"
    assert disarm_codes(r) == [*before, "LATCH"]  # the journal's disarm row: a latch
    assert [d["reason_code"] for d in r.disarm_reports] == ["LATCH"]  # and the api is told
    assert not r.gw.armed()
    r.quotes.set("QRS", "19.99", "20.01")
    refused = r.submit(r.intent(engine="gap_hunter", symbol="QRS"))
    assert refused.status == "refused" and PAGE in refused.codes
    assert holds_into_the_next_day(r, KIND)  # standing: tomorrow's arming is refused for it


def test_an_exit_not_flat_after_five_minutes_is_paged_once_at_the_priority_that_wakes(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    run_until(r, asked + JUST_UNDER)
    assert PAGE not in r.pages
    run_until(r, asked + FIVE_MIN + dt.timedelta(minutes=10))  # ten more minutes not flat, a poll every 5 s
    assert t.held == 1
    assert r.pages.count(PAGE) == 1  # once, not once a poll
    assert wakes(PAGE)


def test_the_five_minutes_run_from_the_first_ask_not_from_the_latest(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    before = disarm_codes(r)
    run_until(r, asked + dt.timedelta(minutes=3))
    assert _exit(r, 1.89, "AGAIN").status == "accepted"  # asked again, three minutes on: another intent, unfilled too
    run_until(r, asked + JUST_UNDER)
    assert nothing_latched(r) and disarm_codes(r) == before and t.held == 1
    run_until(r, asked + FIVE_MIN + A_FEW_POLLS)  # five minutes from the first ask, two from the second
    assert latched(r, KIND) and disarm_codes(r) == [*before, "LATCH"]


def test_a_flatten_first_asked_five_minutes_ago_with_its_trade_not_flat_trips_the_standing_latch_too(
    tmp_path: Path,
) -> None:
    r, t, asked = _asked(tmp_path, flatten=True)
    before = disarm_codes(r)
    run_until(r, asked + JUST_UNDER)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()
    run_until(r, asked + FIVE_MIN + A_FEW_POLLS)
    assert t.held == 1
    assert latched(r, KIND) and disarm_codes(r) == [*before, "LATCH"]
    assert r.pages.count(PAGE) == 1 and wakes(PAGE)


def test_the_rule_sends_nothing_new_and_leaves_the_trade_under_its_stop(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    run_until(r, asked + JUST_UNDER)
    stop, placed = t.stop_broker_id, list(r.b.placed)
    run_until(r, asked + FIVE_MIN + dt.timedelta(minutes=2))
    assert latched(r, KIND), "an exit asked five minutes ago, its trade not flat: no exit_not_flat latch"
    assert r.b.placed == placed  # no sell, no stop: nothing was sent because of the rule
    assert t.state == "open" and t.held == 1 and len(sells(r, OCC)) == 1
    assert t.stop_broker_id == stop and [x.id for x in r.b.resting_stops(OCC)] == [stop]


# ---- guards: green today, and still green with the rule ---------------------------------------------------------
def test_guard_a_trade_flat_at_four_minutes_fifty_nine_disarms_nothing(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    before = disarm_codes(r)
    run_until(r, asked + dt.timedelta(minutes=4, seconds=58))
    r.fill_sells_when_sleeping(OCC)  # the market takes the engine's next sell
    assert _exit(r, 1.88, "LATE").detail["flat"] is True
    assert t.state == "closed" and t.held == 0 and r.clock() - asked <= JUST_UNDER  # flat inside 4:59
    run_until(r, asked + FIVE_MIN + dt.timedelta(minutes=10))
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_a_trade_closed_by_its_stop_inside_five_minutes_disarms_nothing(tmp_path: Path) -> None:
    r, t, asked = _asked(tmp_path)
    before = disarm_codes(r)
    run_until(r, asked + dt.timedelta(minutes=2))
    r.b.fill(t.stop_broker_id, "1.50")  # the stop fills: flat, whatever became of the exit
    run_until(r, asked + FIVE_MIN + dt.timedelta(minutes=10))
    assert t.state == "closed" and t.held == 0
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_a_trade_with_no_exit_asked_is_never_disarmed_for_staying_open(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before, placed = disarm_codes(r), list(r.b.placed)
    run_until(r, r.clock() + dt.timedelta(minutes=30))
    assert t.state == "open" and not t.exit_cids and r.b.placed == placed
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_five_minutes_after_an_unfilled_exit_the_gateway_has_sent_nothing_and_the_stop_rests(
    tmp_path: Path,
) -> None:
    r, t, asked = _asked(tmp_path)
    stop, placed = t.stop_broker_id, list(r.b.placed)
    run_until(r, asked + FIVE_MIN + dt.timedelta(minutes=2))
    assert r.b.placed == placed  # no market order, no second sell: the gateway closes nothing by itself here
    assert t.state == "open" and t.held == 1 and len(sells(r, OCC)) == 1
    assert t.stop_broker_id == stop and [x.id for x in r.b.resting_stops(OCC)] == [stop]
