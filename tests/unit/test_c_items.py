"""Audit C1-C6: one named test (or more) per finding. Each was shown red by breaking its guard (docs/red-green.md)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import AssetClass, BrokerOrder


def _events(r: Rig, cid: str, event: str) -> int:
    return sum(1 for x in r.journal.records() if x.get("client_order_id") == cid and x.get("event") == event)


# ---- C1: a timed-out order answered with a 404 is never "not placed" ------------------------------------------
def test_c1_timeout_404_late_fill_resolves_once(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 10_000, True
    doc = r.intent(ttl=600)
    assert r.submit(doc).status == "unknown"  # 503 OUTCOME_UNKNOWN: the broker's answer was lost
    t = r.trade(doc)
    leg = r.outbox.legs[t.entry_cid]
    assert leg.state.value == "pending_unresolved"  # the 404 right after the timeout is not "absent"
    for _ in range(6):
        r.clock.sleep(30)
        r.beat()
        r.gw.poll()
    assert leg.state.value == "absent" and t.state == "absent"
    rec = r.b.rec(t.entry_cid)
    rec.lag, rec.hidden = 0, False  # the broker finally shows it, filled
    r.b.fill(t.entry_cid, "20.00")
    r.clock.sleep(61)  # an ABSENT leg is looked for once a minute (E3)
    r.beat()
    r.gw.poll()
    r.gw.poll()
    assert leg.state is S.FILLED and leg.reopened and t.state == "open" and t.filled_qty == 10
    assert r.b.placed.count(t.entry_cid) == 1 and len([c for c in r.b.placed if c.endswith("-e0")]) == 1
    assert _events(r, t.entry_cid, "fill") == 1  # booked once, however many times it was read
    assert r.b.orders[t.stop_broker_id].status == "new"  # and protected by its OTO leg
    assert "LATE_FILL_AFTER_ABSENT" in r.pages


def test_c1_one_404_after_a_timeout_keeps_the_leg_pending_and_blocks_more_entries(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.quotes.set("XYZ", "9.99", "10.01")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 1, True
    doc = r.intent()
    r.submit(doc)
    assert r.outbox.legs[r.trade(doc).entry_cid].state is S.PENDING_UNRESOLVED
    second = r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5))
    assert second.status == "refused" and "OUTCOME_UNKNOWN" in second.codes
    r.b.rec(r.trade(doc).entry_cid).hidden = False
    r.gw.poll()  # the next view finds it in the open-orders list
    assert r.outbox.legs[r.trade(doc).entry_cid].state is S.WORKING


def test_c1_the_history_search_resolves_an_order_the_lookup_still_misses(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place, r.b.lookup_lag = "lost_response", 10_000
    doc = r.intent()
    r.submit(doc)
    leg = r.outbox.legs[r.trade(doc).entry_cid]
    assert leg.state is S.WORKING  # found by its client id prefix in the order history (status=all, after=...)
    assert any(x.get("reason_code") == "FOUND_HISTORY" for x in r.journal.records())


def test_c1_a_404_while_cancelling_is_never_a_confirmation(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()

    def missing(broker_order_id: str, **_kw: object) -> None:
        return None

    real = r.b.get
    r.b.get = missing  # type: ignore[method-assign]
    ok, _ = r.sender.confirm_terminal(t.stop_broker_id)
    r.b.get = real  # type: ignore[method-assign]
    assert ok is False


# ---- C2: option exits live at the broker, not only in the process ---------------------------------------------
def _option_entered(r: Rig) -> tuple[dict[str, Any], Trade]:
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    return doc, t


def test_c2_an_option_fill_gets_a_resting_single_leg_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _option_entered(r)
    stops = r.b.resting_stops(OCC)
    assert len(stops) == 1 and stops[0].qty == 1 and stops[0].stop == Decimal("1.50") and stops[0].order_class == ""
    assert t.stop_cid.endswith("-p0")


def test_c2_an_option_stop_that_cannot_rest_pages_and_closes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.refuse_stop_types = {"stop"}
    sold: list[str] = []
    _, t = _option_entered(r)

    def fill_sells() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.side == "sell":
                r.b.fill(x.id, "1.90")
                sold.append(x.id)

    r.clock.on_sleep.append(fill_sells)
    for _ in range(6):
        r.gw.poll()
    assert "PROTECT_FAILED_CLOSING" in r.pages and t.state == "closed" and sold
    assert r.b.held_qty(OCC) == 0


# ---- C3: a stock entry is protected at the broker -------------------------------------------------------------
def test_c3_a_stock_entry_is_an_oto_whose_stop_leg_goes_live_on_the_full_fill(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    parent = r.b.rec(t.entry_cid)
    leg = r.b.stop_leg(t.entry_cid)
    assert parent.order_class == "oto" and leg.status == "held" and leg.stop == Decimal("19.00") and leg.qty == 10
    r.b.fill(t.entry_cid, "20.00")
    r.gw.poll()
    assert leg.status == "new" and t.stop_broker_id == leg.id and t.state == "open"


def test_c3_a_held_leg_never_counts_as_protection() -> None:
    o = BrokerOrder("1", "x", "ABC", "sell", 10, 0, "stop", None, Decimal(19), "gtc", "held")
    assert not statuses.is_resting_protection(o)
    assert statuses.is_resting_protection(
        BrokerOrder("1", "x", "ABC", "sell", 10, 0, "stop", None, Decimal(19), "gtc", "new")
    )


# ---- C4: kill states, and kill 3 flattens --------------------------------------------------------------------
def test_c4_kill_1_refuses_entries_and_cancels_working_entries(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.kill(1, "gap_hunter")
    r.gw.poll()
    assert r.b.rec(t.entry_cid).status == "canceled"
    r.quotes.set("XYZ", "9.99", "10.01")
    res = r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5))
    assert res.status == "refused" and "KILL_1" in res.codes


def test_c4_kill_2_cancels_working_orders_but_keeps_the_stops(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    stop_id = t.stop_broker_id
    r.kill(2, "gap_hunter")
    r.gw.poll()
    # the stop that rested before the kill is the one still resting: a kill 2 that cancelled it and rested a new
    # one in the same poll leaves the position bare in between, and is not "kept" (#712)
    assert t.stop_broker_id == stop_id
    assert r.b.orders[stop_id].status == "new"
    assert not [x for x in r.b.orders.values() if x.type == "stop" and x.status == "canceled"]


def test_c4_kill_2_keeps_an_option_trades_own_resting_stop(tmp_path: Path) -> None:
    # The live engine's stop is a standalone `protect` order, not an OTO leg: kill 2 must leave that very order
    # resting. Cancelling it and resting a new one in the same poll would leave the contract bare in between.
    r = Rig(tmp_path)
    r.arm()
    _, t = _option_entered(r)
    stop_id = t.stop_broker_id
    assert stop_id and r.b.orders[stop_id].status == "new"
    r.kill(2)
    r.gw.poll()
    assert t.stop_broker_id == stop_id
    assert r.b.orders[stop_id].status == "new"
    assert not [x for x in r.b.orders.values() if x.type == "stop" and x.status == "canceled"]


def test_c4_kill_3_flattens_with_a_collared_marketable_limit(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "21.00", "21.02")
    prices: list[Decimal] = []

    def fill_sells() -> None:
        for x in r.b.working("ABC"):
            if x.type == "limit":
                prices.append(x.limit)  # type: ignore[arg-type]
                r.b.fill(x.id, str(x.limit))

    r.clock.on_sleep.append(fill_sells)
    r.kill(3)
    r.gw.poll()
    assert t.state == "closed" and r.b.held_qty("ABC") == 0
    assert prices[0] == Decimal("20.89")  # bid 21.00 less 0.5 %, rounded down to cross
    assert not [x for x in r.b.orders.values() if x.type == "market"]


def test_c4_kill_3_never_sells_into_a_halt(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "21.00", "21.02", halted=True)
    r.kill(3)
    r.gw.poll()
    assert t.state == "open" and r.b.held_qty("ABC") == 10
    assert r.b.orders[t.stop_broker_id].status == "new"  # the broker-side stop still protects it
    assert not [x for x in r.b.orders.values() if x.side == "sell" and x.type in ("limit", "market")]


def test_c4_kill_3_uses_a_market_order_only_as_the_last_resort(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "21.00", "21.02")

    def fill_market() -> None:
        for x in r.b.working("ABC"):
            if x.type == "market":
                r.b.fill(x.id, "20.50")

    r.clock.on_sleep.append(fill_market)
    r.kill(3)
    for _ in range(4):  # one collared sell per poll, the collar widening; the market order only after all three
        r.gw.poll()
        r.beat()
    kinds = [x.type for x in r.b.orders.values() if x.side == "sell" and x.cid.startswith("qd-") and x.type != "stop"]
    assert kinds == ["limit", "limit", "limit", "market"] and t.state == "closed"
    # between attempts the position is never bare: each unfilled limit is followed by a stop again
    assert [x.type for x in r.b.orders.values() if x.cid.startswith("qd-") and x.side == "sell"].count("stop") == 3


# ---- C5: positions and orders this gateway did not open are never adopted --------------------------------------
def test_c5_an_unknown_position_turns_entries_off_pages_and_is_never_sold(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.pos["XYZ"] = [5, Decimal(10), AssetClass.STOCK]
    r.gw.poll()
    assert not r.gw.reconcile_clean and r.gw.armed()  # entries off at once; one read is not yet a mismatch
    r.gw.poll()
    assert "UNKNOWN_POSITION" in r.pages and not r.gw.armed()  # seen twice: paged and disarmed
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "RECONCILE_UNCLEAN" in res.codes
    assert not [x for x in r.b.orders.values() if x.symbol == "XYZ"]


def test_c5_our_oto_leg_is_linked_by_group_id_not_mistaken_for_a_foreign_order(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.gw.poll()
    assert "UNKNOWN_ORDER" not in r.gw.reconcile_codes and r.gw.reconcile_clean


def test_c5_a_foreign_order_is_reported_and_left_alone(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    from quantdesk_execution.types import OrderRequest

    r.b.place(OrderRequest("by-hand-1", "QQQ", "buy", 1, "limit", "day", AssetClass.STOCK, limit_price=Decimal(400)))
    r.gw.poll()
    assert "UNKNOWN_ORDER" in r.gw.reconcile_codes and r.b.rec("by-hand-1").status == "new"


# ---- C6: size from fresh broker numbers and dollar limits -----------------------------------------------------
def test_c6_size_is_the_least_of_budget_equity_fraction_and_buying_power(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.buying_power = Decimal(100)  # five shares at $20
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(qty=50)
    res = r.submit(doc)
    assert res.status == "accepted" and res.detail["qty"] == 5


def test_c6_the_account_is_read_fresh_for_every_entry(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.quotes.set("XYZ", "19.99", "20.01")
    first = r.intent(qty=50, max_loss=200)
    assert r.submit(first).detail["qty"] == 50
    r.b.fill(r.trade(first).entry_cid, "20.00")  # filled: no longer a working entry reserved against buying power
    r.gw.poll()
    r.b.buying_power = Decimal(60)
    assert r.submit(r.intent(symbol="XYZ", qty=50)).detail["qty"] == 3


def test_c6_the_per_trade_loss_assumes_the_stop_gaps_through(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=100)
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent(qty=500, stop=19.0, max_loss=10_000))
    assert res.detail["qty"] == 50  # $100 / ($1 stop distance x 2 gap-through)


def test_c6_an_engine_without_a_budget_cannot_enter(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(budgets=[{"engine": "options_clone", "usd": 1000}])
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "SIZE_ZERO" in res.codes
