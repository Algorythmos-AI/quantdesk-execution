"""Blind exits on two trades in one day.

A blind exit is the exit an engine posts when it has had no usable price for its position for its configured time.
What the gateway receives is an `exit` intent whose `reason_code` is EXIT_BLIND, and EXIT_BLIND_R1, EXIT_BLIND_R2 and
so on for a later attempt of the same exit: the options engine builds the code from its own exit reason, as it builds
EXIT_TIME or EXIT_PREMIUM. The intent contract leaves `reason_code` free (two to 32 capitals, digits and
underscores), so the value is the engine's and no contract of this repository lists it.

Today nothing in the gateway counts them.

Required: the gateway counts blind exits by trade, for each engine and each New York day. EXIT_BLIND and every
EXIT_BLIND_R<n> for the same trade are one blind exit. An exit it cannot tie to a trade does not count. At the first
blind exit of a second trade of that engine on the same day it trips a standing latch of its own, `blind_exits`,
exactly as the `unprotected` latch is tripped (risk/latches.py): a file, in force until the owner removes it, read
through `Latches.active`; it pages LATCH_BLIND_EXITS once at the priority that wakes the owner; and it is disarmed for
it as for any latch, by a journalled disarm whose reason is LATCH. No new disarm reason, and nothing new in the
control contract. The exit itself goes out as any other. The count is made from what the gateway keeps on disk: a
restart between the first trade's blind exit and the second's does not lose it.

The tests named `test_guard_...` pass today and must still pass with the rule in place.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET

from doubles.night import (
    NightRig,
    disarm_codes,
    holds_into_the_next_day,
    latch_page,
    latched,
    nothing_latched,
    option_trade,
    run,
    sells,
    wakes,
)
from doubles.rig import OCC
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
OTHER = "gap_hunter"
BLIND = "EXIT_BLIND"  # what the engine sends; a later attempt of the same exit carries _R1, _R2, ...
KIND = "blind_exits"  # the standing latch
PAGE = latch_page(KIND)  # LATCH_BLIND_EXITS
OCC_2 = "ABC261204C00021000"
OCC_3 = "ABC261204C00022000"


def _exit_doc(r: NightRig, occ: str, reason: str = BLIND, limit: float = 1.9) -> dict[str, Any]:
    return r.intent("exit", engine=ENGINE, option=True, occ=occ, qty=1, limit=limit, stop=None, reason=reason)


def _exit(r: NightRig, occ: str, reason: str = BLIND, limit: float = 1.9) -> Any:
    """The options engine asks to sell its contract of `occ` at `limit`, giving `reason`."""
    return r.submit(_exit_doc(r, occ, reason, limit))


def _three_blind_attempts(r: NightRig, occ: str, t: Trade) -> None:
    """The engine's blind exit of one trade, tried three times; nobody takes a sell, so the trade stays open."""
    for reason, limit in ((BLIND, 1.9), (f"{BLIND}_R1", 1.85), (f"{BLIND}_R2", 1.8)):
        res = _exit(r, occ, reason, limit)
        assert res.status == "accepted" and res.detail["flat"] is False
    assert t.state == "open" and t.held == 1 and len(sells(r, occ)) == 3  # each went out; none filled


def _holding(tmp_path: Path, *occs: str, taken: bool = True) -> tuple[NightRig, list[Trade]]:
    """Armed in session, the options engine holding one contract of each of `occs`; the market takes a sell, or with
    `taken` false nobody does."""
    r = NightRig(tmp_path)
    r.arm()
    trades = [option_trade(r, engine=ENGINE, occ=occ) for occ in occs]
    for occ in occs if taken else ():
        r.fill_sells_when_sleeping(occ)
    return r, trades


# ---- required: red today ---------------------------------------------------------------------------------------
def test_the_first_blind_exit_of_a_second_trade_that_day_trips_the_standing_latch_and_disarms(tmp_path: Path) -> None:
    r, (a, _) = _holding(tmp_path, OCC, OCC_2)
    before = disarm_codes(r)
    assert _exit(r, OCC).status == "accepted"
    run(r, 60)
    assert a.state == "closed" and nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()  # one trade
    assert _exit(r, OCC_2).status == "accepted"
    run(r, 15)
    assert latched(r, KIND), "blind exits on two trades of one engine today: no blind_exits latch"
    assert disarm_codes(r) == [*before, "LATCH"]  # the journal's disarm row: a latch
    assert [d["reason_code"] for d in r.disarm_reports] == ["LATCH"]  # and the api is told
    assert not r.gw.armed()
    r.quotes.set("QRS", "19.99", "20.01")
    refused = r.submit(r.intent(engine=OTHER, symbol="QRS"))
    assert refused.status == "refused" and PAGE in refused.codes
    assert holds_into_the_next_day(r, KIND)  # standing: tomorrow's arming is refused for it


def test_the_latch_is_paged_once_at_the_priority_that_wakes(tmp_path: Path) -> None:
    r, _ = _holding(tmp_path, OCC, OCC_2)
    _exit(r, OCC)
    run(r, 60)
    assert PAGE not in r.pages
    _exit(r, OCC_2)
    run(r, 600)  # ten minutes of polls
    assert r.pages.count(PAGE) == 1  # once, not once a poll
    assert wakes(PAGE)


