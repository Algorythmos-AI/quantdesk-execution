"""Two blind exits in one day.

A blind exit is the exit an engine posts when it has had no usable price for its position for its configured time.
What the gateway receives is an `exit` intent whose `reason_code` is EXIT_BLIND: the options engine builds the code
from its own exit reason, as it builds EXIT_TIME or EXIT_PREMIUM. The intent contract leaves `reason_code` free
(two to 32 capitals, digits and underscores), so the value is the engine's and no contract of this repository lists it.

Today nothing in the gateway counts them.

Required: the gateway counts, for each engine and each New York day, the exit intents whose reason says blind. On the
second of a day it disarms with a reason code that names the cause and pages once at the priority that wakes the
owner. The exit itself goes out as any other. The count is made from the gateway's durable intents: a restart between
the first and the second does not lose it.

The reason code asserted here, BLIND_EXITS, is a proposal: it is in no contract yet.

Every blind exit here is the first intent of its exit, for a trade of its own. The engine sends a later attempt of the
same exit with a suffix (EXIT_BLIND_R1); whether that is a second blind exit or the first one again is not said by
the rule, and no test here decides it.

The tests named `test_guard_...` pass today and must still pass with the rule in place.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET

from doubles.night import NightRig, disarm_codes, option_trade, run, sells, wakes
from doubles.rig import OCC
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
OTHER = "gap_hunter"
BLIND = "EXIT_BLIND"  # what the engine sends
REASON = "BLIND_EXITS"  # proposed
PAGE = f"DISARMED_{REASON}"
OCC_2 = "ABC261204C00021000"
OCC_3 = "ABC261204C00022000"


def _exit(r: NightRig, occ: str, reason: str = BLIND) -> Any:
    """The options engine asks to sell its contract of `occ`, giving `reason`."""
    return r.submit(_exit_doc(r, occ, reason))


def _exit_doc(r: NightRig, occ: str, reason: str = BLIND) -> dict[str, Any]:
    return r.intent("exit", engine=ENGINE, option=True, occ=occ, qty=1, limit=1.9, stop=None, reason=reason)


def _holding(tmp_path: Path, *occs: str) -> tuple[NightRig, list[Trade]]:
    """Armed in session, the options engine holding one contract of each of `occs`; the market takes a sell."""
    r = NightRig(tmp_path)
    r.arm()
    trades = [option_trade(r, engine=ENGINE, occ=occ) for occ in occs]
    for occ in occs:
        r.fill_sells_when_sleeping(occ)
    return r, trades


# ---- required: red today ---------------------------------------------------------------------------------------
def test_the_second_blind_exit_of_an_engines_day_disarms_with_a_reason_code_that_names_the_cause(
    tmp_path: Path,
) -> None:
    r, (a, _) = _holding(tmp_path, OCC, OCC_2)
    before = disarm_codes(r)
    assert _exit(r, OCC).status == "accepted"
    run(r, 60)
    assert a.state == "closed" and disarm_codes(r) == before and r.gw.armed()  # one: nothing
    assert _exit(r, OCC_2).status == "accepted"
    run(r, 15)
    assert disarm_codes(r) == [*before, REASON]  # the journal's disarm row names the cause
    assert [d["reason_code"] for d in r.disarm_reports] == [REASON]  # and the api is told
    assert not r.gw.armed()
    r.quotes.set("QRS", "19.99", "20.01")
    refused = r.submit(r.intent(engine=OTHER, symbol="QRS"))
    assert refused.status == "refused" and PAGE in refused.codes


def test_the_second_blind_exit_is_paged_once_at_the_priority_that_wakes(tmp_path: Path) -> None:
    r, _ = _holding(tmp_path, OCC, OCC_2)
    _exit(r, OCC)
    run(r, 60)
    assert PAGE not in r.pages
    _exit(r, OCC_2)
    run(r, 600)  # ten minutes of polls
    assert r.pages.count(PAGE) == 1  # once, not once a poll
    assert wakes(PAGE)


def test_a_restart_between_the_first_blind_exit_and_the_second_does_not_lose_the_count(tmp_path: Path) -> None:
    r, _ = _holding(tmp_path, OCC, OCC_2)
    assert _exit(r, OCC).status == "accepted"
    run(r, 60)
    r.restart()  # a new process: what it knows of the first blind exit is what is on disk
    r.fill_sells_when_sleeping(OCC_2)
    run(r, 15)
    assert REASON not in disarm_codes(r)
    assert _exit(r, OCC_2).status == "accepted"
    run(r, 15)
    assert disarm_codes(r).count(REASON) == 1, "two blind exits today, a restart between them: no disarm"
    assert [d["reason_code"] for d in r.disarm_reports].count(REASON) == 1


# ---- guards: green today, and still green with the rule ---------------------------------------------------------
def test_guard_the_second_blind_exit_itself_goes_out_as_any_other(tmp_path: Path) -> None:
    r, (_, b) = _holding(tmp_path, OCC, OCC_2)
    _exit(r, OCC)
    run(r, 60)
    res = _exit(r, OCC_2)
    assert res.status == "accepted" and res.detail["flat"] is True
    (sent,) = sells(r, OCC_2)
    assert sent.type == "limit" and sent.qty == 1 and str(sent.limit) == "1.90" and sent.status == "filled"
    assert r.outbox.legs[sent.cid].kind == "exit"
    assert b.state == "closed" and b.held == 0 and r.b.held_qty(OCC_2) == 0


def test_guard_one_blind_exit_does_nothing_more_than_today(tmp_path: Path) -> None:
    r, (a,) = _holding(tmp_path, OCC)
    before = disarm_codes(r)
    res = _exit(r, OCC)
    assert res.status == "accepted" and res.detail["flat"] is True and a.state == "closed"
    run(r, 600)
    assert disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_one_blind_exit_posted_twice_is_one_blind_exit(tmp_path: Path) -> None:
    r, _ = _holding(tmp_path, OCC)
    before = disarm_codes(r)
    doc = _exit_doc(r, OCC)
    assert r.submit(doc).status == "accepted"
    assert r.submit(doc).status == "duplicate"  # the same intent, read again by its id
    run(r, 600)
    assert disarm_codes(r) == before and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_two_blind_exits_on_different_days_do_not_add_up(tmp_path: Path) -> None:
    r, (a,) = _holding(tmp_path, OCC)
    assert _exit(r, OCC).status == "accepted" and a.state == "closed"  # the first day's one blind exit
    run(r, 60)
    r.clock.t = dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET)  # the next day, in session
    r.arm()
    assert r.gw.armed()
    b = option_trade(r, engine=ENGINE, occ=OCC_2)
    r.fill_sells_when_sleeping(OCC_2)
    assert _exit(r, OCC_2).status == "accepted" and b.state == "closed"  # the second day's one blind exit
    run(r, 600)
    assert REASON not in disarm_codes(r) and PAGE not in r.pages and r.gw.armed()


def test_guard_another_engines_blind_exit_does_not_count(tmp_path: Path) -> None:
    r, (a,) = _holding(tmp_path, OCC)
    before = disarm_codes(r)
    _, other = r.entered(symbol="XYZ")  # the other engine's own trade
    r.fill_sells_when_sleeping("XYZ")
    assert _exit(r, OCC).status == "accepted" and a.state == "closed"
    doc = r.intent("exit", engine=OTHER, symbol="XYZ", qty=10, limit=19.9, stop=None, reason=BLIND)
    assert r.submit(doc).status == "accepted" and other.state == "closed"
    run(r, 600)  # one blind exit each
    assert disarm_codes(r) == before and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_exits_whose_reason_is_not_blind_are_not_counted(tmp_path: Path) -> None:
    r, (a, b, c) = _holding(tmp_path, OCC, OCC_2, OCC_3)
    before = disarm_codes(r)
    assert _exit(r, OCC, "EXIT_TIME").status == "accepted" and a.state == "closed"
    assert _exit(r, OCC_2, "EXIT_PREMIUM").status == "accepted" and b.state == "closed"
    assert _exit(r, OCC_3).status == "accepted" and c.state == "closed"  # the day's one blind exit
    run(r, 600)
    assert disarm_codes(r) == before and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)
