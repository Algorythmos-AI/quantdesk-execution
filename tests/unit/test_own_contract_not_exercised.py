"""DNE-1: on its last day a contract of ours is told "do not exercise" although the list of positions does not come, or
comes with a row nobody can read. Before, such a row was "nothing held": the day's sweep was over with nothing sent and
nothing said, and a contract still held at the close could turn into 100 shares.

Every positions answer comes through the real adapter (`Wire`); the instruction goes to the double's list."""

from __future__ import annotations

import datetime as dt
import itertools
from pathlib import Path
from typing import Any, cast

import pytest
from quantdesk_core.clock import ET, Calendar

from doubles.night import NightRig
from doubles.real_reads import RealReads
from doubles.rig import OCC
from quantdesk_execution import jobs
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.budget import BudgetExhausted, Pool
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass
from unit.test_own_row_unread import BAD, FOREIGN, Wire, our_sells
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, option_entry, polls

LAST_DAY = dt.date(2026, 12, 4)  # the date in OCC
OTHER = "XYZ261204C00050000"  # held, expires today, and not ours
FAULTS = pytest.mark.parametrize("fault", ["list-row", "both-reads", "no-list"])


def held(tmp_path: Path, day: dt.date = LAST_DAY, close: str = "16:00") -> tuple[NightRig, Trade, Wire]:
    r = NightRig(tmp_path, now=dt.datetime.combine(day, dt.time(10), tzinfo=ET))
    first, days = dt.date(2026, 11, 30), [dt.date(2026, 11, 30) + dt.timedelta(days=n) for n in range(30)]
    rows = [{"date": d.isoformat(), "open": "09:30", "close": close} for d in days if d.weekday() < 5]
    r.market.cal = Calendar(rows, first, days[-1])
    r.gw.calendar = r.market.cal
    ends = dt.datetime.combine(day, dt.time.fromisoformat(close), tzinfo=ET)
    r.b.clock_reply = (True, dt.datetime.combine(dt.date(2026, 12, 7), dt.time(9, 30), tzinfo=ET), ends)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r)
    return r, t, Wire(r)


def at(r: NightRig, hour: int, minute: int, second: int = 0) -> None:
    r.clock.t = dt.datetime.combine(r.gw.ny_date(), dt.time(hour, minute, second), tzinfo=ET)


def until(r: NightRig, hour: int, minute: int, second: int) -> None:
    end = dt.datetime.combine(r.gw.ny_date(), dt.time(hour, minute, second), tzinfo=ET)
    while r.clock() < end:
        polls(r, 2, every=2.0)


def break_it(w: Wire, fault: str) -> None:
    if fault == "no-list":
        w.garbled = True
    else:
        w.bad = BAD["quantity-null"]
    w.only = "" if fault == "both-reads" else "list"


def unsold(r: NightRig, w: Wire, fault: str) -> None:
    """The fault began before the day's close of 14:45, so nothing was sold: 14:54:58, our stop rests."""
    at(r, 14, 40)
    polls(r, 4, every=2.0)
    break_it(w, fault)
    until(r, 14, 54, 56)
    assert r.b.held_qty(OCC) == 1 and r.b.dne == []


