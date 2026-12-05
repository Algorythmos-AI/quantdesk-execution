"""Readiness audit 2026-12-05: the guards that had code but no named test, the intraday-margin refusal, and the
SLO fields of the published snapshot. Each guard test was shown red by breaking its guard (docs/red-green.md)."""

from __future__ import annotations

from pathlib import Path

from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.risk.limits import Limits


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
