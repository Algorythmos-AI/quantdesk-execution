"""Audit M1-M7 (hosts, statuses, decimals and paging, calendar, PDT, redirects, the gap at the open)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import ConfigError, Environment, Host, base_url_for

from doubles.adapter import verified_adapter
from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import PAGE, AlpacaBroker, order_body
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.gateway import CALENDAR_RETRY_KEPT_S, CALENDAR_RETRY_NONE_S
from quantdesk_execution.outbox.machine import S, from_broker
from quantdesk_execution.runtime import BrokerMarket
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, StopLoss

ROOT = Path(__file__).resolve().parents[2]
KEY = SecretStr("k")


def broker(handler: Any) -> AlpacaBroker:
    return verified_adapter(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(handler), sleep=lambda s: None)


def _order(**kw: Any) -> dict[str, Any]:
    base = {
        "id": "o1",
        "client_order_id": "c1",
        "symbol": "ABC",
        "side": "buy",
        "qty": "1",
        "filled_qty": "0",
        "type": "limit",
        "limit_price": "20",
        "stop_price": None,
        "time_in_force": "day",
        "status": "new",
    }
    return {**base, **kw}


# ---- M1: no hard-coded hosts; live only --------------------------------------------------------------------------
def test_m1_no_paper_host_anywhere_in_source_or_docs() -> None:
    from check_no_paper_host import offenders

    assert offenders([ROOT / "src", ROOT / "docs", ROOT / "README.md"]) == []


def test_m1_the_adapter_and_stream_take_their_hosts_from_core_live_only() -> None:
    seen: list[str] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(f"{req.url.scheme}://{req.url.host}")
        return httpx.Response(
            200,
            json={
                "timestamp": "2026-12-01T15:00:00Z",
                "is_open": True,
                "next_open": "2026-12-02T14:30:00Z",
                "next_close": "2026-12-01T21:00:00Z",
            },
        )

    broker(h).clock()
    assert seen == [base_url_for(Environment.LIVE, Host.TRADING)]
    with pytest.raises(ConfigError):
        AlpacaBroker(KEY, KEY, "paper", transport=httpx.MockTransport(h), account_check=lambda _n: [])  # type: ignore[arg-type]


# ---- M2: statuses kept as given, with explicit sets ---------------------------------------------------------------
API_ENUM = {
    "new",
    "partially_filled",
    "filled",
    "done_for_day",
    "canceled",
    "expired",
    "replaced",
    "pending_cancel",
    "pending_replace",
    "accepted",
    "pending_new",
    "accepted_for_bidding",
    "pending_review",
    "stopped",
    "rejected",
    "suspended",
    "calculated",
    "held",
}


def test_m2_the_status_sets_cover_the_api_enum_exactly() -> None:
    assert statuses.ALL == API_ENUM
    assert statuses.TERMINAL | statuses.DORMANT | statuses.WORKING == API_ENUM
    assert not (statuses.TERMINAL & statuses.WORKING) and not (statuses.DORMANT & statuses.WORKING)


def test_m2_an_unknown_status_is_working_never_terminal() -> None:
    o = BrokerOrder("1", "c", "ABC", "buy", 1, 0, "limit", Decimal(1), None, "day", "some_new_word")
    assert statuses.kind("some_new_word") is statuses.Kind.UNKNOWN
    assert not statuses.is_terminal(o.status) and statuses.can_fill(o.status) and from_broker(o) is S.WORKING


def test_m2_the_journal_keeps_the_broker_status_as_given(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered(fill=False)
    assert any(x.get("broker_status") == "new" for x in r.journal.records())


# ---- M3: decimals, ticks and paging ---------------------------------------------------------------------------
def test_m3_prices_go_out_on_the_tick_grid_in_the_safe_direction() -> None:
    assert to_tick(Decimal("20.123"), AssetClass.STOCK, "down") == Decimal("20.12")
    assert to_tick(Decimal("20.121"), AssetClass.STOCK, "up") == Decimal("20.13")
    assert to_tick(Decimal("0.12345"), AssetClass.STOCK, "down") == Decimal("0.1234")
    assert to_tick(Decimal("1.004"), AssetClass.STOCK, "down") == Decimal("1.00")
    body = order_body(
        OrderRequest(
            "c",
            "ABC",
            "buy",
            1,
            "limit",
            "day",
            AssetClass.STOCK,
            limit_price=Decimal("20.129"),
            stop_loss=StopLoss(Decimal("19.001")),
        )
    )
    assert (
        body["limit_price"] == "20.12" and body["stop_loss"] == {"stop_price": "19.01"} and body["order_class"] == "oto"
    )


def test_m3_orders_are_paged_to_the_end() -> None:
    calls: list[dict[str, str]] = []

    def h(req: httpx.Request) -> httpx.Response:
        q = dict(req.url.params)
        calls.append(q)
        n = PAGE if len(calls) == 1 else 3
        return httpx.Response(
            200, json=[_order(id=f"{len(calls)}-{i}", client_order_id=f"c{len(calls)}-{i}") for i in range(n)]
        )

    got = broker(h).orders_since(dt.datetime(2026, 12, 1, 14, 0, tzinfo=dt.UTC))
    assert len(got) == PAGE + 3 and calls[0]["status"] == "all" and "after" in calls[0]
    assert calls[1]["after_order_id"] == f"1-{PAGE - 1}" and "after" not in calls[1]


def test_m3_fill_activities_are_paged_to_the_end() -> None:
    pages = [
        [
            {
                "id": f"a{i}",
                "order_id": "o",
                "symbol": "ABC",
                "side": "buy",
                "qty": "1",
                "price": "20",
                "transaction_time": "2026-12-01T15:00:00Z",
            }
            for i in range(100)
        ],
        [
            {
                "id": "a100",
                "order_id": "o",
                "symbol": "ABC",
                "side": "buy",
                "qty": "1",
                "price": "20",
                "transaction_time": "2026-12-01T15:00:00Z",
            }
        ],
    ]

    def h(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/v2/account/activities/FILL"
        return httpx.Response(200, json=pages.pop(0))

    assert len(broker(h).fills(dt.date(2026, 12, 1))) == 101


# ---- M4: the calendar --------------------------------------------------------------------------------------------
def test_m4_a_date_the_calendar_does_not_cover_refuses_entries(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2027, 1, 5, 10, 30, tzinfo=ET))  # past the calendar's end
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert "CALENDAR_NOT_COVERED" in res.codes and not r.b.placed


# ---- N: a failed re-fetch keeps the last good calendar ----------------------------------------------------------
AFTER = dt.datetime(2027, 1, 4, 10, 30, tzinfo=ET)  # a Monday past the rig calendar's last day (2026-12-31)


def _kept(tmp_path: Path) -> tuple[Rig, Any, list[str]]:
    """A gateway that fetched a calendar, ran past its last day, and whose re-fetch fails. Also returns the list
    the gateway's resolved condition codes are added to."""
    r = Rig(tmp_path)
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    r.gw.poll()
    cal = r.gw.calendar
    assert cal is not None
    r.market.cal = None  # every fetch from here on fails
    r.clock.t = AFTER
    r.gw.poll()
    return r, cal, resolved