def refuse(r: NightRig, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    asked: list[float] = []

    def no(_contract: str) -> None:
        asked.append(r.clock().timestamp())
        raise BrokerRejected(403, "dne refused")

    monkeypatch.setattr(r.b, "do_not_exercise", no)
    return asked


@FAULTS
@pytest.mark.parametrize(("close", "due"), [("16:00", (14, 55)), ("13:00", (11, 55))])
def test_dne1_our_contract_is_instructed_on_its_last_day(
    tmp_path: Path, fault: str, close: str, due: tuple[int, int]
) -> None:
    """At close - 65 min, once, half days too. The sweep is a failed try all the same: it is tried for two minutes, is
    never marked as done, and pages."""
    r, t, w = held(tmp_path, close=close)
    at(r, due[0], due[1] - 15)
    polls(r, 4, every=2.0)
    break_it(w, fault)
    until(r, due[0], due[1] - 1, 56)
    assert r.b.dne == []
    polls(r, 20, every=2.0)
    assert r.b.dne == [OCC] and "DNE_SENT" in r.pages and "DNE_SWEEP_FAILED" not in r.pages
    polls(r, 180, every=2.0)
    assert r.b.dne == [OCC] and r.pages.count("DNE_SWEEP_FAILED") == 1 and not r.gw.swept_today()
    assert [x.id for x in r.b.resting_stops(OCC)] == [t.stop_broker_id]


@FAULTS
def test_dne1_the_first_whole_answer_ends_the_sweep_as_done(tmp_path: Path, fault: str) -> None:
    r, _, w = held(tmp_path)
    unsold(r, w, fault)
    polls(r, 30, every=2.0)
    assert r.b.dne == [OCC] and not r.gw.swept_today()
    w.bad, w.garbled = None, False
    polls(r, 4, every=2.0)
    assert r.gw.swept_today() and r.b.dne == [OCC]
    polls(r, 200, every=2.0)
    assert "DNE_SWEEP_FAILED" not in r.pages and r.b.dne == [OCC]


@pytest.mark.parametrize("row", FOREIGN)
def test_dne1_a_bad_row_beside_our_good_one_gives_one_instruction(tmp_path: Path, row: Any) -> None:
    """And a readable contract that is not ours is instructed as it was before."""
    r, _, w = held(tmp_path)
    r.b.pos[OTHER] = [1, r.b.pos[OCC][1], AssetClass.OPTION]
    at(r, 14, 55)
    w.beside = [row]
    assert r.gw.dne_sweep() is None and sorted(r.b.dne) == [OCC, OTHER]
    assert r.gw.dne_sweep() is None and sorted(r.b.dne) == [OCC, OTHER]


@FAULTS
def test_dne1_a_contract_that_expires_later_is_not_instructed(tmp_path: Path, fault: str) -> None:
    r, _, w = held(tmp_path, day=dt.date(2026, 12, 3))
    at(r, 14, 54, 50)
    break_it(w, fault)
    polls(r, 180, every=2.0)
    assert r.b.dne == [] and r.gw.dne_left == []


@FAULTS
def test_dne1_with_no_trusted_calendar_nothing_is_picked(tmp_path: Path, fault: str) -> None:
    r, _, w = held(tmp_path)
    at(r, 14, 55)
    r.market.cal = r.gw.calendar = r.gw._session_kept = None  # as in a process that never held one
    break_it(w, fault)
    assert r.gw.dne_sweep() is None and r.b.dne == [] and "DNE_SWEEP_NO_CALENDAR" in r.pages
    assert r.gw.dne_sweep(by_date=True) is None and r.b.dne == [OCC]  # the poll's, by the date in the symbol


@pytest.mark.parametrize("fault", ["no-list", "foreign-row"])
def test_dne1_a_trade_sold_already_is_refused_and_paged_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """Our books still hold a lot the broker sold (its message was missed). The broker refuses: one page, one try each
    ten seconds, so that these tries never take the calls a close needs."""
    r, t, w = held(tmp_path)
    unsold(r, w, "no-list")
    if fault == "foreign-row":  # our row goes with the lot, a row nobody can read stays
        w.garbled, w.only, w.beside = False, "", [None]
    asked, before = refuse(r, monkeypatch), our_sells(r)
    r.b.fill(t.stop_broker_id, "1.50")
    polls(r, 200, every=2.0)
    assert len(asked) >= 5 and all(b - a >= 10 for a, b in itertools.pairwise(asked))
    assert r.pages.count("DNE_REFUSED") == 1 and r.pages.count("DNE_SWEEP_FAILED") == 1
    assert our_sells(r) == before


@FAULTS
def test_dne1_a_restart_between_two_tries_instructs_again_and_no_more(tmp_path: Path, fault: str) -> None:
    r, _, w = held(tmp_path)
    unsold(r, w, fault)
    polls(r, 10, every=2.0)
    r.holder = "execution.serve.2"
    r.restart()
    polls(r, 60, every=2.0)
    assert r.b.dne == [OCC, OCC]  # what was told is kept by the process, as before


@FAULTS
def test_dne1_the_backstop_job_instructs_our_contract_and_fails_loudly(tmp_path: Path, fault: str) -> None:
    r, _, w = held(tmp_path)
    at(r, 14, 55)
    break_it(w, fault)
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.FAILED
    assert r.b.dne == [OCC] and "DNE_SWEEP_FAILED" in r.pages


@pytest.mark.parametrize("how", ["exit", "kill3"])
@pytest.mark.parametrize("refused", [False, True])
def test_dne1_the_instruction_holds_no_close_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, refused: bool
) -> None:
    """The list goes bad as the sweep begins, and a close is asked in the same seconds: it goes out as without it."""
    r, _, w = held(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    # the flatten of 14:45 has not made it flat: here nobody asked it
    monkeypatch.setattr(type(r.gw), "_expiry_rules", lambda _gw: None)
    at(r, 14, 54, 56)
    polls(r, 2, every=2.0)
    before, doc = our_sells(r), exit_intent(r)
    if refused:
        refuse(r, monkeypatch)
    break_it(w, "list-row")
    polls(r, 4, every=2.0)
    if how == "exit":
        r.submit(doc)
    else:
        r.kill(3, ENGINE)
    polls(r, 6, every=2.0)
    assert r.b.held_qty(OCC) == 0 and len(our_sells(r)) == len(before) + 1


def test_dne1_the_pause_after_a_refusal_runs_on_the_monotonic_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wall clock set back or forward neither lengthens nor ends it."""
    r, _, w = held(tmp_path)
    at(r, 14, 55)
    since = [1000.0]
    r.gw.monotonic = lambda: since[0]
    asked = refuse(r, monkeypatch)
    break_it(w, "no-list")
    for passed, minutes, tries in [(0.0, 0, 1), (9.9, 3, 1), (10.0, -5, 2), (19.9, 0, 2), (20.0, 0, 3)]:
        since[0] = 1000.0 + passed
        r.clock.t += dt.timedelta(minutes=minutes)
        assert r.gw.dne_sweep() is None and len(asked) == tries


def test_dne1_a_whole_answer_ends_the_pause_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, _, w = held(tmp_path)
    at(r, 14, 55)
    with monkeypatch.context() as m:
        asked = refuse(r, m)
        break_it(w, "list-row")
        assert r.gw.dne_sweep() is None and r.gw.dne_sweep() is None and len(asked) == 1
    w.bad = None
    assert r.gw.dne_sweep() == [OCC] and r.b.dne == [OCC]


@FAULTS
@pytest.mark.parametrize("start", [(14, 58, 0), (14, 59, 40), (15, 0, 30)])
def test_dne1_a_service_started_late_still_tries_and_still_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, start: tuple[int, int, int]
) -> None:
    """The broker takes no instruction from 15:00 on: one sent before is taken, one sent after is refused and paged,
    and the page that the sweep failed comes two minutes after the first try, whenever that was."""
    r, _, w = held(tmp_path)
    unsold(r, w, fault)
    r.pages.clear()
    at(r, *start)
    taken = r.b.do_not_exercise

    def until_three(contract: str) -> None:
        if r.clock().astimezone(ET).time() >= dt.time(15):
            raise BrokerRejected(403, "too late")
        taken(contract)

    monkeypatch.setattr(r.b, "do_not_exercise", until_three)
    r.holder = "execution.serve.2"
    r.restart()
    polls(r, 118, every=2.0)
    assert "DNE_SWEEP_FAILED" not in r.pages
    polls(r, 8, every=2.0)
    assert r.pages.count("DNE_SWEEP_FAILED") == 1 and not r.gw.swept_today()
    late = start[0] == 15
    assert r.b.dne == ([] if late else [OCC]) and ("DNE_REFUSED" in r.pages) == late


def test_dne1_in_a_usual_day_the_last_try_lies_before_three(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, _, w = held(tmp_path)
    unsold(r, w, "no-list")
    asked = refuse(r, monkeypatch)
    until(r, 15, 5, 0)
    times = [dt.datetime.fromtimestamp(x, ET).time() for x in asked]
    assert min(times) >= dt.time(14, 55) and max(times) <= dt.time(14, 57, 2) and "DNE_SWEEP_FAILED" in r.pages


# ---- our own call budget is used up (a healthy broker; the list is refused by our own limit) ------------------------
def spent(r: NightRig, left: int) -> RealReads:
    """14:54:56 with every routine call used and `left` protective ones. The instruction is charged as the adapter
    charges it: a protective call."""
    net = RealReads(r)
    net._charge("do_not_exercise", lambda _contract: "protect")
    at(r, 14, 53, 56)
    polls(r, 60, every=2.0)
    drain(net, left)
    return net


def drain(net: RealReads, left: int) -> None:
    now = net.r.clock().timestamp()
    for pool, keep in (("routine", 0), ("protect", left)):
        for _ in range(net.budget._w[pool].free(now) - keep):
            net.budget.take(cast(Pool, pool))


def seconds_to_flat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, left: int, sweep: bool) -> tuple[int, float]:
    """The instructions sent by 14:55:02 and the seconds a kill 3 of then takes to be flat; our stop rests until its
    sale begins."""
    r, _, _ = held(tmp_path / str(sweep))
    r.fill_sells_when_sleeping(OCC)
    with monkeypatch.context() as m:
        m.setattr(type(r.gw), "_expiry_rules", lambda _gw: None)
        if not sweep:
            m.setattr(type(r.gw), "_dne_rules", lambda _gw: None)
        spent(r, left)
        until(r, 14, 55, 2)
        told, start = len(r.b.dne), r.clock()
        r.kill(3, ENGINE)
        while r.b.held_qty(OCC):
            assert r.b.resting_stops(OCC) and (r.clock() - start).total_seconds() < 120
            polls(r, 2, every=2.0)
        assert len(r.b.dne) == told
        return told, (r.clock() - start).total_seconds()


@pytest.mark.parametrize("left", [1, 2, 4, 8, 12])
def test_dne1_with_no_routine_call_left_it_is_sent_once_and_the_close_is_as_soon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, left: int
) -> None:
    told, took = seconds_to_flat(tmp_path, monkeypatch, left, sweep=True)
    assert told == 1 and took == seconds_to_flat(tmp_path, monkeypatch, left, sweep=False)[1]


def test_dne1_named_limit_with_just_the_calls_of_one_close_left_the_close_waits_for_the_next_minute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The instruction takes one of the calls a close needs to begin: one asked right after it goes out when the window has
    room again, under a minute later, with the stop resting until then."""
    told, took = seconds_to_flat(tmp_path, monkeypatch, 7, sweep=True)
    assert told == 1 and took < 60
    assert seconds_to_flat(tmp_path, monkeypatch, 7, sweep=False)[1] < took


@pytest.mark.parametrize("comes_back", [False, True])
def test_dne1_with_no_call_left_at_all_it_is_asked_again_and_a_sweep_that_never_got_one_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, comes_back: bool
) -> None:
    r, _, _ = held(tmp_path)
    monkeypatch.setattr(type(r.gw), "_expiry_rules", lambda _gw: None)
    net = spent(r, 0)
    tries: list[float] = []
    send = r.b.do_not_exercise

    def counted(contract: str) -> None:
        tries.append(r.clock().timestamp())
        send(contract)

    monkeypatch.setattr(r.b, "do_not_exercise", counted)
    take, back = net.budget.take, dt.time(14, 55, 30) if comes_back else dt.time(23)

    def none_free(pool: Pool = "routine") -> None:
        if r.clock().astimezone(ET).time() < back:
            raise BudgetExhausted(pool)
        take(pool)

    monkeypatch.setattr(net.budget, "take", none_free)
    until(r, 14, 57, 10)
    assert all(b - a >= 10 for a, b in itertools.pairwise(tries))
    if comes_back:
        assert r.b.dne == [OCC] and "DNE_SENT" in r.pages and "DNE_SWEEP_FAILED" not in r.pages
    else:
        assert r.b.dne == [] and len(tries) >= 10 and r.pages.count("DNE_SWEEP_FAILED") == 1


@FAULTS
def test_dne1_the_backstop_jobs_own_process_knows_our_trades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """The serving gateway could send nothing; the job, a new process beside it with its own calls, reads our trades
    from the disk and instructs, although it cannot read the list either."""
    r, t, w = held(tmp_path)
    unsold(r, w, fault)
    with monkeypatch.context() as m:
        asked = refuse(r, m)
        polls(r, 10, every=2.0)
        assert asked and r.b.dne == []
    r.build(job=True)
    assert [x.trade_id for x in r.gw.oms.active()] == [t.trade_id]
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.FAILED
    assert r.b.dne == [OCC]
