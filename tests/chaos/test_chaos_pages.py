"""Chaos: every failure ends in a safe state and in a page. The safe states are in test_chaos.py and the unit tests;
here each failure is held for many polls and its page is counted: one page while it lasts, not one a poll, and a
resolve when the failure ends, for the pages that are conditions."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.rig import Rig
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.gateway import STREAM_DOWN_PAGE_S
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.runtime import BrokerMarket
from quantdesk_execution.types import AssetClass, OrderRequest

KEY = SecretStr("k")


class Crash(BaseException):
    """The process dies (kill -9): nothing after this point runs."""


def _rig(tmp_path: Path, *, arm: bool = True) -> tuple[Rig, list[str]]:
    r = Rig(tmp_path)
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    if arm:
        r.arm()
    return r, resolved


def _polls(r: Rig, n: int, every: float = 2.0) -> None:
    for _ in range(n):
        r.clock.sleep(every)
        r.beat()
        r.gw.poll()


# ---- a 429 storm ----------------------------------------------------------------------------------------------------
def test_chaos_pages_a_429_storm_on_the_stop_is_paged_once_an_episode_and_resolved_each_time(tmp_path: Path) -> None:
    """Three sends of a stop answered 429 (not placed, but the gateway cannot know that): while a send's outcome is
    not known ORDER_OUTCOME_UNKNOWN is paged, once however many polls it lasts, and resolved when it is learned."""
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.rate_limit_places = 3
    episodes, polls_unknown, was = 0, 0, False
    for _ in range(300):
        r.clock.sleep(2)  # a stop's outcome is settled within about 30 s (PROTECT_WINDOW): polled at the gateway's pace
        r.beat()
        r.gw.poll()
        now = "ORDER_OUTCOME_UNKNOWN" in r.gw._firing
        episodes += now and not was
        polls_unknown += now
        was = now
        if r.b.resting_stops("ABC") and not now:
            break
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and not t.protect_given_up
    assert episodes == 3 and polls_unknown > episodes  # each lasted more than one poll
    assert r.pages.count("ORDER_OUTCOME_UNKNOWN") == 3 and resolved.count("ORDER_OUTCOME_UNKNOWN") == 3
    assert r.pages.count("PROTECT_MISSING") == 1  # and the position found without its stop: a page a trade


def test_chaos_pages_a_stop_refused_by_the_local_budget_poll_after_poll_is_paged_once(tmp_path: Path) -> None:
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.local_budget_refusals = 6
    _polls(r, 6)
    assert [n[1] for n in t.notes].count("STOP_RATE_LIMITED") >= 3 and not r.b.resting_stops("ABC")
    assert r.pages.count("BROKER_RATE_LIMITED") == 1 and "BROKER_RATE_LIMITED" not in resolved  # not a page a poll
    _polls(r, 3)
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and r.pages.count("BROKER_RATE_LIMITED") == 1
    assert resolved.count("BROKER_RATE_LIMITED") == 1  # resolved once the stop rests


def test_chaos_pages_a_second_episode_of_rate_limited_stops_is_paged_again_and_each_is_resolved(tmp_path: Path) -> None:
    """The stop's send is refused for the rate limit, goes through, and later the same day is refused again: each
    episode is one page and one resolve."""
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    for episode in (1, 2):
        r.b.cancel(r.b.resting_stops("ABC")[0].id)
        r.b.local_budget_refusals = 4
        _polls(r, 3)
        assert not r.b.resting_stops("ABC") and r.pages.count("BROKER_RATE_LIMITED") == episode
        assert resolved.count("BROKER_RATE_LIMITED") == episode - 1
        _polls(r, 905)  # rested at the second of these, resolved at the fourth; the next is thirty minutes on
        assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and t.state == "open"
        assert r.pages.count("BROKER_RATE_LIMITED") == episode and resolved.count("BROKER_RATE_LIMITED") == episode


def test_chaos_pages_the_rate_limit_page_is_resolved_three_polls_after_the_stop_rests_or_the_trade_closes(
    tmp_path: Path,
) -> None:
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.local_budget_refusals = 1
    _polls(r, 1)
    assert r.pages.count("BROKER_RATE_LIMITED") == 1 and resolved == [] and not r.b.resting_stops("ABC")
    _polls(r, 1)
    assert r.b.resting_stops("ABC") and resolved == []  # rested: the first poll without it
    _polls(r, 1)
    assert resolved == []
    _polls(r, 1)
    assert resolved.count("BROKER_RATE_LIMITED") == 1  # the third
    _polls(r, 900)
    r.b.cancel(r.b.resting_stops("ABC")[0].id)
    r.b.local_budget_refusals = 10**6
    _polls(r, 2)
    assert r.pages.count("BROKER_RATE_LIMITED") == 2 and resolved.count("BROKER_RATE_LIMITED") == 1
    r.b.local_budget_refusals = 0
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(r.intent("exit", qty=10, limit=19.98, stop=None)).detail["flat"] is True
    _polls(r, 2)
    assert t.state == "closed" and resolved.count("BROKER_RATE_LIMITED") == 1
    _polls(r, 1)
    assert resolved.count("BROKER_RATE_LIMITED") == 2  # no open trade's stop is refused: three polls of that


def test_chaos_pages_rate_limited_stops_of_several_trades_at_once_are_one_page(tmp_path: Path) -> None:
    r, resolved = _rig(tmp_path)
    trades = [r.entered(symbol=s)[1] for s in ("ABC", "DEF", "GHI")]
    for t in trades:
        r.b.cancel(t.stop_broker_id)
    r.b.local_budget_refusals = 9
    _polls(r, 2)
    assert len(r.gw.oms.stop_rate_limited) == 3 and r.pages.count("BROKER_RATE_LIMITED") == 1
    _polls(r, 6)
    assert all(r.b.resting_stops(s) for s in ("ABC", "DEF", "GHI")) and not r.gw.oms.stop_rate_limited
    assert r.pages.count("BROKER_RATE_LIMITED") == 1 and resolved.count("BROKER_RATE_LIMITED") == 1


def test_chaos_pages_polls_that_cannot_send_the_stop_neither_resolve_nor_repeat_the_rate_limit_page(
    tmp_path: Path,
) -> None:
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.local_budget_refusals = 10**6
    _polls(r, 2)
    assert r.pages.count("BROKER_RATE_LIMITED") == 1
    r.b.fail_reads = 10**6
    _polls(r, 30)  # the broker's reads fail, then the view is too old: no stop is sent, and nothing has ended
    assert "BROKER_VIEW_STALE" in r.pages and r.pages.count("BROKER_RATE_LIMITED") == 1
    assert "BROKER_RATE_LIMITED" not in resolved
    assert not r.b.resting_stops("ABC")
    r.b.fail_reads = r.b.local_budget_refusals = 0
    _polls(r, 3)
    assert r.b.resting_stops("ABC") and resolved.count("BROKER_RATE_LIMITED") == 1


# ---- a send whose answer is lost ------------------------------------------------------------------------------------
def test_chaos_pages_a_send_whose_answer_is_lost_is_paged_once_while_unknown_and_resolved_when_found(
    tmp_path: Path,
) -> None:
    r, resolved = _rig(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 10_000, True
    doc = r.intent(ttl=600)
    assert r.submit(doc).codes == ["OUTCOME_UNKNOWN"] and r.pages == []  # nothing yet: the next poll looks for it
    _polls(r, 20)
    assert r.pages.count("ORDER_OUTCOME_UNKNOWN") == 1 and resolved == []  # forty seconds unknown: one page
    cid = r.trade(doc).entry_cid
    rec = r.b.rec(cid)
    rec.lag, rec.hidden = 0, False  # the broker shows it now
    _polls(r, 2)
    assert not r.outbox.unresolved() and resolved.count("ORDER_OUTCOME_UNKNOWN") == 1
    _polls(r, 5)
    assert r.pages.count("ORDER_OUTCOME_UNKNOWN") == 1


def test_chaos_pages_an_order_the_broker_answered_for_is_never_paged_as_unknown(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    r.submit(r.intent(ttl=600))  # working at the broker, acknowledged
    r.entered(symbol="DEF")
    _polls(r, 10)
    assert "ORDER_OUTCOME_UNKNOWN" not in r.pages


# ---- the trade stream down ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ever_up", [True, False])
def test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back(
    tmp_path: Path, ever_up: bool
) -> None:
    """The stream drops (or never connects: then nothing reports its state at all) with a position open. Polling
    goes on; at five minutes TRADE_STREAM_DOWN is paged, once, and it is resolved when the stream is up again."""
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    if ever_up:
        r.gw.on_stream_state(True)
        r.gw.poll()
        r.gw.on_stream_state(False)
    r.gw.poll()  # the first poll that finds it down
    _polls(r, int(STREAM_DOWN_PAGE_S) // 2 - 1)
    assert "TRADE_STREAM_DOWN" not in r.pages  # 298 s
    _polls(r, 1)
    assert r.pages.count("TRADE_STREAM_DOWN") == 1
    _polls(r, 60)
    assert r.pages.count("TRADE_STREAM_DOWN") == 1 and resolved == []  # seven minutes down: still one page
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new" and r.gw.armed()
    r.gw.on_stream_state(True)
    r.gw.poll()
    assert resolved == ["TRADE_STREAM_DOWN"]


def test_chaos_pages_a_stream_that_comes_back_inside_five_minutes_is_not_paged_and_the_count_starts_again(
    tmp_path: Path,
) -> None:
    r, resolved = _rig(tmp_path)
    r.gw.poll()
    _polls(r, 140)  # 280 s down
    r.gw.on_stream_state(True)
    r.gw.poll()
    r.gw.on_stream_state(False)
    _polls(r, 140)  # and 280 s down again
    assert "TRADE_STREAM_DOWN" not in r.pages and resolved == []


def test_chaos_pages_a_wall_clock_set_back_does_not_put_the_stream_page_off(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    mono = [r.clock().timestamp()]
    r.gw.monotonic = lambda: mono[0]
    r.gw.poll()
    r.clock.t -= dt.timedelta(minutes=10)
    r.b.clock_skew = -dt.timedelta(minutes=10)
    mono[0] += STREAM_DOWN_PAGE_S
    r.gw.poll()
    assert r.pages.count("TRADE_STREAM_DOWN") == 1


def test_chaos_pages_a_time_since_the_stream_went_down_that_reads_as_negative_is_paged(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    mono = [r.clock().timestamp()]
    r.gw.monotonic = lambda: mono[0]
    r.gw.poll()
    mono[0] -= 5
    r.gw.poll()
    assert r.pages.count("TRADE_STREAM_DOWN") == 1  # a time that cannot be told is not "under five minutes"


# ---- the calendar source cannot be reached --------------------------------------------------------------------------
def _calendar_source(r: Rig) -> list[bool]:
    """The gateway's calendar comes from the broker adapter over HTTP; while `up[0]` is False the connection fails."""
    up = [True]

    def h(req: httpx.Request) -> httpx.Response:
        if not up[0]:
            raise httpx.ConnectError("unreachable")
        d, rows = r.clock().date() - dt.timedelta(days=10), []
        for _ in range(56):
            if d.weekday() < 5:
                rows.append({"date": d.isoformat(), "open": "09:30", "close": "16:00"})
            d += dt.timedelta(days=1)
        return httpx.Response(200, json=rows)

    src = AlpacaBroker(
        KEY,
        KEY,
        Environment.LIVE,
        transport=httpx.MockTransport(h),
        sleep=lambda s: None,
        monotonic=lambda: r.clock().timestamp(),
    )
    r.gw.market = BrokerMarket(src, r.market, r.clock)  # type: ignore[arg-type]
    return up