def test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds(tmp_path: Path) -> None:
    r, cal, resolved = _kept(tmp_path)
    assert r.gw.calendar is cal  # kept
    assert r.pages.count("CALENDAR_REFETCH_FAILED") == 1 and "CALENDAR_REFETCH_FAILED" in r.gw._firing
    r.clock.sleep(2)
    r.gw.poll()
    # a condition: still firing on the next poll, paged once, not resolved
    assert r.gw.calendar is cal and "CALENDAR_REFETCH_FAILED" in r.gw._firing
    assert r.pages.count("CALENDAR_REFETCH_FAILED") == 1 and resolved == []
    fresh = Calendar(
        [{"date": "2027-01-04", "open": "09:30", "close": "16:00"}], dt.date(2027, 1, 1), dt.date(2027, 1, 8)
    )
    r.market.cal = fresh
    r.clock.sleep(CALENDAR_RETRY_KEPT_S)
    r.gw.poll()
    assert r.gw.calendar is fresh and r.gw._calendar_ok()
    assert "CALENDAR_REFETCH_FAILED" not in r.gw._firing  # cleared by the first good fetch
    assert resolved == ["CALENDAR_REFETCH_FAILED"] and r.pages.count("CALENDAR_REFETCH_FAILED") == 1


@pytest.mark.parametrize(("held", "wait_s"), [(True, CALENDAR_RETRY_KEPT_S), (False, CALENDAR_RETRY_NONE_S)])
def test_n_a_fetch_that_left_today_uncovered_is_tried_again_only_after_its_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: bool, wait_s: float
) -> None:
    r = Rig(tmp_path)
    if not held:
        r.market.cal = None
    r.gw.poll()
    r.market.cal = None
    r.clock.t = AFTER
    calls: list[dt.datetime] = []
    monkeypatch.setattr(r.gw.market, "calendar", lambda: calls.append(r.clock()))
    for _ in range(int(2 * wait_s / 2) + 1):  # polls 2 s apart over two waits
        r.gw.poll()
        r.clock.sleep(2)
    assert [(t - AFTER).total_seconds() for t in calls] == [0.0, wait_s, 2 * wait_s]
    assert (CALENDAR_RETRY_KEPT_S, CALENDAR_RETRY_NONE_S) == (60.0, 10.0)
    assert r.pages.count("CALENDAR_REFETCH_FAILED") == (1 if held else 0)


