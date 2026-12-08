"""P-N2: with no calendar that answers for today, the protective rules take today's close from the broker clock.

Only the rules that close or instruct (the session-end flatten, the expiry-day flatten, the do-not-exercise sweep)
read it, and only from a reading taken today that said the market was open and closes later today; that close is
kept for the rest of the New York day. No entry is ever allowed by it.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json, intent_id, intent_terms

from doubles.rig import OCC, Rig, calendar
from quantdesk_execution import jobs
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.gateway import CALENDAR_RETRY_NONE_S
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass, BrokerClock

TUE = dt.date(2026, 12, 1)  # closes 16:00
EVE = dt.date(2026, 12, 24)  # closes 13:00
FRI = dt.date(2026, 12, 4)  # OCC's expiry; closes 16:00
LATER = "ABC261218C00020000"  # an option that expires on another day
SAT = "ABC261205C00020000"  # dated a Saturday: by the calendar its last trading day is FRI
ODD = "ABC26XX04C00020000"  # an option whose expiry cannot be read from its symbol


def at(day: dt.date, hhmm: str) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, int(hhmm[:2]), int(hhmm[3:]), tzinfo=ET)


def _without_a_calendar(r: Rig) -> None:
    """A new process in the session whose calendar fetch fails: the trades are read from disk, no calendar is held."""
    r.market.cal = None
    r.restart()
    r.gw.poll()
    assert r.gw.calendar is None and r.gw._session() is None


def _only(r: Rig) -> Trade:
    (t,) = r.oms.active()
    return t


def _option(r: Rig, occ: str) -> None:
    r.quotes.set(occ, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    doc["occ"] = occ
    doc["intent_id"] = intent_id("options_clone", r.clock().date(), canonical_json(intent_terms(doc)))
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    r.gw.poll()


@pytest.mark.parametrize(("day", "before", "due"), [(TUE, "15:49", "15:50"), (EVE, "12:49", "12:50")])
def test_pn2_with_no_calendar_every_trade_is_flat_by_the_broker_clocks_close_minus_10_minutes(
    tmp_path: Path, day: dt.date, before: str, due: str
) -> None:
    r = Rig(tmp_path, now=at(day, "10:30"))
    r.arm()
    r.entered()
    _without_a_calendar(r)
    r.clock.t = at(day, before)
    r.quotes.set("ABC", "19.99", "20.01")
    r.gw.poll()
    assert _only(r).state != "closed" and not [o for o in r.b.orders.values() if o.side == "sell" and o.type == "limit"]
    r.clock.t = at(day, due)
    r.quotes.set("ABC", "19.99", "20.01")
    r.fill_sells_when_sleeping("ABC")
    t = _only(r)
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "SESSION_END" and r.b.held_qty("ABC") == 0
    assert r.gw.calendar is None and r.gw._session() is None  # nothing was built from the clock


def test_pn2_with_no_calendar_every_option_is_flat_75_minutes_before_the_broker_clocks_close(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _option(r, LATER)  # it does not expire today; with no calendar that cannot be told, so it is treated as if it did
    _without_a_calendar(r)
    r.clock.t = at(TUE, "14:44")
    r.quotes.set(LATER, "1.95", "2.05")
    r.gw.poll()
    assert _only(r).state != "closed"
    r.clock.t = at(TUE, "14:45")
    r.quotes.set(LATER, "1.95", "2.05")
    r.fill_sells_when_sleeping(LATER)
    t = _only(r)
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "EXPIRY_FLAT" and r.b.held_qty(LATER) == 0


def test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(FRI, "14:54"))
    r.market.cal = None
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.pos[LATER] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.pos[ODD] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.pos["ABC"] = [10, Decimal("20.00"), AssetClass.STOCK]
    r.gw.poll()
    assert r.b.dne == [] and r.gw.calendar is None
    r.clock.t = at(FRI, "14:55")
    r.gw.poll()
    # the one dated today, and the one whose date cannot be read (never passed over); not the one dated the 18th
    assert sorted(r.b.dne) == sorted([OCC, ODD]) and LATER not in r.b.dne
    assert r.gw._dne_done == FRI and "DNE_SENT" in r.pages
    r.clock.sleep(2)
    r.gw.poll()
    assert len(r.b.dne) == 2  # once for the day
    other = Rig(tmp_path / "other", now=at(TUE, "14:55"))  # a day none of the dated contracts expires on
    other.market.cal = None
    other.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    other.b.pos[LATER] = [1, Decimal("2.00"), AssetClass.OPTION]
    other.gw.poll()
    assert other.b.dne == [] and other.gw._dne_done == TUE and "DNE_SENT" not in other.pages


def test_pn2_a_refused_do_not_exercise_in_the_sweep_is_paged_once_a_day(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(FRI, "14:55"))
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.pos[ODD] = [1, Decimal("2.00"), AssetClass.OPTION]

    def refuse(contract: str) -> None:
        raise TransportError("refused")

    r.b.do_not_exercise = refuse  # type: ignore[method-assign]
    r.market.cal = None
    r.gw.poll()
    assert r.gw.dne_sweep(by_date=True) == [] and r.gw.dne_sweep(by_date=True) == []
    assert r.pages.count("DNE_REFUSED") == 1


def test_pn2_the_job_s_sweep_with_no_calendar_is_still_a_failed_try(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(TUE, "14:55"))
    r.market.cal = None
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    assert r.gw.dne_sweep() is None and r.b.dne == [] and "DNE_SWEEP_NO_CALENDAR" in r.pages
    held = Rig(tmp_path / "held", now=at(FRI, "14:55"))  # by_date is for the clock's close only: with a calendar
    held.b.pos[ODD] = [1, Decimal("2.00"), AssetClass.OPTION]  # that has today's session the calendar decides
    held.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    held.b.pos[SAT] = [1, Decimal("2.00"), AssetClass.OPTION]  # dated Saturday: its last trading day is today
    assert held.gw.dne_sweep(by_date=True) == held.b.dne and sorted(held.b.dne) == sorted([OCC, ODD, SAT])
    job = Rig(tmp_path / "job", now=at(FRI, "14:55"))
    job.market.cal = None
    job.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    assert jobs.expiry_sweep(job.gw, sleep=job.clock.sleep) == jobs.FAILED and job.b.dne == []
    assert "DNE_SWEEP_FAILED" in job.pages


@pytest.mark.parametrize("hhmm", ["10:30", "15:49", "15:50", "15:59"])
def test_pn2_the_broker_clocks_close_never_allows_an_entry(tmp_path: Path, hhmm: str) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.market.cal = None
    r.restart()
    r.arm()
    r.clock.t = at(TUE, hhmm)
    r.gw.poll()
    assert (r.gw._clock_close() is not None) and r.gw._close_at() == at(TUE, "16:00")  # the protective close is known
    assert r.gw._session() is None and not r.gw._calendar_ok() and not r.gw.in_opening_minute()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and {"CALENDAR_NOT_COVERED", "MARKET_CLOSED"} <= set(res.codes)
    assert not r.b.placed and not r.gw.armed()


def _read(r: Rig, hhmm: str, *, is_open: bool = True, close: dt.datetime | None = None, day: dt.date = TUE) -> None:
    """One broker-clock reading at `hhmm`, as the poll notes it."""
    now = at(day, hhmm)
    nxt = at(day + dt.timedelta(days=1), "09:30")
    r.gw._note_clock(BrokerClock(now, is_open, nxt, close or at(day, "16:00")))


def test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(TUE, "15:40"))
    r.market.cal = None
    r.gw.calendar = None
    assert r.gw._clock_close() is None and r.gw._close_at() is None  # no reading
    _read(r, "15:40", is_open=False)
    assert r.gw._clock_close() is None  # the market is shut: its next close is not acted on
    _read(r, "15:40", close=at(dt.date(2026, 12, 2), "16:00"))
    assert r.gw._clock_close() is None  # the next close is another day's
    _read(r, "15:40", close=at(TUE, "15:40"))
    assert r.gw._clock_close() is None  # a close that is not after the reading
    r.gw._note_clock(BrokerClock(at(dt.date(2026, 11, 30), "15:40"), True, at(TUE, "09:30"), at(TUE, "16:00")))
    assert r.gw._clock_close() is None  # a reading stamped another day
    _read(r, "15:40")
    assert r.gw._clock_close() == r.gw._close_at() == at(TUE, "16:00")
    _read(r, "15:41", close=at(TUE, "16:30"))
    assert r.gw._clock_close() == at(TUE, "16:00")  # of two, the earlier is kept
    _read(r, "15:42", close=at(TUE, "15:55"))
    assert r.gw._clock_close() == at(TUE, "15:55")
    _read(r, "15:43", is_open=False)
    assert r.gw._clock_close() == at(TUE, "15:55")  # a later reading does not take it back
    r.clock.t = at(TUE, "23:59")
    assert r.gw._clock_close() == at(TUE, "15:55")
    r.clock.t = at(dt.date(2026, 12, 2), "00:00")
    assert r.gw._clock_close() is None and r.gw._close_at() is None  # until the New York day changes


def test_pn2_a_clock_that_stops_answering_at_15_40_does_not_cancel_the_session_end_flatten(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(TUE, "10:30"))
    r.arm()
    r.entered()
    _without_a_calendar(r)
    r.clock.t = at(TUE, "15:40")
    r.quotes.set("ABC", "19.99", "20.01")
    r.clock.sleep(31)
    r.gw.poll()  # the last good reading: open, closes 16:00
    assert r.gw._clock_close() == at(TUE, "16:00")

    def down() -> BrokerClock:
        raise TransportError("timeout")

    r.b.clock = down  # type: ignore[method-assign]
    t = _only(r)
    while r.clock.t < at(TUE, "15:49"):  # eight minutes with no reading at all
        r.clock.sleep(10)
        r.quotes.set("ABC", "19.99", "20.01")
        r.gw.poll()
        assert t.state != "closed"
    r.clock.t = at(TUE, "15:50")
    r.quotes.set("ABC", "19.99", "20.01")
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "SESSION_END"  # the reading is ten minutes old: still acted on


def test_pn2_with_no_reading_of_an_open_market_nothing_is_flattened_on_the_clock(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    _without_a_calendar(r)
    r.gw._clock_open = r.gw._clock_seen = None
    r.b.clock_reply = (False, at(dt.date(2026, 12, 2), "09:30"), at(dt.date(2026, 12, 2), "16:00"))  # shut
    r.clock.t = at(TUE, "15:55")
    r.quotes.set("ABC", "19.99", "20.01")
    r.gw.poll()
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._clock is not None and not r.gw._clock.is_open and r.gw._close_at() is None
    assert _only(r).state != "closed" and "CALENDAR_MISSING_TRADE_OPEN" in r.pages  # paged, as before


def test_pn2_a_calendar_with_today_s_session_is_never_replaced_by_the_clock_and_a_calendar_that_answers_ends_it(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(TUE, "15:40"))
    r.market.cal = None
    r.gw.calendar = None
    _read(r, "15:40", close=at(TUE, "15:58"))
    assert r.gw._close_at() == at(TUE, "15:58") and r.gw._session() is None
    r.market.cal = calendar()  # a calendar answers
    r.clock.sleep(CALENDAR_RETRY_NONE_S)
    r.gw.poll()
    s = r.gw._session()
    assert s is not None and s.close == at(TUE, "16:00")
    assert r.gw._close_at() == at(TUE, "15:58")  # with a session, the earlier of the two closes (P-CAL)
    plain = Rig(tmp_path / "plain", now=at(TUE, "15:40"))
    plain.gw.poll()
    assert plain.gw._close_at() == at(TUE, "16:00") and plain.gw._clock_close() == at(TUE, "16:00")
    plain.gw._clock_seen, plain.gw._clock_open = None, (TUE, at(TUE, "16:30"))
    assert plain.gw._close_at() == at(TUE, "16:00")  # the kept close is read only when the calendar has no session