def test_chaos_pages_a_calendar_source_unreachable_from_the_start_is_paged_once_and_resolved_when_reached(
    tmp_path: Path,
) -> None:
    r, resolved = _rig(tmp_path, arm=False)
    up = _calendar_source(r)
    up[0] = False
    r.gw.calendar = None  # as at a start: none held yet
    r.gw._calendar_day = None
    r.arm()
    _polls(r, 60)  # two minutes of tries
    assert r.gw.calendar is None and r.pages.count("CALENDAR_UNAVAILABLE") == 1 and resolved == []
    r.quotes.set("ABC", "19.99", "20.01")
    assert r.submit(r.intent()).status == "refused"  # no calendar, no entry
    up[0] = True
    _polls(r, 40)
    assert r.gw._calendar_ok() and "CALENDAR_UNAVAILABLE" in resolved and r.pages.count("CALENDAR_UNAVAILABLE") == 1


def test_chaos_pages_a_calendar_source_unreachable_at_the_daily_fetch_is_paged_once_and_resolved_when_reached(
    tmp_path: Path,
) -> None:
    r, resolved = _rig(tmp_path)
    up = _calendar_source(r)
    r.gw.poll()
    held = r.gw.calendar
    up[0] = False
    r.clock.sleep(86400)  # the next New York day: the daily fetch is due and the source cannot be reached
    _polls(r, 90, every=2.0)
    assert r.gw.calendar is held and r.pages.count("CALENDAR_REFETCH_FAILED") == 1 and resolved == []
    up[0] = True
    _polls(r, 40)
    assert "CALENDAR_REFETCH_FAILED" in resolved and r.pages.count("CALENDAR_REFETCH_FAILED") == 1


