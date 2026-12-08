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

from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import PAGE, AlpacaBroker, order_body
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.outbox.machine import S, from_broker
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, StopLoss

ROOT = Path(__file__).resolve().parents[2]
KEY = SecretStr("k")


def broker(handler: Any) -> AlpacaBroker:
    return AlpacaBroker(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(handler), sleep=lambda s: None)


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
        AlpacaBroker(KEY, KEY, "paper", transport=httpx.MockTransport(h))  # type: ignore[arg-type]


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


def _kept(tmp_path: Path) -> tuple[Rig, Any, dt.datetime]:
    """A gateway that fetched a calendar, ran past its last day, and whose re-fetch fails."""
    r = Rig(tmp_path)
    r.gw.poll()
    cal, at = r.gw.calendar, r.gw.calendar_at
    assert cal is not None and at == r.clock()
    r.market.cal = None  # every fetch from here on fails
    r.clock.t = AFTER
    r.gw.poll()
    return r, cal, at


def test_n_a_failed_refetch_keeps_the_last_good_calendar_with_its_fetch_time_and_pages(tmp_path: Path) -> None:
    r, cal, at = _kept(tmp_path)
    assert r.gw.calendar is cal and r.gw.calendar_at == at  # kept, and its age is still known
    assert r.pages.count("CALENDAR_REFETCH_FAILED") == 1
    r.gw.poll()
    assert r.gw.calendar is cal and r.pages.count("CALENDAR_REFETCH_FAILED") == 1  # a condition: paged once
    fresh = Calendar(
        [{"date": "2027-01-04", "open": "09:30", "close": "16:00"}], dt.date(2027, 1, 1), dt.date(2027, 1, 8)
    )
    r.market.cal = fresh
    r.gw.poll()
    assert r.gw.calendar is fresh and r.gw.calendar_at == AFTER and r.gw._calendar_ok()
    assert "CALENDAR_REFETCH_FAILED" not in r.gw._firing  # cleared by the first good fetch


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
    assert r.gw.calendar is None and r.gw.calendar_at is None
    assert "CALENDAR_REFETCH_FAILED" not in r.pages  # nothing was held: as before, entries are simply off
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    assert "CALENDAR_NOT_COVERED" in r.submit(r.intent()).codes and not r.b.placed


def test_n_a_calendar_that_covers_today_is_not_fetched_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    cal, at, calls = r.gw.calendar, r.gw.calendar_at, []
    monkeypatch.setattr(r.gw.market, "calendar", lambda: calls.append(1))
    r.clock.sleep(3600)
    r.gw.poll()
    assert calls == [] and r.gw.calendar is cal and r.gw.calendar_at == at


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