def test_n_a_fetched_calendar_that_does_not_cover_today_is_not_paged_as_a_failed_fetch(tmp_path: Path) -> None:
    r = Rig(tmp_path)  # the rig's calendar ends on 2026-12-31
    r.clock.t = AFTER
    for _ in range(3):  # the fetch, and two polls inside its wait
        r.gw.poll()
        r.clock.sleep(2)
    assert r.gw.calendar is r.market.cal and not r.gw._calendar_ok()  # fetched, and it does not cover today
    assert "CALENDAR_REFETCH_FAILED" not in r.pages + sorted(r.gw._firing)  # the fetch itself did not fail
    assert {c["name"]: c["code"] for c in r.gw.health_doc("t")["checks"]}["calendar"] == "CALENDAR_NOT_COVERED"


def test_n_a_minute_of_polls_on_a_kept_calendar_fetches_once_and_refuses_no_read(tmp_path: Path) -> None:
    """The poll on the real broker adapter, its real budget and the runtime's calendar source, the clock moved by
    hand: with the calendar read failing for a minute, one calendar read is made, no routine read is refused, the
    broker view stays fresh, and the page is fired once and not resolved."""
    r = Rig(tmp_path)
    resolved: list[str] = []
    r.gw.resolve = resolved.append
    acct = {
        "account_number": "LV12345678",
        "equity": "500",
        "last_equity": "500",
        "buying_power": "500",
        "options_buying_power": "480",
        "status": "ACTIVE",
    }
    seen: list[str] = []
    cal_ok = [True]

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        if req.url.path == "/v2/account":
            return httpx.Response(200, json=acct)
        if req.url.path == "/v2/clock":
            now = r.clock().isoformat()
            return httpx.Response(200, json={"timestamp": now, "is_open": True, "next_open": now, "next_close": now})
        if req.url.path == "/v2/calendar":
            day = r.clock().date().isoformat()
            rows = [{"date": day, "open": "09:30", "close": "16:00"}]
            return httpx.Response(200, json=rows if cal_ok[0] else {"message": "not a list"})
        return httpx.Response(200, json=[])  # no open orders, no positions

    real = verified_adapter(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(h), monotonic=_mono(r))
    r.gw.b = real
    r.gw.market = BrokerMarket(real, r.market, r.clock)  # type: ignore[arg-type]
    r.gw.poll()
    assert r.gw._calendar_ok() and seen.count("/v2/calendar") == 1
    cal_ok[0] = False
    r.clock.sleep(50 * 86400)  # past the last day the calendar covers (today + 45)
    while r.clock().weekday() >= 5:
        r.clock.sleep(86400)
    seen.clear()
    start, stale = r.clock(), 0
    while (r.clock() - start).total_seconds() < 60.0:
        r.gw.poll()
        stale += r.gw.last_view != r.clock()
        r.clock.sleep(2)
    assert not r.gw._calendar_ok() and r.gw.calendar is not None  # kept, and not covering today
    assert (seen.count("/v2/calendar"), real.budget.refused, stale) == (1, 0, 0)
    assert len(seen) == 30 * 3 + 2 + 1  # the poll's 92 reads and the one calendar read
    assert r.pages.count("CALENDAR_REFETCH_FAILED") == 1 and resolved == []


