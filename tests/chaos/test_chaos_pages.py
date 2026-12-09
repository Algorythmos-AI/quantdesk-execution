"""Chaos: every failure ends in a safe state and in a page. The safe states are in test_chaos.py and the unit tests;
here each failure is held for many polls and its page is counted: one page while it lasts, not one a poll, and a
resolve when the failure ends, for the pages that are conditions."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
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
from quantdesk_execution.types import OrderRequest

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
    for _ in range(40):
        r.clock.sleep(30)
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
    r, _ = _rig(tmp_path)
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.local_budget_refusals = 6
    _polls(r, 6)
    assert [n[1] for n in t.notes].count("STOP_RATE_LIMITED") >= 3 and not r.b.resting_stops("ABC")
    assert r.pages.count("BROKER_RATE_LIMITED") == 1  # a page a trade, not a poll
    _polls(r, 3)
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and r.pages.count("BROKER_RATE_LIMITED") == 1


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


def test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    _, t = r.entered()
    r.lease_store.down = True
    _polls(r, 1)
    assert r.pages.count("LEASE_LOST") == 1  # at the first poll that could not renew it
    _polls(r, 60)
    assert r.pages.count("LEASE_LOST") == 1  # two minutes down: still one page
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