def test_a_restart_between_the_first_trades_blind_exit_and_the_seconds_does_not_lose_the_count(tmp_path: Path) -> None:
    r, _ = _holding(tmp_path, OCC, OCC_2)
    assert _exit(r, OCC).status == "accepted"
    run(r, 60)
    r.restart()  # a new process: what it knows of the first blind exit is what is on disk
    r.fill_sells_when_sleeping(OCC_2)
    run(r, 15)
    assert not latched(r, KIND)
    assert _exit(r, OCC_2).status == "accepted"
    run(r, 15)
    assert latched(r, KIND), "blind exits on two trades today, a restart between them: no blind_exits latch"
    assert r.pages.count(PAGE) == 1 and wakes(PAGE)


def test_three_blind_attempts_on_one_trade_and_then_the_first_on_a_second_trade_trip_it(tmp_path: Path) -> None:
    r, (a, _) = _holding(tmp_path, OCC, OCC_2, taken=False)
    _three_blind_attempts(r, OCC, a)
    run(r, 30)
    assert not latched(r, KIND) and PAGE not in r.pages  # three attempts, one trade: one blind exit
    assert _exit(r, OCC_2).status == "accepted"  # the second trade's first
    run(r, 15)
    assert latched(r, KIND), "blind exits on two trades of one engine today: no blind_exits latch"
    assert r.pages.count(PAGE) == 1


def test_a_later_attempt_is_a_blind_exit_of_its_trade_like_the_first(tmp_path: Path) -> None:
    r, (a, _) = _holding(tmp_path, OCC, OCC_2)
    assert _exit(r, OCC).status == "accepted" and a.state == "closed"
    run(r, 30)
    assert _exit(r, OCC_2, f"{BLIND}_R1").status == "accepted"  # the second trade's blind exit, seen at its attempt 1
    run(r, 15)
    assert latched(r, KIND), "EXIT_BLIND on one trade and EXIT_BLIND_R1 on another today: no blind_exits latch"


# ---- guards: green today, and still green with the rule ---------------------------------------------------------
def test_guard_the_second_trades_blind_exit_itself_goes_out_as_any_other(tmp_path: Path) -> None:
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
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_three_blind_attempts_on_one_trade_do_nothing_more_than_one(tmp_path: Path) -> None:
    r, (a,) = _holding(tmp_path, OCC, taken=False)
    before = disarm_codes(r)
    _three_blind_attempts(r, OCC, a)
    r.fill_sells_when_sleeping(OCC)
    res = _exit(r, OCC, f"{BLIND}_R3", 1.75)  # the fourth is taken
    assert res.status == "accepted" and res.detail["flat"] is True and a.state == "closed"
    run(r, 600)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_one_blind_exit_posted_twice_is_one_blind_exit(tmp_path: Path) -> None:
    r, _ = _holding(tmp_path, OCC)
    before = disarm_codes(r)
    doc = _exit_doc(r, OCC)
    assert r.submit(doc).status == "accepted"
    assert r.submit(doc).status == "duplicate"  # the same intent, read again by its id
    run(r, 600)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()


def test_guard_a_blind_exit_the_gateway_cannot_tie_to_a_trade_does_not_count(tmp_path: Path) -> None:
    r, (a,) = _holding(tmp_path, OCC)
    before = disarm_codes(r)
    for occ in (OCC_2, OCC_3):  # contracts the engine holds no trade in
        res = _exit(r, occ)
        assert res.status == "refused" and res.codes == ["NO_TRADE"]
    assert _exit(r, OCC).status == "accepted" and a.state == "closed"  # the one blind exit of a trade
    run(r, 600)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()


def test_guard_blind_exits_of_two_trades_on_different_days_do_not_add_up(tmp_path: Path) -> None:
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
    assert not latched(r, KIND) and PAGE not in r.pages and r.gw.armed()


def test_guard_another_engines_blind_exit_does_not_count(tmp_path: Path) -> None:
    r, (a,) = _holding(tmp_path, OCC)
    before = disarm_codes(r)
    _, other = r.entered(symbol="XYZ")  # the other engine's own trade
    r.fill_sells_when_sleeping("XYZ")
    assert _exit(r, OCC).status == "accepted" and a.state == "closed"
    doc = r.intent("exit", engine=OTHER, symbol="XYZ", qty=10, limit=19.9, stop=None, reason=BLIND)
    assert r.submit(doc).status == "accepted" and other.state == "closed"
    run(r, 600)  # one trade's blind exit each
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()


def test_guard_exits_whose_reason_is_not_blind_are_not_counted(tmp_path: Path) -> None:
    r, (a, b, c) = _holding(tmp_path, OCC, OCC_2, OCC_3)
    before = disarm_codes(r)
    assert _exit(r, OCC, "EXIT_TIME").status == "accepted" and a.state == "closed"
    assert _exit(r, OCC_2, "EXIT_PREMIUM_R1").status == "accepted" and b.state == "closed"
    assert _exit(r, OCC_3).status == "accepted" and c.state == "closed"  # the day's one blind exit
    run(r, 600)
    assert nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()