# ---- the arming source and the lease store --------------------------------------------------------------------------
def test_chaos_pages_an_arming_source_that_cannot_be_reached_is_paged_once_and_entries_are_off(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    _, t = r.entered()
    r.arm_down = True
    _polls(r, 30)
    assert r.pages.count("ARM_SOURCE_UNREACHABLE") == 1  # a minute unreachable: one page
    r.quotes.set("XYZ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).status == "refused"
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"  # the position keeps its stop


def test_chaos_pages_a_lease_lost_twice_in_a_day_is_paged_twice_and_resolved_each_time(tmp_path: Path) -> None:
    r, resolved = _rig(tmp_path)
    r.entered()
    for loss in (1, 2):
        r.lease_store.down = True
        _polls(r, 10)
        assert r.pages.count("LEASE_LOST") == loss and resolved.count("LEASE_LOST") == loss - 1
        r.lease_store.down = False
        _polls(r, 903)  # resolved at the third of these; the next loss is thirty minutes on
        assert r.gw.lease.ok() and r.pages.count("LEASE_LOST") == loss and resolved.count("LEASE_LOST") == loss


def test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop(tmp_path: Path) -> None:
    r, resolved = _rig(tmp_path)
    _, t = r.entered()
    r.lease_store.down = True
    _polls(r, 1)
    assert r.pages.count("LEASE_LOST") == 1  # at the first poll that could not renew it
    _polls(r, 60)
    assert r.pages.count("LEASE_LOST") == 1 and "LEASE_LOST" not in resolved  # two minutes down: still one page
    r.quotes.set("XYZ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).status == "refused"
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"


def test_chaos_pages_a_lease_store_down_with_a_position_open_and_no_arming_is_paged_too(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    _, t = r.entered()
    r.arm_record = None  # the owner disarmed through the api: no arming, the position still open
    r.gw.poll()
    assert r.gw.arming is None and r.pages.count("LEASE_LOST") == 0
    r.lease_store.down = True
    _polls(r, 60)
    assert r.pages.count("LEASE_LOST") == 1 and t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"


def test_chaos_pages_a_lease_store_down_with_no_arming_and_nothing_open_is_not_paged(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path, arm=False)
    r.lease_store.down = True
    _polls(r, 10)
    assert "LEASE_LOST" not in r.pages


# ---- clock skew at the edge -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("skew_s", "disarms"), [(2.0, False), (-2.0, False), (2.001, True), (-2.001, True), (5.0, True)]
)
def test_chaos_pages_clock_skew_of_two_seconds_is_let_be_and_just_over_disarms_with_one_page(
    tmp_path: Path, skew_s: float, disarms: bool
) -> None:
    r, _ = _rig(tmp_path)
    _, t = r.entered()
    r.b.clock_skew = dt.timedelta(seconds=skew_s)
    _polls(r, 5, every=31)  # five reads of the broker clock
    assert ("CLOCK_SKEW" in r.gw.disarmed) is disarms and r.gw.armed() is not disarms
    assert r.pages.count("DISARMED_CLOCK_SKEW") == (1 if disarms else 0)
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"


# ---- the process is killed, and starts again ------------------------------------------------------------------------
def test_chaos_pages_a_crash_between_the_outbox_write_and_the_send_is_paged_as_unknown_until_it_is_settled(
    tmp_path: Path,
) -> None:
    r, _ = _rig(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")

    def die(req: OrderRequest) -> None:
        raise Crash

    r.b.on_place.append(die)
    doc = r.intent(ttl=600)
    with pytest.raises(Crash):
        r.submit(doc)
    r.b.on_place.clear()
    r.restart()
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    leg = r.outbox.legs[r.trade(doc).entry_cid]
    seen: Callable[[], int] = lambda: r.pages.count("ORDER_OUTCOME_UNKNOWN")  # noqa: E731
    _polls(r, 1, every=30)
    assert leg.state is not S.ABSENT and seen() == 1
    _polls(r, 5, every=30)
    assert leg.state is S.ABSENT and seen() == 1 and resolved.count("ORDER_OUTCOME_UNKNOWN") == 1
    assert r.pages.count("RESTARTED_WITH_OPEN_TRADES") == 1  # the start found a trade in flight: paged, once


def test_chaos_pages_a_start_that_finds_a_position_open_is_paged_once_and_the_position_keeps_its_stop(
    tmp_path: Path,
) -> None:
    r, _ = _rig(tmp_path)
    _, t = r.entered()
    r.gw.poll()
    assert "RESTARTED_WITH_OPEN_TRADES" not in r.pages
    r.restart()
    assert "RESTARTED_WITH_OPEN_TRADES" not in r.pages  # at its first poll, not before
    _polls(r, 10)
    (t2,) = r.gw.oms.active()
    assert t2.trade_id == t.trade_id and r.b.orders[t2.stop_broker_id].status == "new"
    assert r.pages.count("RESTARTED_WITH_OPEN_TRADES") == 1


def test_chaos_pages_a_start_with_nothing_open_is_not_paged_as_a_restart_with_trades(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    r.gw.poll()
    r.restart()
    _polls(r, 5)
    assert "RESTARTED_WITH_OPEN_TRADES" not in r.pages


# ---- an armed restart ---------------------------------------------------------------------------------------------
def test_chaos_pages_an_armed_restart_with_nothing_open_restores_the_arming_with_no_page(tmp_path: Path) -> None:
    """The first poll after a start reads the arming before its first reconcile: the restore waits one poll, and
    nothing is paged for it."""
    r, _ = _rig(tmp_path)
    assert r.gw.armed()
    r.restart()
    r.beat()
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arm_refused == ["RECONCILE_UNCLEAN"] and r.pages == []
    _polls(r, 3)
    assert r.gw.armed() and r.gw.arm_refused == [] and r.pages == []


def test_chaos_pages_a_restored_arming_still_refused_at_the_second_poll_is_paged_once(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    r.b.pos["ZZZ"] = [5, Decimal(1), AssetClass.STOCK]  # a position no trade of the gateway explains
    r.restart()
    r.beat()
    r.gw.poll()
    assert "ARM_REFUSED" not in r.pages and r.gw.arm_refused == ["RECONCILE_UNCLEAN"]
    _polls(r, 1)
    assert r.pages.count("ARM_REFUSED") == 1 and not r.gw.armed()
    _polls(r, 5)
    assert r.pages.count("ARM_REFUSED") == 1 and not r.gw.armed()  # once, however long it lasts


def test_chaos_pages_a_restored_arming_refused_for_more_than_the_reconcile_is_paged_at_the_first_poll(
    tmp_path: Path,
) -> None:
    r, _ = _rig(tmp_path)
    r.restart()
    r.lease_store.down = True
    r.beat()
    r.gw.poll()
    assert r.pages.count("ARM_REFUSED") == 1 and len(r.gw.arm_refused) > 1


def test_chaos_pages_a_restart_whose_first_view_fails_pages_the_refusal_once_and_not_again_for_the_reconcile(
    tmp_path: Path,
) -> None:
    """The broker cannot be read at the first poll after a start: the restore is refused and paged for that. The
    poll that reads it again has not reconciled yet when it reads the arming: no second page, and the arming is
    back at the poll after."""
    r, _ = _rig(tmp_path)
    r.restart()
    r.b.fail_reads = 10**6
    r.beat()
    r.gw.poll()
    assert r.pages.count("ARM_REFUSED") == 1 and r.gw.arm_refused == ["ACCOUNT_UNREADABLE"]
    r.b.fail_reads = 0
    _polls(r, 1)
    assert r.pages.count("ARM_REFUSED") == 1 and r.gw.arm_refused == ["RECONCILE_UNCLEAN"]
    _polls(r, 2)
    assert r.gw.armed() and r.pages.count("ARM_REFUSED") == 1


# ---- a condition that comes and goes -------------------------------------------------------------------------------
def _signals(r: Rig) -> tuple[list[str], list[str]]:
    """What the gateway says was held back (a page not sent again) and what no longer applies."""
    held: list[str] = []
    lapsed: list[str] = []
    r.gw.held, r.gw.lapsed = held.append, lapsed.append
    return held, lapsed


def test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve(tmp_path: Path) -> None:
    """The renewal fails at every other poll for twenty polls: one LEASE_LOST page, and it is not resolved between
    (never three good polls in a row). Three good polls on it is resolved, once."""
    r, resolved = _rig(tmp_path)
    r.entered()
    for k in range(20):
        r.lease_store.down = k % 2 == 0
        _polls(r, 1)
    assert r.pages.count("LEASE_LOST") == 1 and resolved.count("LEASE_LOST") == 0
    r.lease_store.down = False
    _polls(r, 1)
    assert resolved.count("LEASE_LOST") == 0  # two good polls, with the one that ended the flapping
    r.lease_store.down = True
    _polls(r, 1)
    r.lease_store.down = False
    _polls(r, 2)
    assert resolved.count("LEASE_LOST") == 0  # two good polls after a bad one
    _polls(r, 1)
    assert r.pages.count("LEASE_LOST") == 1 and resolved.count("LEASE_LOST") == 1
    _polls(r, 5)
    assert resolved.count("LEASE_LOST") == 1


def test_chaos_pages_rate_limited_stops_that_come_and_go_every_other_poll_are_one_page(tmp_path: Path) -> None:
    r, resolved = _rig(tmp_path)
    r.entered()
    for _ in range(3):
        r.b.cancel(r.b.resting_stops("ABC")[0].id)
        r.b.local_budget_refusals = 1
        _polls(r, 2)  # refused at the first, rested at the second
        assert r.b.resting_stops("ABC") and r.pages.count("BROKER_RATE_LIMITED") == 1
        _polls(r, 1)
        assert resolved.count("BROKER_RATE_LIMITED") == 0  # two polls without it, not three
    _polls(r, 1)
    assert resolved.count("BROKER_RATE_LIMITED") == 1 and r.pages.count("BROKER_RATE_LIMITED") == 1


@pytest.mark.parametrize(("down_polls", "paged"), [(14, False), (15, True)])
def test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds(
    tmp_path: Path, down_polls: int, paged: bool
) -> None:
    """A loss resolved ten minutes ago: the next one is held back and said so once, and paged when it has lasted
    thirty seconds (polls two seconds apart: fifteen polls after its first). A page sent is resolved; a loss that
    ended unpaged is not."""
    r, resolved = _rig(tmp_path)
    held, _ = _signals(r)
    r.entered()
    r.lease_store.down = True
    _polls(r, 2)
    r.lease_store.down = False
    _polls(r, 3)
    assert r.pages.count("LEASE_LOST") == 1 and resolved.count("LEASE_LOST") == 1 and held == []
    r.clock.sleep(600)
    r.lease_store.down = True
    _polls(r, down_polls)
    assert held == ["LEASE_LOST"] and r.pages.count("LEASE_LOST") == 1
    _polls(r, 1)
    assert r.pages.count("LEASE_LOST") == (2 if paged else 1)
    r.lease_store.down = False
    _polls(r, 3)
    assert resolved.count("LEASE_LOST") == (2 if paged else 1) and held == ["LEASE_LOST"]


@pytest.mark.parametrize(("refused_polls", "paged"), [(30, False), (31, True)])
def test_chaos_pages_rate_limited_stops_back_within_thirty_minutes_are_paged_only_once_they_have_lasted_a_minute(
    tmp_path: Path, refused_polls: int, paged: bool
) -> None:
    """The rate limit's own time is sixty seconds, not the lease's thirty: refused again at polls two seconds
    apart, it is paged at the thirty-first (sixty seconds after the first) and not at the thirtieth."""
    r, resolved = _rig(tmp_path)
    held, _ = _signals(r)
    r.entered()
    r.b.cancel(r.b.resting_stops("ABC")[0].id)
    r.b.local_budget_refusals = 1
    _polls(r, 5)
    assert r.pages.count("BROKER_RATE_LIMITED") == 1 and resolved.count("BROKER_RATE_LIMITED") == 1
    r.b.cancel(r.b.resting_stops("ABC")[0].id)
    r.b.local_budget_refusals = 10**6
    _polls(r, refused_polls)
    assert held == ["BROKER_RATE_LIMITED"] and r.pages.count("BROKER_RATE_LIMITED") == (2 if paged else 1)


@pytest.mark.parametrize(("quiet", "at_once"), [(1790, False), (1800, True)])
def test_chaos_pages_a_lease_lost_thirty_minutes_after_the_last_was_resolved_is_paged_at_once(
    tmp_path: Path, quiet: int, at_once: bool
) -> None:
    r, resolved = _rig(tmp_path)
    held, _ = _signals(r)
    r.entered()
    r.lease_store.down = True
    _polls(r, 2)
    r.lease_store.down = False
    _polls(r, 3)
    assert resolved.count("LEASE_LOST") == 1
    r.clock.sleep(quiet - 2)
    r.lease_store.down = True
    _polls(r, 1)
    assert r.pages.count("LEASE_LOST") == (2 if at_once else 1) and (held == []) is at_once


def test_chaos_pages_a_condition_that_is_not_damped_is_resolved_at_the_first_poll_without_it(tmp_path: Path) -> None:
    """The lease and the rate limit wait three good polls; every other condition is resolved at once, as before."""
    r, resolved = _rig(tmp_path)
    r.entered()
    r.gw._condition("BROKER_VIEW_STALE")
    r.gw._resolve_cleared()  # the end of a poll that found it
    assert resolved == []
    r.gw._resolve_cleared()  # and of one that did not
    assert resolved == ["BROKER_VIEW_STALE"] and r.pages.count("BROKER_VIEW_STALE") == 1


# ---- a lost lease that stops mattering ------------------------------------------------------------------------------
def test_chaos_pages_a_lost_lease_is_not_called_cleared_when_the_arming_ends_with_nothing_open(tmp_path: Path) -> None:
    """Armed, nothing open, and the lease cannot be renewed: paged. The arming then ends while the store is still
    down: the page is not resolved as cleared; it is said to no longer apply, once."""
    r, resolved = _rig(tmp_path)
    _, lapsed = _signals(r)
    r.lease_store.down = True
    _polls(r, 5)
    assert r.pages.count("LEASE_LOST") == 1 and resolved == [] and lapsed == []
    r.arm_record = None
    _polls(r, 5)
    assert r.gw.arming is None and "LEASE_LOST" not in resolved and lapsed == ["LEASE_LOST"]
    r.lease_store.down = False
    _polls(r, 5)
    assert "LEASE_LOST" not in resolved and lapsed == ["LEASE_LOST"]


def test_chaos_pages_a_lost_lease_stays_paged_when_the_arming_ends_with_a_trade_open(tmp_path: Path) -> None:
    r, resolved = _rig(tmp_path)
    _, lapsed = _signals(r)
    _, t = r.entered()
    r.lease_store.down = True
    _polls(r, 5)
    r.arm_record = None
    _polls(r, 5)
    assert r.gw.arming is None and t.state == "open"
    assert r.pages.count("LEASE_LOST") == 1 and "LEASE_LOST" not in resolved and lapsed == []
    r.lease_store.down = False
    _polls(r, 2)
    assert "LEASE_LOST" not in resolved
    _polls(r, 1)
    assert resolved.count("LEASE_LOST") == 1 and lapsed == []  # the renewal went through: cleared


def test_chaos_pages_a_lost_lease_is_cleared_by_a_renewal_after_the_arming_ended(tmp_path: Path) -> None:
    """The arming ends at the same poll as the store comes back: the renewal is what ends the page, as cleared."""
    r, resolved = _rig(tmp_path)
    _, lapsed = _signals(r)
    r.lease_store.down = True
    _polls(r, 5)
    r.arm_record = None
    r.lease_store.down = False
    _polls(r, 3)
    assert r.gw.arming is None and resolved.count("LEASE_LOST") == 1 and lapsed == []


def test_chaos_pages_the_end_of_a_page_reads_cleared_or_no_longer_applies() -> None:
    from quantdesk_execution.runtime import resolve_text

    assert resolve_text("LEASE_LOST") == "execution: lease_lost cleared"
    assert resolve_text("LEASE_LOST", lapsed=True) == "execution: lease_lost no longer applies"
