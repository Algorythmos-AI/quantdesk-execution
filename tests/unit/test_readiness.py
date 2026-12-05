"""Readiness audit 2026-12-05: the guards that had code but no named test, the intraday-margin refusal, and the
SLO fields of the published snapshot. Each guard test was shown red by breaking its guard (docs/red-green.md)."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr
from quantdesk_core import contracts
from quantdesk_core.config import Environment

from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.risk.limits import Limits


def broker(handler: object) -> AlpacaBroker:
    key = SecretStr("k")
    return AlpacaBroker(key, key, Environment.LIVE, transport=httpx.MockTransport(handler), sleep=lambda s: None)  # type: ignore[arg-type]


# ---- account-level caps (plan section 4, "Money and risk") ----------------------------------------------------
def test_max_positions_refuses_an_entry_once_the_position_count_is_reached(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(max_positions=1)
    r.entered()  # one open position: ABC
    r.quotes.set("XYZ", "9.99", "10.01")
    res = r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5))
    assert res.status == "refused" and "MAX_POSITIONS" in res.codes
    assert len([c for c in r.b.placed if c.endswith("-e0")]) == 1  # only the first entry ever reached the broker
    # one below the cap, the same entry goes out
    r2 = Rig(tmp_path / "two")
    r2.arm(max_positions=2)
    r2.entered()
    r2.quotes.set("XYZ", "9.99", "10.01")
    assert r2.submit(r2.intent(symbol="XYZ", limit=10.0, stop=9.5)).status == "accepted"


def test_concentration_refuses_an_entry_above_half_of_max_gross_in_one_symbol(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(max_gross_usd=1000)  # one symbol may hold at most $500
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent(qty=40))  # 40 x $20 = $800
    assert res.status == "refused" and "CONCENTRATION" in res.codes and not r.b.placed
    ok = r.submit(r.intent(qty=25))  # 25 x $20 = $500: at the cap, allowed
    assert ok.status == "accepted" and ok.detail["qty"] == 25


def test_order_rate_refuses_an_entry_once_the_minute_is_full(tmp_path: Path) -> None:
    r = Rig(tmp_path, limits=Limits(max_orders_per_minute=2))
    r.arm()
    for sym in ("ABC", "XYZ", "QRS"):
        r.quotes.set(sym, "19.99", "20.01")
    assert r.submit(r.intent(symbol="ABC")).status == "accepted"
    assert r.submit(r.intent(symbol="XYZ")).status == "accepted"
    res = r.submit(r.intent(symbol="QRS"))
    assert res.status == "refused" and "ORDER_RATE" in res.codes
    assert not any(x.symbol == "QRS" for x in r.b.orders.values())


def test_engine_heartbeat_lost_refuses_entries_and_cancels_only_that_engines_working_entries(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.hb.monotonic = lambda: r.clock().timestamp()  # the heartbeat ages on the rig's clock
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.quotes.set(OCC, "1.95", "2.05")
    stock = r.intent(ttl=600)
    opt = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.0, ttl=600)
    assert r.submit(stock).status == "accepted" and r.submit(opt).status == "accepted"
    _, held = r.entered(symbol="XYZ")  # a filled gap_hunter trade: its stop must stay
    stop_id = held.stop_broker_id
    assert stop_id is not None
    r.clock.sleep(31)  # gap_hunter stops beating
    r.gw.heartbeat("options_clone")
    r.quotes.set("ABC", "19.99", "20.01")
    r.quotes.set(OCC, "1.95", "2.05")
    r.gw.poll()
    r.gw.poll()
    assert not statuses.can_fill(r.b.rec(r.trade(stock).entry_cid).status)  # its working entry is cancelled
    assert statuses.can_fill(r.b.rec(r.trade(opt).entry_cid).status)  # the other engine's entry is left
    assert r.b.orders[stop_id].status == "new"  # a protective stop is never cancelled by a lost heartbeat
    r.quotes.set("QRS", "19.99", "20.01")
    res = r.submit(r.intent(symbol="QRS"))
    assert res.status == "refused" and "ENGINE_HEARTBEAT_LOST" in res.codes
    r.gw.heartbeat("gap_hunter")  # a beat again lets a new entry through
    assert r.submit(r.intent(symbol="QRS", qty=9)).status == "accepted"


# ---- intraday margin (plan section 4: a deficit is refused before the send) ------------------------------------
def test_margin_deficit_refuses_a_stock_entry_that_would_take_the_maintenance_excess_below_zero(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.maintenance_margin = r.b.equity - Decimal(150)  # $150 of maintenance excess; buying power is still ample
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent(qty=10))  # $200 of stock: the excess would go to -$50
    assert res.status == "refused" and "MARGIN_DEFICIT" in res.codes and not r.b.placed
    ok = r.submit(r.intent(qty=7))  # $140 fits in the $150
    assert ok.status == "accepted" and ok.detail["qty"] == 7


def test_margin_deficit_sizes_options_against_options_buying_power_and_refuses_an_option_deficit(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=1000, per_week_max_loss_usd=2000)
    r.quotes.set(OCC, "1.95", "2.05")
    r.b.options_bp = Decimal(450)  # two $200 contracts, not three; stock buying power ($200,000) is never used
    ok = r.submit(r.intent(engine="options_clone", option=True, qty=5, limit=2.0, stop=1.0, max_loss=1000))
    assert ok.status == "accepted" and ok.detail["qty"] == 2
    r3 = Rig(tmp_path / "three")
    r3.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=1000, per_week_max_loss_usd=2000)
    r3.quotes.set(OCC, "1.95", "2.05")
    r3.b.maintenance_margin = r3.b.equity - Decimal(100)  # a long option has no loan value: its $200 premium counts
    bad = r3.submit(r3.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.0, max_loss=1000))
    assert bad.status == "refused" and "MARGIN_DEFICIT" in bad.codes and not r3.b.placed


def test_margin_deficit_refuses_while_the_account_is_already_in_deficit_or_below_last_closes_requirement(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.last_maintenance_margin = r.b.equity + Decimal(1)
    assert "MARGIN_DEFICIT" in r.submit(r.intent(qty=1)).codes
    r.b.last_maintenance_margin, r.b.maintenance_margin = Decimal(0), r.b.equity + Decimal(1)
    assert "MARGIN_DEFICIT" in r.submit(r.intent(qty=2)).codes
    r.b.maintenance_margin = None  # the broker did not send it: fail closed
    assert "MARGIN_UNREADABLE" in r.submit(r.intent(qty=3)).codes
    assert not r.b.placed


def test_margin_deficit_never_blocks_an_exit(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.b.maintenance_margin = r.b.equity + Decimal(1000)  # deep in deficit
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent("exit", qty=10, limit=19.99, stop=None, reason="TARGET"))
    assert res.status == "accepted", res.codes


def test_margin_fields_are_read_from_the_account_as_the_broker_names_them() -> None:
    acct = {
        "account_number": "LV12345678",
        "equity": "500",
        "last_equity": "500",
        "buying_power": "500",
        "regt_buying_power": "500",
        "options_buying_power": "480",
        "maintenance_margin": "0",
        "last_maintenance_margin": "0",
        "status": "ACTIVE",
    }
    a = broker(lambda req: httpx.Response(200, json=acct)).account()
    assert (a.buying_power, a.regt_buying_power, a.options_buying_power) == (Decimal(500), Decimal(500), Decimal(480))
    assert (a.maintenance_margin, a.last_maintenance_margin, a.equity) == (Decimal(0), Decimal(0), Decimal(500))


# ---- documentation drift -------------------------------------------------------------------------------------
def test_every_test_named_in_docs_tests_md_exists() -> None:
    root = Path(__file__).resolve().parents[2]
    files = {p.stem for p in (root / "tests").rglob("test_*.py")}
    named = set(re.findall(r"`(test_[a-z0-9_]+)`", (root / "docs" / "tests.md").read_text(encoding="utf-8")))
    real = set(
        re.findall(r"^def (test_[a-z0-9_]+)", "\n".join(p.read_text() for p in (root / "tests").rglob("*.py")), re.M)
    )
    assert not (named - real - files), sorted(named - real - files)


# ---- SLOs in the published snapshot (the console's Live page) ------------------------------------------------
def test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.hb.monotonic = lambda: r.clock().timestamp()
    place = r.b.place

    def slow_place(req: Any) -> Any:
        r.clock.t += dt.timedelta(milliseconds=120)  # the broker takes 120 ms to answer
        return place(req)

    r.b.place = slow_place  # type: ignore[method-assign]
    r.arm()
    r.gw.heartbeat("options_clone")
    r.clock.sleep(4)
    r.gw.heartbeat("gap_hunter")
    r.entered()  # a stock entry, filled; its OTO leg protects it (the send moved the clock 120 ms)
    r.gw.poll()
    r.gw.heartbeat("gap_hunter")
    doc = r.gw.snapshot_doc()
    assert not contracts.errors("snapshot", doc)
    slo = {e["engine"]: e["slo"] for e in doc["engines"]}
    gh = slo["gap_hunter"]
    assert gh["order_ack_p95_ms"] == 120.0  # sent -> the broker's answer, from the outbox's timestamps
    assert gh["quote_age_ms"] == 100.0  # the rig's quote was 0.1 s old when the entry was checked
    assert gh["journal_lag_ms"] is not None and gh["journal_lag_ms"] >= 0
    assert gh["heartbeat_age_s"] == 0.0
    oc = slo["options_clone"]  # beat 4.12 s ago, never traded: no order, quote or journal numbers
    assert oc == {"order_ack_p95_ms": None, "journal_lag_ms": None, "quote_age_ms": None, "heartbeat_age_s": 4.12}


def test_slo_the_ack_time_survives_a_restart(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    place = r.b.place

    def slow_place(req: Any) -> Any:
        r.clock.t += dt.timedelta(milliseconds=250)
        return place(req)

    r.b.place = slow_place  # type: ignore[method-assign]
    r.arm()
    r.entered()
    r.restart()
    assert r.gw.slo("gap_hunter")["order_ack_p95_ms"] == 250.0
