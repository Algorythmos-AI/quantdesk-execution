"""P-CAL: the calendar the gateway holds, checked against the broker clock and kept current.

1. an empty calendar answer is a failed read; a calendar with no session today is contradicted by a broker clock
   that shows one, and then entries are refused and the owner is paged;
2. a trade open with no calendar that answers for today is paged once a day while it lasts;
3. a held option expiring after the calendar's last day does not stop the poll at the do-not-exercise sweep;
4. the calendar is fetched again once each New York day, and a failed daily fetch keeps the held one.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.rig import OCC, Rig, calendar
from quantdesk_execution import jobs
from quantdesk_execution.broker.alpaca import CALENDAR_TIMEOUT, TIMEOUT
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.gateway import CALENDAR_RETRY_KEPT_S, CALENDAR_RETRY_NONE_S
from quantdesk_execution.runtime import BrokerMarket
from quantdesk_execution.types import AssetClass, BrokerClock

KEY = SecretStr("k")
TUE = dt.date(2026, 12, 1)  # a session, 09:30 to 16:00
XMAS = dt.date(2026, 12, 25)  # a Friday with no session


def at(day: dt.date, hhmm: str) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, int(hhmm[:2]), int(hhmm[3:]), tzinfo=ET)


def without(day: dt.date, close: str | None = None) -> Calendar:
    """The rig's calendar with `day`'s row left out (the same coverage; `day` reads as a closed day), or, with
    `close`, with that day closing then."""
    full = calendar()
    rows, d = [], full.start
    while d <= full.end:
        s = full.session_for(d)
        if s is not None and (d != day or close is not None):
            shut = close if d == day and close is not None else s.close.strftime("%H:%M")
            rows.append({"date": d.isoformat(), "open": s.open.strftime("%H:%M"), "close": shut})
        d += dt.timedelta(days=1)
    return Calendar(rows, full.start, full.end)


# ---- 1: an empty answer, and the clock against a calendar with no session today -----------------------------------
@pytest.mark.parametrize("body", [[], {}])
def test_pcal1_an_empty_calendar_answer_is_a_failed_read(body: object) -> None:
    b = verified_adapter(
        KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=body))
    )
    with pytest.raises(TransportError, match="BAD_CALENDAR"):
        b.calendar(dt.date(2026, 11, 21), dt.date(2027, 1, 15))
    market = BrokerMarket(b, None, lambda: at(TUE, "10:30"))  # type: ignore[arg-type]
    assert market.calendar() is None  # no calendar, never an all-closed one


@pytest.mark.parametrize(
    ("day", "hhmm", "row_missing", "contradicted"),
    [
        (TUE, "08:00", True, True),  # before the open: the clock's next open is today
        (TUE, "10:30", True, True),  # in the session: the clock says open
        (TUE, "17:00", True, False),  # after the close the clock shows nothing of today: the same as a holiday
        (XMAS, "10:30", True, False),  # a holiday: the clock agrees, nothing is paged
        (TUE, "08:00", False, False),
        (TUE, "10:30", False, False),
        (TUE, "17:00", False, False),
    ],
)
def test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one(
    tmp_path: Path, day: dt.date, hhmm: str, row_missing: bool, contradicted: bool
) -> None:
    r = Rig(tmp_path, now=at(day, hhmm))
    if row_missing:
        r.market.cal = without(day)
    r.gw.poll()
    r.clock.sleep(2)
    r.gw.poll()
    assert r.gw._clock_contradicts() is contradicted
    assert r.gw._calendar_ok() is not contradicted
    assert ("CALENDAR_CONTRADICTS_CLOCK" in r.pages) is contradicted
    assert ("CALENDAR_CONTRADICTS_CLOCK" in r.gw._firing) is contradicted
    health = {c["name"]: c["code"] for c in r.gw.health_doc("t")["checks"]}["calendar"]
    assert health == ("CALENDAR_NOT_COVERED" if contradicted else None)
    if row_missing:
        assert r.gw._session() is None  # the clock never makes a session: no calendar is built from it


def test_pcal1_a_contradicted_calendar_refuses_entries_is_fetched_again_each_minute_and_clears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)  # Tuesday 10:30, in the session
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    r.arm()
    wrong = without(TUE)
    r.market.cal = wrong
    r.gw.calendar, r.gw._calendar_day = None, None  # as after a start: none is held, the calendar is fetched
    r.gw.poll()
    assert r.gw.calendar is wrong and r.gw._clock_contradicts()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "CALENDAR_NOT_COVERED" in res.codes and not r.b.placed
    assert r.gw._is_expiry(OCC) is True and r.gw._expires_today(OCC) is True  # unknown is the stricter answer
    calls: list[dt.datetime] = []
    real = r.gw.market.calendar

    def counted() -> Calendar | None:
        calls.append(r.clock())
        return real()

    monkeypatch.setattr(r.gw.market, "calendar", counted)
    start = r.clock()
    for _ in range(61):  # two minutes of polls
        r.clock.sleep(2)
        r.gw.poll()
    assert [(t - start).total_seconds() for t in calls] == [CALENDAR_RETRY_KEPT_S, 2 * CALENDAR_RETRY_KEPT_S]
    assert r.pages.count("CALENDAR_CONTRADICTS_CLOCK") == 1 and resolved == []
    assert "CALENDAR_REFETCH_FAILED" not in r.pages  # the fetches themselves succeeded
    r.market.cal = calendar()
    r.clock.sleep(CALENDAR_RETRY_KEPT_S)
    r.gw.poll()
    r.gw.poll()
    assert r.gw._calendar_ok() and "CALENDAR_CONTRADICTS_CLOCK" in resolved
    assert r.submit(r.intent(symbol="XYZ")).codes != res.codes


def test_pcal1_a_clock_read_on_another_day_contradicts_nothing(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(XMAS, "10:30"))
    r.gw.poll()
    thursday = at(dt.date(2026, 12, 24), "10:30")
    r.gw._clock_seen = None
    r.gw._note_clock(BrokerClock(thursday, True, thursday, thursday))  # yesterday's read, the market open then
    assert r.gw._clock_seen is None and not r.gw._clock_contradicts() and r.gw._calendar_ok()
    r.gw._clock_seen = (dt.date(2026, 12, 24), thursday)  # what the clock showed yesterday is not about today
    assert r.gw._clock_today() is None and not r.gw._clock_contradicts() and r.gw._calendar_ok()


# ---- 2: a trade open and no calendar for today ---------------------------------------------------------------------
def test_pcal2_a_trade_open_with_no_calendar_for_today_is_paged_once_a_day_while_it_lasts(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    assert "CALENDAR_MISSING_TRADE_OPEN" not in r.pages
    r.market.cal = None
    r.restart()  # a new process in the session: its calendar fetch fails
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    r.gw.poll()
    assert r.gw.calendar is None and r.oms.active()
    assert r.pages.count("CALENDAR_MISSING_TRADE_OPEN") == 1  # at the first poll after the start
    for _ in range(5):
        r.clock.sleep(2)
        r.gw.poll()
    assert r.pages.count("CALENDAR_MISSING_TRADE_OPEN") == 1 and resolved == []  # once, while it lasts
    assert "CALENDAR_MISSING_TRADE_OPEN" in r.gw._firing
    r.clock.t = at(dt.date(2026, 12, 2), "09:00")
    r.gw.poll()
    assert r.pages.count("CALENDAR_MISSING_TRADE_OPEN") == 2  # and again the next day
    r.market.cal = calendar()
    r.clock.sleep(60)
    r.gw.poll()
    r.gw.poll()
    assert r.gw._calendar_ok() and "CALENDAR_MISSING_TRADE_OPEN" in resolved
    assert not [p for p in r.pages if "ABC" in p or "20" in p.replace("2026", "")]  # no symbol, no price


def test_pcal2_no_calendar_with_no_trade_open_is_not_that_page(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.market.cal = None
    r.gw.poll()
    assert r.gw.calendar is None and "CALENDAR_MISSING_TRADE_OPEN" not in r.pages


def test_pcal2_a_trade_open_on_a_calendar_that_does_not_cover_today_is_paged_too(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.market.cal = None
    r.clock.t = dt.datetime(2027, 1, 4, 10, 30, tzinfo=ET)  # past the calendar's last day; the re-fetch fails
    r.gw.poll()
    assert r.gw.calendar is not None and not r.gw._calendar_ok()
    assert "CALENDAR_MISSING_TRADE_OPEN" in r.pages and "CALENDAR_REFETCH_FAILED" in r.pages


def _noting(ran: list[str], name: str, real: Callable[..., Any]) -> Callable[..., Any]:
    def call(*a: Any) -> Any:
        ran.append(name)
        return real(*a)

    return call


# ---- 3: the do-not-exercise sweep and an expiry after the calendar's last day -------------------------------------
FAR = "ABC270319C00020000"  # expires 2027-03-19; the rig's calendar ends 2026-12-31


def test_pcal3_a_held_option_expiring_after_the_calendar_ends_does_not_stop_the_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path, now=at(dt.date(2026, 12, 4), "14:55"))  # the sweep's time on a full day
    r.b.pos[FAR] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]  # expires today
    ran: list[str] = []
    for name in ("_reconcile", "_latches", "_resolve_cleared"):
        monkeypatch.setattr(r.gw, name, _noting(ran, name, getattr(r.gw, name)))
    r.gw.poll()  # the sweep reads both; nothing is raised
    assert ran == ["_reconcile", "_latches", "_resolve_cleared"]  # the rest of the poll ran
    assert r.b.dne == [OCC]  # today's contract is instructed; the far one does not expire today
    assert r.gw._dne_done == dt.date(2026, 12, 4)


def test_pcal3_an_expiry_the_calendar_cannot_place_is_today_unless_a_later_session_is_held(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    assert r.gw._expires_today(FAR) is False  # sessions after today are held: its last trading day is one of them
    assert r.gw._expires_today(OCC) is False and r.gw._expires_today("ABC261201C00020000") is True
    assert r.gw._expires_today("not-a-contract") is True
    assert r.gw._expires_today("ABC200117C00020000") is True  # before the calendar's first day: cannot be told
    last = Rig(tmp_path / "last", now=at(dt.date(2026, 12, 31), "10:30"))  # the calendar's last day
    last.gw.poll()
    assert last.gw._calendar_ok() and last.gw._expires_today(FAR) is True  # no later session is held
    none = Rig(tmp_path / "none")
    none.market.cal = None
    none.gw.poll()
    assert none.gw._expires_today(FAR) is True


# ---- 4: fetched again once each New York day ------------------------------------------------------------------------
def test_pcal4_the_calendar_is_fetched_again_once_each_new_york_day_and_a_failed_fetch_keeps_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    calls: list[dt.datetime] = []
    real = r.gw.market.calendar

    def counted() -> Calendar | None:
        calls.append(r.clock())
        return real()

    monkeypatch.setattr(r.gw.market, "calendar", counted)
    r.gw.poll()  # the start
    for _ in range(3):
        r.clock.sleep(3600)
        r.gw.poll()
    assert calls == [at(TUE, "10:30")]  # once on the day
    wed = dt.date(2026, 12, 2)
    r.clock.t = at(wed, "00:00")
    changed = without(wed, close="13:00")
    r.market.cal = r.b.sessions = changed  # an early close announced since yesterday's fetch
    r.gw.poll()
    r.clock.sleep(2)
    r.gw.poll()
    assert calls[1:] == [at(wed, "00:00")] and r.gw.calendar is changed  # the first poll of the day, before the open
    assert r.gw._session().close == at(wed, "13:00")
    thu = dt.date(2026, 12, 3)
    r.market.cal = None  # Thursday's fetch fails
    r.clock.t = at(thu, "08:00")
    r.gw.poll()
    r.clock.sleep(2)
    r.gw.poll()
    assert r.gw.calendar is changed and r.gw._calendar_ok()  # kept, and it answers for today
    assert r.pages.count("CALENDAR_REFETCH_FAILED") == 1 and "CALENDAR_REFETCH_FAILED" in r.gw._firing
    assert calls[2:] == [at(thu, "08:00")]  # not tried again on the next poll
    r.market.cal = calendar()
    r.clock.sleep(CALENDAR_RETRY_KEPT_S)
    r.gw.poll()
    r.gw.poll()
    assert len(calls) == 4 and r.gw.calendar is r.market.cal and resolved == ["CALENDAR_REFETCH_FAILED"]
    r.clock.sleep(3600)
    r.gw.poll()
    assert len(calls) == 4


# ---- 5: the expiry job reads the clock ----------------------------------------------------------------------------
FRI = dt.date(2026, 12, 4)  # OCC's expiry, a full session
SAT = dt.date(2026, 12, 5)


def test_pcal5_the_expiry_job_finds_a_session_the_calendar_lacks_and_fails_loudly_with_an_option_held(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(FRI, "14:55"))
    r.market.cal = without(FRI)  # the fetched calendar has no session today; the broker's clock shows one
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.FAILED
    assert r.b.calls.get("clock", 0) == 1 and r.gw._clock_today() == (FRI, at(FRI, "16:00"))
    assert "DNE_SWEEP_FAILED" in r.pages and "DNE_SWEEP_NO_CALENDAR" in r.pages and r.b.dne == []


def test_pcal5_the_expiry_job_times_itself_off_the_earlier_close_the_clock_shows(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(FRI, "11:55"))  # the calendar says 16:00: by it, the 11:55 run is too early
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.clock_reply = (True, at(dt.date(2026, 12, 7), "09:30"), at(FRI, "13:00"))  # a half day the calendar lacks
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.REFUSED and r.b.dne == [OCC]
    plain = Rig(tmp_path / "plain", now=at(FRI, "11:55"))
    plain.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    assert jobs.expiry_sweep(plain.gw, sleep=plain.clock.sleep) == jobs.OK and plain.b.dne == []  # not yet
    down = Rig(tmp_path / "down", now=at(FRI, "14:55"))
    down.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    real = down.b.clock

    def failing() -> BrokerClock:
        real()
        raise TransportError("timeout")

    down.b.clock = failing  # type: ignore[method-assign]
    assert jobs.expiry_sweep(down.gw, sleep=down.clock.sleep) == jobs.REFUSED and down.b.dne == [OCC]  # as before


def test_pcal5_a_calendar_with_no_session_today_is_not_believed_by_the_expiry_job_until_the_clock_is_read(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(FRI, "14:55"))
    r.market.cal = without(FRI)
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    real, fail = r.b.clock, [True]

    def clock() -> BrokerClock:
        if fail[0]:
            raise TransportError("timeout")
        return real()

    r.b.clock = clock  # type: ignore[method-assign]
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.FAILED  # never a quiet "nothing expires today"
    assert "DNE_SWEEP_FAILED" in r.pages and r.gw._clock_today() is None and r.b.dne == []
    late = Rig(tmp_path / "late", now=at(SAT, "14:55"))  # a day with no session, and a clock that says so
    late.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    assert jobs.expiry_sweep(late.gw, sleep=late.clock.sleep) == jobs.OK and "DNE_SWEEP_FAILED" not in late.pages
    back = Rig(tmp_path / "back", now=at(FRI, "14:55"))
    back.market.cal = without(FRI)
    back.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    n = [0]

    def second() -> BrokerClock:
        n[0] += 1
        if n[0] == 1:
            raise TransportError("timeout")
        return real_back()

    real_back = back.b.clock
    back.b.clock = second  # type: ignore[method-assign]
    assert jobs.expiry_sweep(back.gw, sleep=back.clock.sleep) == jobs.FAILED  # read at the retry: a session it lacks
    assert n[0] == 2 and back.gw._clock_today() == (FRI, at(FRI, "16:00")) and "DNE_SWEEP_NO_CALENDAR" in back.pages


# ---- 6: another close than the calendar's -------------------------------------------------------------------------
@pytest.mark.parametrize(("cal_close", "clock_close"), [("16:00", "13:00"), ("13:00", "16:00")])
def test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten(
    tmp_path: Path, cal_close: str, clock_close: str
) -> None:
    r = Rig(tmp_path)  # Tuesday 10:30
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.market.cal = without(TUE, close=cal_close)
    r.gw._calendar_day = None
    r.b.clock_reply = (True, at(dt.date(2026, 12, 2), "09:30"), at(TUE, clock_close))
    r.clock.sleep(31)
    r.gw.poll()
    r.gw.poll()
    assert r.gw._session().close == at(TUE, cal_close)  # the calendar's session is not rewritten
    assert r.gw._clock_contradicts() and not r.gw._calendar_ok() and r.gw._days_ok()
    assert r.gw._close_at() == r.gw.close_at() == at(TUE, "13:00")  # the earlier of the two
    assert r.pages.count("CALENDAR_CONTRADICTS_CLOCK") == 1
    r.quotes.set("XYZ", "19.99", "20.01")
    res = r.submit(r.intent(symbol="XYZ"))
    assert res.status == "refused" and "CALENDAR_NOT_COVERED" in res.codes  # never a reason to allow an entry
    assert r.gw._is_expiry(OCC) is False  # which days are sessions is still the calendar's to say
    r.clock.t = at(TUE, "12:49")
    r.gw.poll()
    assert t.state == "open"
    r.clock.t = at(TUE, "12:50")  # ten minutes before the earlier close
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "SESSION_END"


def test_pcal6_the_do_not_exercise_sweep_is_timed_off_the_earlier_close_and_names_only_today_s_contracts(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(FRI, "11:54"))
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.pos[FAR] = [1, Decimal("2.00"), AssetClass.OPTION]
    r.b.clock_reply = (True, at(dt.date(2026, 12, 7), "09:30"), at(FRI, "13:00"))
    r.gw.poll()
    assert r.b.dne == []
    r.clock.t = at(FRI, "11:55")  # 65 minutes before 13:00
    r.gw.poll()
    assert r.b.dne == [OCC] and "DNE_SENT" in r.pages


def test_pcal6_of_two_closes_shown_on_one_day_the_earlier_is_kept_and_a_close_not_today_is_none(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    now, wed = r.clock(), at(dt.date(2026, 12, 2), "09:30")
    r.gw._note_clock(BrokerClock(now, True, wed, at(TUE, "16:00")))
    r.gw._note_clock(BrokerClock(now, True, wed, at(TUE, "13:00")))
    r.gw._note_clock(BrokerClock(now, True, wed, at(TUE, "16:00")))
    assert r.gw._clock_today() == (TUE, at(TUE, "13:00"))
    r.gw._clock_seen = None
    r.gw._note_clock(BrokerClock(now, False, at(TUE, "09:30"), wed))  # an open today, no close told for today
    assert r.gw._clock_today() == (TUE, None) and not r.gw._clock_contradicts()
    r.gw._note_clock(BrokerClock(now, True, wed, now))  # a close that is not after the reading is not a close
    assert r.gw._clock_today() == (TUE, None)
    r.gw._clock_seen = None
    r.gw._note_clock(BrokerClock(now, False, wed, at(dt.date(2026, 12, 2), "16:00")))  # as on a holiday
    assert r.gw._clock_today() is None


# ---- 7: what the clock showed lasts the day -----------------------------------------------------------------------
def test_pcal7_a_contradiction_is_not_cleared_after_the_close_while_the_calendar_is_still_wrong(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)  # Tuesday 10:30
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    r.arm()
    r.entered()
    r.market.cal = without(TUE)
    r.gw.calendar, r.gw._calendar_day = None, None  # as after a start
    r.gw.poll()
    assert r.gw._clock_contradicts() and "CALENDAR_CONTRADICTS_CLOCK" in r.pages
    r.clock.t = at(TUE, "16:30")  # after the close the clock reads as on a holiday
    for _ in range(3):
        r.clock.sleep(31)
        r.gw.poll()
    assert r.gw._clock is not None and not r.gw._clock.is_open
    assert r.gw._clock_contradicts() and not r.gw._calendar_ok()
    assert {"CALENDAR_CONTRADICTS_CLOCK", "CALENDAR_MISSING_TRADE_OPEN"} <= r.gw._firing
    assert "CALENDAR_CONTRADICTS_CLOCK" not in resolved and "CALENDAR_MISSING_TRADE_OPEN" not in resolved
    r.clock.t = at(dt.date(2026, 12, 2), "00:01")  # the New York day ends: what the clock showed was about Tuesday
    r.market.cal = calendar()
    r.gw.poll()
    r.gw.poll()
    assert not r.gw._clock_contradicts() and "CALENDAR_CONTRADICTS_CLOCK" in resolved


# ---- 8: the calendar fetch never stands in front of the protective work -------------------------------------------
def test_pcal8_a_held_calendar_is_fetched_after_the_protective_work_and_a_first_one_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    ran: list[str] = []
    monkeypatch.setattr(r.gw.market, "calendar", _noting(ran, "calendar", r.gw.market.calendar))
    monkeypatch.setattr(r.gw.kill, "apply", _noting(ran, "kill", r.gw.kill.apply))
    for name in ("_view", "_session_rules", "_expiry_rules", "_dne_rules", "_calendar_conditions", "_reconcile"):
        monkeypatch.setattr(r.gw, name, _noting(ran, name, getattr(r.gw, name)))
    r.clock.t = at(dt.date(2026, 12, 2), "00:00")  # a new day: the held calendar is fetched again
    r.gw.poll()
    assert ran == [
        "_view", "kill", "_session_rules", "_expiry_rules", "_dne_rules", "calendar", "_calendar_conditions",
        "_reconcile",
    ]  # fmt: skip
    ran.clear()
    r.gw.calendar = None  # none held: nothing can be timed without one, so it comes first
    r.gw.poll()
    assert ran[:2] == ["calendar", "_view"] and ran.count("calendar") == 1


def test_pcal8_the_calendar_read_has_three_seconds_in_all_and_other_reads_keep_their_own() -> None:
    seen: dict[str, dict[str, float | None]] = {}

    def h(req: httpx.Request) -> httpx.Response:
        seen[req.url.path] = dict(req.extensions["timeout"])
        if req.url.path == "/v2/calendar":
            return httpx.Response(200, json=[{"date": "2026-12-01", "open": "09:30", "close": "16:00"}])
        return httpx.Response(200, json=[])

    b = verified_adapter(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(h))
    b.calendar(TUE, TUE)
    b.positions()
    cal, other = seen["/v2/calendar"], seen["/v2/positions"]
    assert (cal["connect"], cal["read"]) == (1.0, 2.0) == (CALENDAR_TIMEOUT.connect, CALENDAR_TIMEOUT.read)
    assert (other["connect"], other["read"]) == (3.05, 10.0) == (TIMEOUT.connect, TIMEOUT.read)


# ---- 9: one answer for an expiry after the calendar's last day ----------------------------------------------------
def test_pcal9_the_expiry_rules_and_the_sweep_give_one_answer_when_the_only_later_session_is_the_last_day(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(dt.date(2026, 12, 30), "10:30"))  # the only session after today is the calendar's last day
    r.gw.poll()
    assert r.gw.calendar is not None and r.gw.calendar.end == dt.date(2026, 12, 31)
    assert r.gw._is_expiry(FAR) is False and r.gw._expires_today(FAR) is False
    last = Rig(tmp_path / "last", now=at(dt.date(2026, 12, 31), "10:30"))
    last.gw.poll()
    assert last.gw._is_expiry(FAR) is True and last.gw._expires_today(FAR) is True  # no later session is held
    for contract in (OCC, "ABC261230C00020000", "not-a-contract", "ABC200117C00020000"):
        assert r.gw._is_expiry(contract) is r.gw._expires_today(contract)


# ---- 10: no calendar since the start ------------------------------------------------------------------------------
def test_pcal10_no_calendar_since_the_start_is_paged_at_the_first_failed_fetch_and_resolved_by_a_good_one(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    r.market.cal = None
    r.gw.poll()  # the first poll after a start, and its fetch fails
    assert r.gw.calendar is None and r.pages.count("CALENDAR_UNAVAILABLE") == 1
    assert "CALENDAR_UNAVAILABLE" in r.gw._firing and "CALENDAR_REFETCH_FAILED" not in r.pages
    for _ in range(4):
        r.clock.sleep(2)
        r.gw.poll()
    assert r.pages.count("CALENDAR_UNAVAILABLE") == 1 and resolved == []  # one page while it lasts
    r.market.cal = calendar()
    r.clock.sleep(CALENDAR_RETRY_NONE_S)
    r.gw.poll()
    r.gw.poll()
    assert r.gw._calendar_ok() and resolved == ["CALENDAR_UNAVAILABLE"]
    held = Rig(tmp_path / "held")
    held.gw.poll()
    assert "CALENDAR_UNAVAILABLE" not in held.pages


def test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(TUE, "15:35"))
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    real, tries = r.b.clock, [0]

    def down() -> BrokerClock:
        tries[0] += 1
        raise TransportError("timeout")

    r.b.clock = down  # type: ignore[method-assign]
    polls = 0
    while r.clock.t < at(TUE, "15:49"):  # fourteen minutes of polls with /v2/clock failing
        r.clock.sleep(2)
        r.gw.poll()
        polls += 1
        assert r.gw.view_fresh() and "BROKER_VIEW_STALE" not in r.pages and t.state == "open"
    assert polls > 400 and tries[0] <= polls // 14  # tried again every 30 s, not at every poll
    assert r.pages.count("BROKER_CLOCK_UNREADABLE") == 1 and resolved == []
    account = r.b.account

    def no_account() -> Any:
        raise TransportError("timeout")

    r.b.account = no_account  # type: ignore[method-assign]
    r.clock.sleep(2)
    r.gw.poll()  # a poll whose account read fails too: the clock is still down, and is not called cleared
    r.b.account = account  # type: ignore[method-assign]
    r.clock.sleep(2)
    r.gw.poll()
    assert "BROKER_CLOCK_UNREADABLE" not in resolved
    r.clock.t = at(TUE, "15:50")
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "SESSION_END"  # ten minutes before the close, as on any day
    r.b.clock = real  # type: ignore[method-assign]
    r.clock.sleep(31)
    r.gw.poll()
    r.gw.poll()
    assert "BROKER_CLOCK_UNREADABLE" in resolved


# ---- 12: no entry without a fresh reading of the broker clock ------------------------------------------------------
def _down() -> BrokerClock:
    raise TransportError("timeout")


def test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go(tmp_path: Path) -> None:
    r = Rig(tmp_path)  # Tuesday 10:30
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    real = r.b.clock
    r.b.clock = _down  # type: ignore[method-assign]
    r.quotes.set("XYZ", "19.99", "20.01")
    for n in range(300):  # ten minutes of good views with /v2/clock failing
        r.clock.sleep(2)
        r.gw.poll()
        if n in (15, 150, 299):  # from the first failed read on, not only once the last good one is old
            r.quotes.set("XYZ", "19.99", "20.01")
            res = r.submit(r.intent(symbol="XYZ"))
            assert res.status == "refused" and res.codes == ["BROKER_CLOCK_STALE"], (n, res.codes)
    assert r.gw.view_fresh() and r.gw.armed() and t.state == "open"  # nothing else is given up: no disarm
    r.clock.t = at(TUE, "15:50")
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "SESSION_END"  # the session-end flatten is not an entry
    r.b.clock = real  # type: ignore[method-assign]
    r.clock.t = at(TUE, "15:51")
    r.gw.poll()
    r.quotes.set("XYZ", "19.99", "20.01")
    assert "BROKER_CLOCK_STALE" not in r.submit(r.intent(symbol="XYZ")).codes  # one good read ends it


@pytest.mark.parametrize(("age", "stale"), [(88, False), (90, False), (92, True)])
def test_pcal12_the_last_good_reading_of_the_broker_clock_is_good_for_ninety_seconds(
    tmp_path: Path, age: int, stale: bool
) -> None:
    """The clock is read with the view, so only a view that cannot be read leaves a good reading to grow old: the
    entry is refused for the view already, and for the clock too once its reading is past ninety seconds."""
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()  # the clock is read at this poll
    read_at = r.clock.t

    def no_account() -> Any:
        raise TransportError("timeout")

    r.b.account = no_account  # type: ignore[method-assign]
    while (r.clock.t - read_at).total_seconds() < age:
        r.clock.sleep(2)
        r.gw.poll()
    assert not r.gw._clock_failed  # no read of the clock failed: none was made
    r.quotes.set("XYZ", "19.99", "20.01")
    res = r.submit(r.intent(symbol="XYZ"))
    assert res.status == "refused" and ("BROKER_CLOCK_STALE" in res.codes) is stale, res.codes


def test_pcal12_with_no_reading_of_the_broker_clock_since_the_start_no_entry_is_accepted(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.b.clock = _down  # type: ignore[method-assign]
    r.arm()
    for _ in range(5):
        r.clock.sleep(2)
        r.gw.poll()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "BROKER_CLOCK_STALE" in res.codes


# ---- 12 (re-review): the ages run on this host's monotonic clock, not on its wall clock -----------------------------
BACK = dt.timedelta(minutes=10)


def _apart(r: Rig) -> Callable[[float], None]:
    """Give the gateway a monotonic clock of its own, apart from the wall clock; returns the step that moves both."""
    mono = [r.clock().timestamp()]
    r.gw.monotonic = lambda: mono[0]

    def tick(s: float) -> None:
        mono[0] += s
        if s > 0:
            r.clock.sleep(s)

    return tick


def _wall_set_back(r: Rig) -> None:
    """This host's wall clock is set back ten minutes mid-session; the broker's clock is as right as it was."""
    r.clock.t -= BACK
    r.b.clock_skew = -BACK


def _no_account() -> Any:
    raise TransportError("timeout")


def test_pcal12_after_this_host_s_wall_clock_is_set_back_the_broker_clock_is_read_again_within_thirty_seconds(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.gw.poll()
    reads = r.b.calls["clock"]
    _wall_set_back(r)
    for _ in range(14):
        tick(2)
        r.gw.poll()
    assert r.b.calls["clock"] == reads  # 28 s on: not yet
    tick(2)
    r.gw.poll()
    assert r.b.calls["clock"] == reads + 1  # thirty seconds really passed: read, not ten minutes on


def test_pcal12_a_wall_clock_set_back_is_met_by_the_skew_check_at_the_next_read_and_no_entry_is_accepted(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.gw.poll()
    _wall_set_back(r)
    for _ in range(15):
        tick(2)
        r.gw.poll()
    assert "CLOCK_SKEW" in r.gw.disarmed and not r.gw.armed()
    r.quotes.set("XYZ", "19.99", "20.01")
    assert r.submit(r.intent(symbol="XYZ")).status == "refused"


@pytest.mark.parametrize(("age", "stale"), [(88, False), (90, False), (92, True)])
def test_pcal12_a_reading_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says(
    tmp_path: Path, age: int, stale: bool
) -> None:
    """The wall clock is set back and no view can be read, so the clock is not read again either: the last good
    reading is stale once ninety seconds have really passed, not ten minutes and ninety seconds on."""
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.gw.poll()
    r.b.account = _no_account  # type: ignore[method-assign]
    _wall_set_back(r)
    for _ in range(age // 2):
        tick(2)
        r.gw.poll()
    assert not r.gw._clock_failed and r.gw._clock_fresh() is not stale
    r.quotes.set("XYZ", "19.99", "20.01")
    res = r.submit(r.intent(symbol="XYZ"))
    assert res.status == "refused" and ("BROKER_CLOCK_STALE" in res.codes) is stale, res.codes
    assert ("BROKER_CLOCK_STALE" in r.gw.engine_state("gap_hunter")["entries_off_codes"]) is stale


def test_pcal12_an_age_that_reads_as_negative_is_stale_and_the_broker_clock_is_read_at_the_next_poll(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.gw.poll()
    assert r.gw._clock_fresh() and r.gw.view_fresh() and r.gw._snapshot_usable()
    reads = r.b.calls["clock"]
    tick(-5)  # the stamps now read as five seconds ahead
    assert not r.gw._clock_fresh() and not r.gw.view_fresh() and not r.gw._snapshot_usable()
    r.gw.poll()
    assert r.b.calls["clock"] == reads + 1  # due, though thirty seconds have not passed
    assert r.gw._clock_fresh() and r.gw.view_fresh() and r.gw._snapshot_usable()


@pytest.mark.parametrize(
    ("age", "fresh", "usable"), [(10, True, True), (12, False, True), (30, False, True), (32, False, False)]
)
def test_pcal12_the_view_of_the_account_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says(
    tmp_path: Path, age: int, fresh: bool, usable: bool
) -> None:
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.gw.poll()
    seen = r.gw.last_view
    r.b.account = _no_account  # type: ignore[method-assign]
    _wall_set_back(r)
    for _ in range(age // 2):
        tick(2)
        r.gw.poll()
    assert r.gw.last_view == seen  # the time shown for the view is still the wall clock's
    assert r.gw.view_fresh() is fresh and r.gw._snapshot_usable() is usable
    r.quotes.set("XYZ", "19.99", "20.01")
    res = r.submit(r.intent(symbol="XYZ"))
    assert res.status == "refused" and ("BROKER_VIEW_STALE" in res.codes or "BROKER_UNREADABLE" in res.codes)


# ---- 13: the broker says the market is shut inside a session the calendar holds -------------------------------------
def test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(TUE, "11:00"))
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.b.sessions = without(TUE, "13:00")  # the market shut at 13:00; the held calendar says 16:00
    r.restart()  # nothing the clock showed before 13:00 is remembered
    r.clock.t = at(TUE, "13:30")
    r.gw.poll()
    t = next(iter(r.gw.oms.trades.values()))
    assert r.gw._session().close == at(TUE, "16:00")  # the calendar's session is not rewritten
    assert r.gw._clock_contradicts() and not r.gw._calendar_ok() and r.gw._days_ok()
    # one reading that finds the market shut refuses entries and moves no close: nothing is sold on it
    assert r.gw._close_at() == at(TUE, "16:00") and t.state == "open"
    r.quotes.set("XYZ", "19.99", "20.01")
    assert "CALENDAR_NOT_COVERED" in r.submit(r.intent(symbol="XYZ")).codes
    r.clock.sleep(31)  # the next reading of the clock, 30 s on, finds it shut too
    r.gw.poll()
    assert r.gw._close_at() == at(TUE, "13:30")  # no later than the first reading that found the market shut
    assert t.state == "closed" and t.exit_reason == "SESSION_END"
    assert r.pages.count("CALENDAR_CONTRADICTS_CLOCK") == 1
    r.quotes.set("XYZ", "19.99", "20.01")
    res = r.submit(r.intent(symbol="XYZ"))
    assert res.status == "refused" and "CALENDAR_NOT_COVERED" in res.codes
    r.market.cal = without(TUE, "13:00")  # a calendar with the real close is fetched within the minute
    r.clock.sleep(61)
    r.gw.poll()
    assert not r.gw._clock_contradicts() and r.gw._close_at() == at(TUE, "13:00")


@pytest.mark.parametrize(
    ("hhmm", "is_open", "contradicts"),
    [
        ("09:00", False, False),  # before the open the market is shut on any day
        ("09:30", True, False),
        ("09:30", False, True),  # the calendar's session has begun
        ("12:00", False, True),
        ("15:59", False, True),
        ("16:00", False, False),  # at the calendar's close and after it, shut is what the calendar says too
        ("16:05", False, False),
        ("12:00", True, False),
    ],
)
def test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session(
    tmp_path: Path, hhmm: str, is_open: bool, contradicts: bool
) -> None:
    r = Rig(tmp_path, now=at(TUE, hhmm))
    nxt = at(dt.date(2026, 12, 2), "09:30")
    shut = (
        False,
        at(TUE, "09:30") if hhmm < "09:30" else nxt,
        at(TUE, "16:00") if hhmm < "09:30" else nxt + dt.timedelta(hours=6),
    )
    r.b.clock_reply = (True, nxt, at(TUE, "16:00")) if is_open else shut
    r.gw.poll()
    assert r.gw._clock_contradicts() is contradicts
    assert r.gw._close_at() == at(TUE, "16:00")  # one reading moves no close
    assert ("CALENDAR_CONTRADICTS_CLOCK" in r.pages) is contradicts
    r.clock.sleep(31)
    r.gw.poll()  # a second reading, 30 s on, says the same
    assert r.gw._clock_contradicts() is contradicts
    assert r.gw._close_at() == (at(TUE, hhmm) if contradicts else at(TUE, "16:00"))
    if contradicts:  # a later reading of an open market takes it back: it is the latest reading that counts
        r.b.clock_reply = (True, nxt, at(TUE, "16:00"))
        r.clock.sleep(31)
        r.gw.poll()
        assert not r.gw._clock_contradicts() and r.gw._close_at() == at(TUE, "16:00")


def test_pcal13_a_clock_down_from_before_the_open_until_after_an_unknown_early_close(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(TUE, "09:00"))
    r.b.sessions = without(TUE, "13:00")  # the calendar held says 16:00
    real = r.b.clock
    r.b.clock = _down  # type: ignore[method-assign]
    r.arm()
    for hhmm in ("09:31", "11:00", "12:59", "13:05"):
        r.clock.t = at(TUE, hhmm)
        r.gw.poll()
        r.quotes.set("ABC", "19.99", "20.01")
        res = r.submit(r.intent())
        assert res.status == "refused" and "BROKER_CLOCK_STALE" in res.codes, hhmm  # no reading: no entry
        assert r.gw._close_at() == at(TUE, "16:00")  # and nothing but the calendar to time a flatten by
    r.b.clock = real  # type: ignore[method-assign]
    r.clock.t = at(TUE, "13:10")
    r.gw.poll()
    assert r.gw._clock_contradicts() and r.gw._close_at() == at(TUE, "16:00")
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "CALENDAR_NOT_COVERED" in res.codes and "BROKER_CLOCK_STALE" not in res.codes
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._close_at() == at(TUE, "13:10")  # confirmed by the next reading: the first one's time stands


NXT = at(dt.date(2026, 12, 2), "09:30")
SHUT = (False, NXT, NXT + dt.timedelta(hours=6, minutes=30))
OPEN = (True, NXT, at(TUE, "16:00"))


def test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, now=at(TUE, "10:30"))
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.b.clock_reply = SHUT  # one wrong or lagging answer
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._clock_contradicts() and r.gw._close_at() == at(TUE, "16:00")
    assert t.state == "open" and t.held == 10 and r.gw._dne_done is None
    r.quotes.set("XYZ", "19.99", "20.01")
    res = r.submit(r.intent(symbol="XYZ"))
    assert res.status == "refused" and "CALENDAR_NOT_COVERED" in res.codes
    for _ in range(14):  # polls inside the same 30 s read no clock: the one reading does not confirm itself
        r.clock.sleep(2)
        r.gw.poll()
    assert r.gw._close_at() == at(TUE, "16:00") and t.state == "open"
    r.b.clock_reply = OPEN
    r.clock.sleep(3)
    r.gw.poll()
    assert not r.gw._clock_contradicts() and r.gw._calendar_ok() and r.gw._close_at() == at(TUE, "16:00")
    assert t.state == "open" and t.held == 10 and r.gw._dne_done is None
    assert "CALENDAR_NOT_COVERED" not in r.submit(r.intent(symbol="XYZ")).codes
    r.b.clock_reply = SHUT  # and a shut reading after an open one starts again from one
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._close_at() == at(TUE, "16:00") and t.state == "open"


def test_pcal13_two_shut_readings_thirty_seconds_apart_flatten(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(TUE, "10:30"))
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.b.clock_reply = SHUT
    r.clock.sleep(31)
    r.gw.poll()
    first = r.clock.t
    assert t.state == "open"
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._close_at() == first and t.state == "closed" and t.exit_reason == "SESSION_END"


@pytest.mark.parametrize(
    ("host_s", "stamp_s", "confirmed"),
    [(30, 30, True), (29, 29, False), (30, 0, False), (31, 2, False), (2, 31, False)],
)
def test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock(
    tmp_path: Path, host_s: int, stamp_s: int, confirmed: bool
) -> None:
    r = Rig(tmp_path, now=at(TUE, "10:30"))
    r.gw.poll()
    t0 = r.clock.t
    r.gw._note_clock(BrokerClock(t0, *SHUT))
    r.clock.sleep(host_s)
    r.gw._note_clock(BrokerClock(t0 + dt.timedelta(seconds=stamp_s), *SHUT))  # stamp_s 0: the same answer again
    assert r.gw._close_at() == (t0 if confirmed else at(TUE, "16:00"))
    r.clock.sleep(max(10, 30 - host_s))
    r.gw._note_clock(BrokerClock(r.clock.t, *SHUT))  # a distinct reading, thirty seconds or more after the FIRST
    assert r.gw._close_at() == t0


def test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading(
    tmp_path: Path,
) -> None:
    fri = dt.date(2026, 12, 4)  # OCC expires this day
    r = Rig(tmp_path, now=at(fri, "10:30"))
    shut = (False, at(dt.date(2026, 12, 7), "09:30"), at(dt.date(2026, 12, 7), "16:00"))
    r.b.clock_reply = shut
    for _ in range(2):
        r.clock.sleep(31)
        r.gw.poll()
    capped = r.gw._close_at()
    assert capped is not None and capped < at(fri, "10:32")
    assert r.gw._dne_done == fri and r.b.dne == []  # the sweep ran off the capped close: nothing was held then
    r.b.clock_reply = (True, at(dt.date(2026, 12, 7), "09:30"), at(fri, "16:00"))
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._close_at() == at(fri, "16:00") and r.gw._dne_done is None  # open again: the day's sweep is still due
    r.b.pos[OCC] = [1, Decimal("0.80"), AssetClass.OPTION]  # a contract expiring today, bought after that
    r.clock.t = at(fri, "14:56")
    r.gw.poll()
    assert r.b.dne == [OCC] and r.gw._dne_done == fri and r.gw._dne_capped is None
    r.b.clock_reply = shut  # a sweep done at its own time stays done whatever the clock says later
    for _ in range(2):
        r.clock.sleep(31)
        r.gw.poll()
    r.b.clock_reply = (True, at(dt.date(2026, 12, 7), "09:30"), at(fri, "16:00"))
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._dne_done == fri and r.b.dne == [OCC]


def test_pcal13_a_jump_of_this_host_s_clock_with_broker_stamps_close_together_confirms_nothing(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(TUE, "10:30"))
    r.gw.poll()
    t0 = r.clock.t
    r.gw._note_clock(BrokerClock(t0, *SHUT))
    r.clock.sleep(31)  # this host's clock jumps; the broker's two answers are 2 s apart
    r.gw._note_clock(BrokerClock(t0 + dt.timedelta(seconds=2), *SHUT))
    assert r.gw._close_at() == at(TUE, "16:00") and r.gw._shut_in_session(confirmed=True) is None
    r.gw._note_clock(BrokerClock(t0 + dt.timedelta(seconds=30), *SHUT))  # thirty seconds on by the broker's too
    assert r.gw._close_at() == t0


def test_pcal13_a_host_clock_that_steps_back_does_not_delay_the_confirmation(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(TUE, "10:30"))
    r.gw.poll()
    mono = [1000.0]
    r.gw.monotonic = lambda: mono[0]
    t0 = r.clock.t
    r.gw._note_clock(BrokerClock(t0, *SHUT))
    r.clock.t -= dt.timedelta(minutes=10)  # the host's wall clock is set back; thirty seconds really pass
    mono[0] += 30
    r.gw._note_clock(BrokerClock(t0 + dt.timedelta(seconds=30), *SHUT))
    assert r.gw._shut_in_session(confirmed=True) == t0  # confirmed now, not ten minutes on


def test_pcal13_a_sweep_opened_again_by_an_open_reading_has_its_whole_retry_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fri = dt.date(2026, 12, 4)  # OCC expires this day
    r = Rig(tmp_path, now=at(fri, "10:30"))
    r.b.clock_reply = (False, at(dt.date(2026, 12, 7), "09:30"), at(dt.date(2026, 12, 7), "16:00"))
    for _ in range(2):
        r.clock.sleep(31)
        r.gw.poll()
    assert r.gw._dne_done == fri and r.gw._dne_first is not None  # swept off the capped close, at 10:31
    r.b.clock_reply = (True, at(dt.date(2026, 12, 7), "09:30"), at(fri, "16:00"))
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw._dne_done is None and r.gw._dne_first is None
    r.b.pos[OCC] = [1, Decimal("0.80"), AssetClass.OPTION]
    real, fails = r.b.positions, [1]

    def positions() -> Any:
        if fails[0]:
            fails[0] -= 1
            raise TransportError("HTTP 429")
        return real()

    monkeypatch.setattr(r.b, "positions", positions)
    r.clock.t = at(fri, "14:56")
    r.gw._dne_rules()  # the first read fails: a failed try, with the retry window still ahead
    assert r.gw._dne_done is None and "DNE_SWEEP_FAILED" not in r.pages and r.b.dne == []
    r.clock.sleep(7)
    r.gw._dne_rules()
    assert r.b.dne == [OCC] and r.gw._dne_done == fri and "DNE_SWEEP_FAILED" not in r.pages


def test_pcal12_a_stale_broker_clock_is_among_the_codes_an_engine_and_the_health_document_show(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    assert "BROKER_CLOCK_STALE" not in r.gw.engine_state("gap_hunter")["entries_off_codes"]
    assert {c["name"]: c["code"] for c in r.gw.health_doc("v")["checks"]}["broker_clock"] is None
    r.b.clock = _down  # type: ignore[method-assign]
    r.clock.sleep(31)
    r.gw.poll()
    st = r.gw.engine_state("gap_hunter")
    assert st["entries_off_codes"] == sorted({*r.gw.entries_off, "BROKER_CLOCK_STALE"})
    health = r.gw.health_doc("v")
    assert {c["name"]: c["code"] for c in health["checks"]}["broker_clock"] == "BROKER_CLOCK_STALE"
    assert health["status"] == "degraded"


# ---- 14: a later fetch never makes today's calendar less strict ----------------------------------------------------
MON = dt.date(2026, 11, 30)


def _over_midnight(tmp_path: Path, held: Calendar, fetched: Calendar, sessions: Calendar | None = None) -> Rig:
    """Started on Monday with `held`; `fetched` is what the first poll of Tuesday gets."""
    r = Rig(tmp_path, now=at(MON, "15:00"))
    r.market.cal = held
    r.gw._calendar_day = None
    r.gw.poll()
    assert r.gw.calendar is held
    r.market.cal = fetched
    r.b.sessions = sessions or fetched
    r.clock.t = at(TUE, "09:00")
    r.gw.poll()
    assert r.gw.calendar is fetched
    return r


def test_pcal14_a_later_fetch_with_a_later_close_for_today_does_not_move_the_close(tmp_path: Path) -> None:
    r = _over_midnight(tmp_path, without(TUE, "13:00"), calendar())
    assert r.gw._session().close == r.gw._close_at() == at(TUE, "13:00")  # the earlier close stays for the day
    r.arm()
    r.clock.t = at(TUE, "13:10")
    r.gw.poll()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused"  # after the close first known: never accepted to be flattened at once
    r.clock.t = at(dt.date(2026, 12, 2), "10:30")
    r.gw.poll()
    assert r.gw._session().close == at(dt.date(2026, 12, 2), "16:00")  # kept for that day only


def test_pcal14_a_later_fetch_with_an_earlier_close_for_today_is_learned(tmp_path: Path) -> None:
    r = _over_midnight(tmp_path, calendar(), without(TUE, "13:00"))
    assert r.gw._session().close == r.gw._close_at() == at(TUE, "13:00") and r.gw._calendar_ok()


def test_pcal14_a_later_fetch_without_today_s_session_keeps_the_close_and_allows_no_entry(tmp_path: Path) -> None:
    r = _over_midnight(tmp_path, calendar(), without(TUE))
    r.arm()
    r.gw.poll()
    assert r.gw._close_at() == at(TUE, "16:00")  # a session once known is still flattened by its close
    assert not r.gw._calendar_ok()  # and the two calendars do not agree about today: no entry, a fetch each minute
    r.clock.t = at(TUE, "10:30")
    r.gw.poll()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "CALENDAR_NOT_COVERED" in res.codes


def test_pcal14_a_fetch_that_does_not_cover_today_never_replaces_a_calendar_that_does(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=at(MON, "15:00"))
    r.gw.poll()
    held = r.gw.calendar
    full = calendar()
    rows = [{"date": MON.isoformat(), "open": "09:30", "close": "16:00"}]
    r.market.cal = Calendar(rows, full.start, MON)  # ends on Monday
    r.clock.t = at(TUE, "09:00")
    r.gw.poll()
    assert r.gw.calendar is held and r.gw._calendar_ok()
    assert "CALENDAR_REFETCH_FAILED" in r.pages  # and it is tried again, as a failed fetch is


# ---- 15: the clock read cannot hold the poll for long ---------------------------------------------------------------
def test_pcal15_the_clock_read_has_the_calendar_s_three_seconds() -> None:
    seen: dict[str, dict[str, float | None]] = {}

    def h(req: httpx.Request) -> httpx.Response:
        seen[req.url.path] = dict(req.extensions["timeout"])
        ts = "2026-12-01T10:30:00-05:00"
        return httpx.Response(200, json={"timestamp": ts, "is_open": True, "next_open": ts, "next_close": ts})

    b = verified_adapter(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(h))
    b.clock()
    assert (seen["/v2/clock"]["connect"], seen["/v2/clock"]["read"]) == (1.0, 2.0)