def _mono(r: Rig) -> Any:
    return lambda: r.clock().timestamp()


def test_n_a_kept_calendar_never_stands_in_for_a_day_it_does_not_cover(tmp_path: Path) -> None:
    r, cal, _ = _kept(tmp_path)
    assert r.gw.calendar is cal and cal is not None and not cal.covers(r.gw.ny_date())
    assert r.gw._session() is None and not r.gw._calendar_ok()
    assert r.gw._is_expiry(OCC) is True  # unknown is the expiry day, exactly as with no calendar at all
    assert {c["name"]: c["code"] for c in r.gw.health_doc("t")["checks"]}["calendar"] == "CALENDAR_NOT_COVERED"
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent(day=AFTER.date()))
    assert res.status == "refused" and {"CALENDAR_NOT_COVERED", "MARKET_CLOSED"} <= set(res.codes)
    assert not r.b.placed


def test_n_a_dne_sweep_on_a_kept_calendar_that_does_not_cover_today_is_a_failed_try(tmp_path: Path) -> None:
    r, _, _ = _kept(tmp_path)
    r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
    assert r.gw.dne_sweep() is None  # never "nothing expires today" read off another day's calendar
    assert r.b.dne == [] and "DNE_SWEEP_NO_CALENDAR" in r.pages


def test_n_no_calendar_is_invented_when_none_was_ever_fetched(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.market.cal = None
    r.gw.poll()
    assert r.gw.calendar is None
    assert "CALENDAR_REFETCH_FAILED" not in r.pages  # nothing was held: as before, entries are simply off
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    assert "CALENDAR_NOT_COVERED" in r.submit(r.intent()).codes and not r.b.placed


def test_n_a_calendar_that_covers_today_is_not_fetched_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    cal, calls = r.gw.calendar, []
    monkeypatch.setattr(r.gw.market, "calendar", lambda: calls.append(1))
    r.clock.sleep(3600)
    r.gw.poll()
    assert calls == [] and r.gw.calendar is cal


# ---- M5: PDT fields are retired --------------------------------------------------------------------------------
def test_m5_the_pdt_fields_are_never_read() -> None:
    src = "\n".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    assert "pattern_day_trader" not in src and "daytrade_count" not in src
    acct = {"account_number": "LV12345678", "equity": "1", "last_equity": "1", "buying_power": "1", "status": "ACTIVE"}
    assert broker(lambda req: httpx.Response(200, json=acct)).account().equity == Decimal(1)


# ---- M6: redirects are refused ----------------------------------------------------------------------------------
def test_m6_a_redirect_is_refused_on_reads_and_sends() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(307, headers={"location": "https://elsewhere.example/v2/orders"})

    b = broker(h)
    with pytest.raises(TransportError, match="REDIRECT_REFUSED"):
        b.account()
    with pytest.raises(TransportError, match="REDIRECT_REFUSED"):
        b.place(OrderRequest("c", "ABC", "buy", 1, "limit", "day", AssetClass.STOCK, limit_price=Decimal(20)))


# ---- M7: the gap at the open ---------------------------------------------------------------------------------
def test_m7_an_entry_priced_on_a_quote_from_before_the_open_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 1, 9, 30, 1, tzinfo=ET))
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01", ts=dt.datetime(2026, 12, 1, 9, 29, 59, tzinfo=ET))
    assert "QUOTE_BEFORE_OPEN" in r.submit(r.intent()).codes


def test_m7_no_market_order_in_the_opening_minute(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.oms.opening_minute = lambda: True
    assert r.oms.exit(t, 10, None, "TEST", r.gw.positions, r.gw.open_orders, kind="flatten", market=True) is False
    assert not [x for x in r.b.orders.values() if x.type == "market"]
