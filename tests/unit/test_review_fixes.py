"""Named tests for the adversarial review's findings (E1-E23) and the ten untested guards it listed (G1-G15).
Each is in scripts/red_green.py: the guard broken, the test red, restored, green."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import quantdesk_core.config as core_config
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.safety import DisarmReason

from doubles.adapter import verified_adapter
from doubles.rig import OCC, Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs
from quantdesk_execution.broker.budget import ROUTINE_PER_MIN, RateBudget
from quantdesk_execution.gateway import CLOCK_EVERY_S
from quantdesk_execution.lease.lease import Lease, holder_id
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import AssetClass


def _option(r: Rig, occ: str = OCC, limit: float = 2.0, stop: float = 1.5) -> object:
    r.quotes.set(occ, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=limit, stop=stop, max_loss=300)
    doc["occ"] = occ
    from quantdesk_core.ids import canonical_json, intent_id, intent_terms

    doc["intent_id"] = intent_id("options_clone", r.clock().date(), canonical_json(intent_terms(doc)))
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    return r.trade(doc)


# ---- E1 -------------------------------------------------------------------------------------------------------
def test_e1_an_exit_that_fills_after_its_cancel_went_unconfirmed_reduces_the_trade_and_the_rest_is_protected(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    real_cancel = r.b.cancel

    def slow_exit_cancel(oid: str) -> None:
        rec = r.b.orders[oid]
        if rec.type == "limit" and rec.side == "sell":
            r.b.pending_cancel.add(oid)  # the exit's cancel stays pending
            return
        real_cancel(oid)

    r.b.cancel = slow_exit_cancel  # type: ignore[method-assign,assignment]
    r.submit(r.intent("exit", qty=10, limit=25.0, stop=None))  # far limit: unfilled, cancel unconfirmed
    (x,) = [o for o in r.b.orders.values() if o.type == "limit" and o.side == "sell"]
    r.b.fill(x.id, "25.00", qty=6)  # it fills 6 meanwhile
    r.b.settle()
    r.b.cancel = real_cancel  # type: ignore[method-assign]
    r.beat()
    r.gw.poll()
    assert t.held == 4 and [s.qty for s in r.b.resting_stops("ABC")] == [4]


# ---- E2 -------------------------------------------------------------------------------------------------------
def test_e2_a_persistent_condition_pages_again_the_next_day_and_is_resolved_when_it_clears(tmp_path: Path) -> None:
    resolved: list[str] = []
    r = Rig(tmp_path)
    r.gw.resolve = resolved.append
    r.arm()
    r.market.entitled = False
    for _ in range(5):
        r.clock.sleep(31)
        r.beat()
        r.gw.poll()
    assert r.pages.count("ENTITLEMENT_LOST") == 1  # once a day while it persists
    r.clock.t += dt.timedelta(days=1)
    r.beat()
    r.gw.poll()
    assert r.pages.count("ENTITLEMENT_LOST") == 2  # a new day pages it again
    assert not r.gw.disarmed  # entries off, not a disarm
    r.market.entitled = True
    r.gw.poll()
    assert "ENTITLEMENT_LOST" in resolved


# ---- E3 -------------------------------------------------------------------------------------------------------
def test_e3_one_poll_reads_open_orders_and_positions_once_and_looks_up_nothing_unchanged(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.gw.poll()
    r.b.calls.clear()
    r.gw.poll()
    assert r.b.calls.get("open_orders") == 1 and r.b.calls.get("positions") == 1 and r.b.calls.get("account") == 1
    assert r.b.calls.get("get", 0) == 0 and r.b.calls.get("clock", 0) == 0


def test_e3_a_poll_whose_view_fails_still_runs_the_kill_and_protective_paths(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.kill(3)
    r.b.fail_reads = 1  # this poll's account read is answered 429: the view fails
    r.quotes.set("ABC", "19.99", "20.01")
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert t.state == "closed"  # kill 3 ran on the last view (under 30 s old)


# ---- E4 -------------------------------------------------------------------------------------------------------
def test_e4_an_excess_sell_seen_on_one_read_only_is_never_cancelled(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    leg_id = t.stop_broker_id
    real = r.b.positions
    r.b.positions = lambda: []  # type: ignore[method-assign]  # one lagging read
    r.gw.poll()
    r.b.positions = real  # type: ignore[method-assign]
    r.gw.poll()
    assert r.b.orders[leg_id].status == "new" and t.stop_broker_id == leg_id


# ---- E5 -------------------------------------------------------------------------------------------------------
def test_e5_an_entry_answered_429_that_was_placed_is_found_and_protected(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.fail_next_place = "429_placed"
    t = _option(r)
    leg = r.outbox.legs[t.entry_cid]  # type: ignore[attr-defined]
    assert leg.state is S.WORKING  # resolved by id before anything else, never "refused"
    r.b.fill(t.entry_cid, "2.00")  # type: ignore[attr-defined]
    r.gw.poll()
    r.gw.poll()
    assert t.state == "open" and [s.qty for s in r.b.resting_stops(OCC)] == [1]  # type: ignore[attr-defined]


# ---- E6 -------------------------------------------------------------------------------------------------------
def test_e6_a_flatten_without_market_data_pages_at_once_and_closes_on_the_broker_mark_after_5_minutes(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.q.clear()  # market-data unreachable
    r.b.marks["ABC"] = Decimal("21.00")
    r.kill(3)
    r.gw.poll()
    assert "FLATTEN_DEFERRED" in r.pages and t.state == "open"
    r.clock.sleep(301)
    r.beat()
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert t.state == "closed" and not [o for o in r.b.orders.values() if o.type == "market"]


def test_e6_a_positive_halt_is_waited_out_whatever_the_time(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.0", "19.02", halted=True)
    r.kill(3)
    r.gw.poll()
    r.clock.sleep(400)
    r.beat()
    r.gw.poll()
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"
    assert not [o for o in r.b.orders.values() if o.type == "limit" and o.side == "sell"]  # nothing sent into it


# ---- E7 / E8 ----------------------------------------------------------------------------------------------------
def test_e7_the_opening_minute_guard_is_wired_in_every_gateway(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 1, 9, 30, 20, tzinfo=ET))
    r.gw.poll()
    assert r.oms.opening_minute() is True
    r.clock.t = dt.datetime(2026, 12, 1, 9, 31, 1, tzinfo=ET)
    assert r.oms.opening_minute() is False


def test_e8_three_failed_entitlement_reads_turn_entries_off_and_a_good_read_turns_them_on(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.market.entitled = False
    r.gw.poll()
    assert r.submit(r.intent()).status == "accepted"  # one failed read is not a loss of entitlement
    for _ in range(3):
        r.clock.sleep(31)
        r.beat()
        r.gw.poll()
    r.quotes.set("XYZ", "9.99", "10.01")
    assert "ENTITLEMENT_LOST" in r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).codes
    assert not r.gw.disarmed and r.gw.armed()
    assert r.gw.engine_state("gap_hunter")["entries_off_codes"] == ["ENTITLEMENT_LOST"]
    r.market.entitled = True
    r.gw.poll()
    r.quotes.set("QQQ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="QQQ", limit=10.0, stop=9.5)).status == "accepted"


# ---- E9 -------------------------------------------------------------------------------------------------------
def test_e9_expiry_day_times_are_14_30_14_45_14_55_and_follow_a_half_day(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 14, 31, tzinfo=ET))
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    res = r.submit(r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300))
    assert "EXPIRY_NO_OPENINGS" in res.codes
    half = Rig(tmp_path / "h", now=dt.datetime(2026, 12, 24, 11, 31, tzinfo=ET))  # closes 13:00
    half.arm()
    t = _option(half, occ="ABC261224C00020000") if False else None
    half.quotes.set("ABC261224C00020000", "1.95", "2.05")
    doc = half.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    doc["occ"] = "ABC261224C00020000"
    from quantdesk_core.ids import canonical_json, intent_id, intent_terms

    doc["intent_id"] = intent_id("options_clone", half.clock().date(), canonical_json(intent_terms(doc)))
    assert "EXPIRY_NO_OPENINGS" in half.submit(doc).codes and t is None
    held = Rig(tmp_path / "d", now=dt.datetime(2026, 12, 4, 14, 55, tzinfo=ET))
    held.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    held.arm()
    held.gw.poll()
    assert held.b.dne == [OCC]  # sent by the gateway itself at 14:55


# ---- E10 ------------------------------------------------------------------------------------------------------
def test_e10_option_prices_go_out_on_a_valid_grid_and_an_option_is_never_sold_at_market(tmp_path: Path) -> None:
    from quantdesk_execution.broker.ticks import to_tick

    assert to_tick(Decimal("1.52"), AssetClass.OPTION, "up") == Decimal("1.55")
    assert to_tick(Decimal("3.12"), AssetClass.OPTION, "down") == Decimal("3.10")
    r = Rig(tmp_path)
    r.arm()
    t = _option(r, stop=1.52)
    r.b.fill(t.entry_cid, "2.00")  # type: ignore[attr-defined]
    r.gw.poll()
    assert [s.stop for s in r.b.resting_stops(OCC)] == [Decimal("1.55")]
    r.quotes.set(OCC, "1.95", "2.05", halted=False)
    r.kill(3)
    r.gw.poll()
    assert not [o for o in r.b.orders.values() if o.type == "market"]


# ---- E10 (D5): a Penny Program class goes out on the penny grid ---------------------------------------------------
SPY_OCC = "SPY261204C00600000"


def _penny_entry(r: Rig, *, limit: float = 1.93, stop: float = 1.52, qty: int = 1, occ: str = OCC) -> Any:
    mid = Decimal(str(limit))
    r.quotes.set(occ, str(mid - Decimal("0.05")), str(mid + Decimal("0.05")))
    doc = r.intent(engine="options_clone", option=True, occ=occ, qty=qty, limit=limit, stop=stop, max_loss=300 * qty)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    return doc


def test_e10_a_penny_class_option_rounds_on_cents_under_3_and_nickels_from_3() -> None:
    from quantdesk_execution.broker.ticks import CENT, NICKEL, increment, on_tick, to_tick

    opt = AssetClass.OPTION
    for price, down, up in (
        ("0.01", "0.01", "0.01"),
        ("0.014", "0.01", "0.02"),
        ("1.03", "1.03", "1.03"),
        ("2.99", "2.99", "2.99"),
        ("2.991", "2.99", "3.00"),
        ("3.00", "3.00", "3.00"),
        ("3.07", "3.05", "3.10"),
    ):
        assert to_tick(Decimal(price), opt, "down", penny=True) == Decimal(down), price
        assert to_tick(Decimal(price), opt, "up", penny=True) == Decimal(up), price
    # the coarse grid is unchanged: a class not read as penny
    assert to_tick(Decimal("2.99"), opt, "down") == Decimal("2.95") and to_tick(Decimal("2.99"), opt, "up") == Decimal(
        3
    )
    assert to_tick(Decimal("3.07"), opt, "down") == Decimal("3.00") and to_tick(Decimal("0.01"), opt, "down") == NICKEL
    assert increment(Decimal("2.99"), opt, True) == CENT and increment(Decimal(3), opt, True) == NICKEL
    assert increment(Decimal("1.03"), opt, 1) == NICKEL  # type: ignore[arg-type]  # only the bool True is penny
    assert on_tick(Decimal("1.03"), opt, True) and not on_tick(Decimal("1.03"), opt)
    assert on_tick(Decimal("3.05"), opt, True) and not on_tick(Decimal("3.07"), opt, True)
    # a stock ignores it
    assert to_tick(Decimal("20.123"), AssetClass.STOCK, "down", penny=True) == Decimal("20.12")
    assert increment(Decimal("0.5"), AssetClass.STOCK, True) == Decimal("0.0001")


def test_e10_the_wire_body_keeps_a_penny_price() -> None:
    from quantdesk_execution.broker.alpaca import order_body
    from quantdesk_execution.types import OrderRequest

    def body(penny: bool) -> dict[str, Any]:
        buy = OrderRequest(
            "c", OCC, "buy", 1, "limit", "day", AssetClass.OPTION, limit_price=Decimal("1.03"), penny=penny
        )
        stop = OrderRequest(
            "d",
            OCC,
            "sell",
            1,
            "stop_limit",
            "day",
            AssetClass.OPTION,
            limit_price=Decimal("1.47"),
            stop_price=Decimal("1.52"),
            penny=penny,
        )
        return {
            "buy": order_body(buy)["limit_price"],
            **{k: order_body(stop)[k] for k in ("limit_price", "stop_price")},
        }

    assert body(True) == {"buy": "1.03", "limit_price": "1.47", "stop_price": "1.52"}
    assert body(False) == {"buy": "1.00", "limit_price": "1.50", "stop_price": "1.55"}  # a sell limit goes up


def test_e10_the_adapter_reads_ppind_and_anything_but_a_bool_is_not_known() -> None:
    answers: list[Any] = []
    paths: list[str] = []

    def h(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a  # type: ignore[no-any-return]

    b = verified_adapter(
        SecretStr("k"), SecretStr("s"), Environment.LIVE, transport=httpx.MockTransport(h), sleep=lambda s: None
    )
    for a, want in (
        (httpx.Response(200, json={"symbol": SPY_OCC, "ppind": True}), True),
        (httpx.Response(200, json={"symbol": SPY_OCC, "ppind": False}), False),
        (httpx.Response(200, json={"symbol": SPY_OCC}), None),
        (httpx.Response(200, json={"symbol": SPY_OCC, "ppind": "true"}), None),
        (httpx.Response(200, json={"symbol": SPY_OCC, "ppind": 1}), None),
        (httpx.Response(200, json=[{"ppind": True}]), None),
        (httpx.Response(200, content=b"not json"), None),
        (httpx.Response(404, json={"message": "not found"}), None),
        (httpx.Response(500), None),
        (httpx.ReadTimeout("slow"), None),
    ):
        answers.append(a)
        assert b.option_penny(SPY_OCC) is want, a
    assert paths[0] == f"/v2/options/contracts/{SPY_OCC}"
    assert b.outage_s() == 0  # a failed lookup is no broker outage: it never pages BROKER_UNREACHABLE
    used = b.budget.used("routine")
    assert used == len(paths)  # each read counted in the routine window
    answers.append(httpx.Response(429, headers={"retry-after": "7"}))
    assert b.option_penny(SPY_OCC) is None
    assert b.option_penny(SPY_OCC) is None and len(paths) == used + 1  # cooling down: not asked again
    full = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.LIVE,
        transport=httpx.MockTransport(h),
        budget=RateBudget(routine=1),
    )
    n = len(paths)
    assert full.option_penny(SPY_OCC) is None and len(paths) == n  # no room left for the entry's own send: not read


def test_e10_a_penny_class_entry_and_its_stop_go_out_on_the_penny_grid(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.ppind[OCC] = True
    doc = _penny_entry(r)
    t = r.trade(doc)
    assert t.penny is True and r.b.rec(t.entry_cid).limit == Decimal("1.93") and t.entry_limit == Decimal("1.93")
    r.b.fill(t.entry_cid, "1.93")
    r.gw.poll()
    assert [s.stop for s in r.b.resting_stops(OCC)] == [Decimal("1.52")]


@pytest.mark.parametrize("ppind", [False, None, "true", "unread"])
def test_e10_an_entry_is_on_the_coarse_grid_unless_ppind_was_read_as_true(tmp_path: Path, ppind: object) -> None:
    r = Rig(tmp_path)
    r.arm()
    if ppind == "unread":
        r.b.penny_unknown = 1  # a refused or failed read
    elif ppind is not None:
        r.b.ppind[OCC] = ppind
    doc = _penny_entry(r)  # never refused for want of the answer
    t = r.trade(doc)
    assert t.penny is False and r.b.rec(t.entry_cid).limit == Decimal("1.90")
    r.b.fill(t.entry_cid, "1.90")
    r.gw.poll()
    assert [s.stop for s in r.b.resting_stops(OCC)] == [Decimal("1.55")]


def test_e10_an_entry_whose_view_cannot_be_read_does_not_read_the_contract(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.ppind[OCC] = True
    r.quotes.set(OCC, "1.88", "1.98")
    r.b.fail_reads = 1  # the entry's fresh account read fails: no view
    res = r.submit(r.intent(engine="options_clone", option=True, qty=1, limit=1.93, stop=1.52, max_loss=300))
    assert res.status == "refused" and "ACCOUNT_UNREADABLE" in res.codes
    assert r.b.penny_reads == []  # a broker that does not answer is not asked again under the lock


def test_e10_the_guard_judges_the_stop_on_the_grid_the_orders_go_out_on(tmp_path: Path) -> None:
    from quantdesk_execution.risk.guard import option_stop_below_entry, option_stop_limit_fills

    # a stop one cent under a penny limit: below it on the penny grid; on the coarse grid both are 1.05/1.00
    assert option_stop_below_entry(Decimal("1.02"), Decimal("1.03"), True) is True
    assert option_stop_below_entry(Decimal("1.02"), Decimal("1.03")) is False
    # a stop-limit one cent under its stop fills on the penny grid; coarse rounds the limit down and the stop up too
    assert option_stop_limit_fills(Decimal("1.51"), Decimal("1.52"), True) is True
    assert option_stop_limit_fills(Decimal("1.54"), Decimal("1.52"), True) is False
    assert option_stop_limit_fills(Decimal("1.54"), Decimal("1.52")) is True
    for penny, want in ((True, "accepted"), (False, "refused")):
        r = Rig(tmp_path / str(penny))
        r.arm()
        r.b.ppind[OCC] = penny
        r.quotes.set(OCC, "1.01", "1.05")
        doc = r.intent(engine="options_clone", option=True, qty=1, limit=1.03, stop=1.02, max_loss=300)
        res = r.submit(doc)
        assert res.status == want, (penny, res.codes)
        assert penny or "ENTRY_STOP_NOT_BELOW" in res.codes


def test_e10_a_trade_saved_before_the_penny_field_loads_on_the_coarse_grid(tmp_path: Path) -> None:
    from quantdesk_execution.oms.trades import TradeStore

    r = Rig(tmp_path / "rig")
    r.arm()
    r.b.ppind[OCC] = True
    t = r.trade(_penny_entry(r))
    store = TradeStore(tmp_path / "trades")
    store.save(t)
    f = store.path(t.trade_id)
    assert store.load_all()[0].penny is True
    for old in ({}, {"penny": "true"}, {"penny": 1}, {"penny": None}):
        d = json.loads(f.read_text(encoding="utf-8"))
        d.pop("penny", None)
        f.write_text(json.dumps({**d, **old}), encoding="utf-8")
        assert store.load_all()[0].penny is False, old


def test_e10_one_contract_read_per_root_per_day_and_an_unknown_answer_is_asked_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    other = "ABC261204P00018000"  # another contract of the same class
    r.b.ppind = {OCC: True, other: False, SPY_OCC: True}
    assert r.gw._option_penny(OCC) is True
    assert r.gw._option_penny(other) is True  # the class's answer, not read again
    assert r.b.penny_reads == [OCC]
    r.b.penny_unknown = 1
    assert r.gw._option_penny(SPY_OCC) is False  # not known: the coarse grid, and not kept
    assert r.gw._option_penny(SPY_OCC) is True
    assert r.gw._option_penny(SPY_OCC) is True
    assert r.b.penny_reads == [OCC, SPY_OCC, SPY_OCC]
    today = r.gw.ny_date()
    r.gw.ny_date = lambda: today + dt.timedelta(days=1)  # type: ignore[method-assign]
    assert r.gw._option_penny(other) is False and r.b.penny_reads[-1] == other  # a new day asks again

    def boom(_symbol: str) -> bool | None:
        raise RuntimeError("a double that raises")

    r.b.option_penny = boom  # type: ignore[method-assign,assignment]
    assert r.gw._option_penny("XYZ261204C00010000") is False


def test_e10_a_stop_rested_after_a_restart_keeps_the_penny_grid(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.ppind[OCC] = True
    doc = _penny_entry(r)
    r.b.fill(r.trade(doc).entry_cid, "1.93")
    r.gw.poll()
    first = r.trade(doc).stop_broker_id
    assert [s.stop for s in r.b.resting_stops(OCC)] == [Decimal("1.52")]
    r.b.ppind.clear()
    r.b.penny_unknown = 100  # no fresh read could say penny now
    reads = len(r.b.penny_reads)
    r.restart()
    r.arm()
    r.b.cancel(first)  # the stop is gone: the restarted gateway rests it again
    for _ in range(3):
        r.gw.poll()
    t = r.trade(doc)
    assert t.penny is True and t.stop_broker_id != first
    assert [s.stop for s in r.b.resting_stops(OCC)] == [Decimal("1.52")]
    assert len(r.b.penny_reads) == reads  # the protective path never reads the contract


def test_e10_a_penny_trade_s_exits_and_flattens_are_priced_on_the_penny_grid(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.ppind[OCC] = True
    r.b.wash_trade = False
    doc = _penny_entry(r, qty=2, limit=0.93, stop=0.52)
    t = r.trade(doc)
    assert t.qty == 2
    r.b.fill(t.entry_cid, "0.93")
    r.gw.poll()

    def sells() -> list[Decimal | None]:
        return [x.limit for x in r.b.orders.values() if x.side == "sell" and x.type == "limit"]

    # a partial exit at a limit (left unfilled): the remainder's stop and the sell, both on the penny grid
    r.quotes.set(OCC, "1.97", "2.07")
    res = r.submit(r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.97, stop=None))
    assert res.status == "accepted", res.codes
    assert sells() == [Decimal("1.97")]
    assert [x.stop for x in r.b.orders.values() if x.type == "stop" and x.qty == 1] == [Decimal("0.52")]
    # an exit with no limit: the bid less the 5 % collar, 1.8715, rounded down on the penny grid
    res = r.submit(r.intent("exit", engine="options_clone", option=True, qty=1, otype="market", stop=None))
    assert sells()[1:] == [Decimal("1.87")]
    # a flatten: the bid less the first 0.5 % collar, 1.96015, rounded down on the penny grid
    r.kill(3)
    r.gw.poll()
    assert sells()[2:] == [Decimal("1.96")]


def test_e10_a_penny_trade_closed_on_the_broker_mark_is_priced_on_the_penny_grid(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.ppind[OCC] = True
    doc = _penny_entry(r)
    r.b.fill(r.trade(doc).entry_cid, "1.93")
    r.gw.poll()
    r.b.marks[OCC] = Decimal("1.80")
    r.quotes.set(OCC, "0", "0.05", halt_state="unknown")  # no bid, halt state unknown (F1): the mark after the bound
    r.kill(3)
    for _ in range(7):
        r.clock.t += dt.timedelta(minutes=1)
        r.beat()
        r.gw.poll()
    t = r.trade(doc)
    assert any(n[1] == "FLATTEN_ON_BROKER_MARK" for n in t.notes)
    # the mark less the widest 2 % collar, 1.764, rounded down on the penny grid (the coarse grid gives 1.75)
    assert [x.limit for x in r.b.orders.values() if x.side == "sell" and x.type == "limit"][:1] == [Decimal("1.76")]


# ---- E11 ------------------------------------------------------------------------------------------------------
def test_e11_with_the_lease_store_down_exits_and_stops_still_go_out_but_entries_do_not(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, _t = r.entered()
    r.lease_store.down = True
    r.quotes.set("XYZ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).status == "refused"
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(r.intent("exit", qty=10, limit=19.98, stop=None)).detail["flat"] is True


def test_e11_every_process_has_its_own_holder_and_a_takeover_gets_a_new_token(tmp_path: Path) -> None:
    assert holder_id() != holder_id()
    r = Rig(tmp_path)
    r.arm()
    tok = r.lease.token
    r.clock.sleep(600)  # r's lease runs out
    other = Lease(r.lease_store, "live-main", holder_id(), monotonic=lambda: r.clock().timestamp())
    assert other.acquire() and other.token == (tok or 0) + 1
    assert not r.lease.ok()


# ---- E12 ------------------------------------------------------------------------------------------------------
def test_e12_without_a_journal_nothing_arms_and_init_creates_one_once(tmp_path: Path, monkeypatch: object) -> None:
    r = Rig.__new__(Rig)
    Rig.__init__(r, tmp_path) if False else None
    r2 = Rig(tmp_path / "a")
    r2.journal.path.unlink()
    r2.init_journal = False
    r2.restart()
    r2.arm()
    assert not r2.gw.armed() and "JOURNAL_MISSING" in r2.gw.arm_refused
    import pytest

    mp = pytest.MonkeyPatch()
    mp.setenv("QD_DATA", str(tmp_path / "b"))
    mp.setenv("QD_ACCOUNT_REF", "live-main")
    try:
        assert cli.main(["init"]) == cli.OK and cli.main(["init"]) == cli.REFUSED
    finally:
        mp.undo()


# ---- E13 ------------------------------------------------------------------------------------------------------
def test_e13_a_stop_limit_traded_through_and_unfilled_for_10_s_is_replaced_by_a_plain_stop(tmp_path: Path) -> None:
    from quantdesk_execution.risk.limits import Limits

    r = Rig(tmp_path, limits=Limits(stock_stop_limit=True))
    r.arm()
    _, t = r.entered(stop_limit=18.8)
    assert r.b.orders[t.stop_broker_id].type == "stop_limit"
    r.quotes.set("ABC", "18.50", "18.70", last="18.90")  # a print through the stop; the bid alone is not enough
    r.gw.poll()
    r.clock.sleep(11)
    r.beat()
    r.gw.poll()
    stops = r.b.resting_stops("ABC")
    assert [(x.type, x.qty) for x in stops] == [("stop", 10)] and t.state == "open"
    assert not [o for o in r.b.orders.values() if o.side == "sell" and o.type in ("limit", "market")]


def test_e13_stocks_protect_with_a_plain_stop_by_default(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(stop_limit=18.8)
    assert r.b.orders[t.stop_broker_id].type == "stop"


# ---- E14 ------------------------------------------------------------------------------------------------------
def test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 16, 45, tzinfo=ET))
    r.b.nta = [{"type": "OPEXC", "symbol": OCC, "qty": "-1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    (did,) = json.loads((r.data / "deliveries.json").read_text())
    assert "OPTION_DELIVERY" in r.pages and did.startswith("dlv-20261204-")
    r.clock.t = dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET)  # Monday
    r.arm()
    r.quotes.set("ABC", "19.00", "19.02")
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert r.gw.reconcile_clean and r.b.held_qty("ABC") == 100  # never sold on its own
    assert [(s.type, s.qty) for s in r.b.resting_stops("ABC")] == [("stop", 100)]
    r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": 40, "ts": "x"}]
    for _ in range(4):
        r.gw.poll()
        r.clock.sleep(11)
        r.beat()
    assert not [o for o in r.b.orders.values() if o.type == "market"]
    assert r.b.held_qty("ABC") == 60  # the 40 asked for, once: a request is acted on a single time


def test_e14_the_0700_read_finds_the_previous_sessions_deliveries(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 7, 7, 0, tzinfo=ET))
    r.b.nta = [{"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    assert jobs.deliveries_read(r.gw, r.b, r.data) == jobs.REFUSED
    assert next(iter(json.loads((r.data / "deliveries.json").read_text()).values()))["date"] == "2026-12-04"


def test_e14_the_0700_read_after_a_friday_holiday_reads_every_date_since_the_previous_session(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 28, 7, 0, tzinfo=ET))  # Monday; Fri 25 Dec is a holiday
    read: list[dt.date] = []

    def option_events(date: dt.date) -> list[dict[str, str]]:
        read.append(date)
        return [{"type": "OPTRD", "symbol": "ABC", "qty": "100"}] if date == dt.date(2026, 12, 26) else []

    r.b.option_events = option_events  # type: ignore[method-assign]
    assert jobs.deliveries_read(r.gw, r.b, r.data) == jobs.REFUSED
    assert read == [dt.date(2026, 12, d) for d in (24, 25, 26, 27, 28)]  # Thu, Fri, Sat, Sun, Mon
    (rec,) = json.loads((r.data / "deliveries.json").read_text()).values()
    assert (rec["symbol"], rec["qty"], rec["date"]) == ("ABC", 100, "2026-12-24")  # keyed by the previous session
    assert "OPTION_DELIVERY" in r.pages


def test_e14_the_0700_read_refuses_a_previous_session_too_far_back(tmp_path: Path) -> None:
    from quantdesk_core.clock import Calendar

    r = Rig(tmp_path, now=dt.datetime(2026, 12, 28, 7, 0, tzinfo=ET))
    one = [{"date": "2026-12-14", "open": "09:30", "close": "16:00"}]
    r.market.cal = Calendar(one, dt.date(2026, 11, 23), dt.date(2026, 12, 31))
    read: list[dt.date] = []

    def option_events(date: dt.date) -> list[dict[str, str]]:
        read.append(date)
        return []

    r.b.option_events = option_events  # type: ignore[method-assign]
    assert jobs.deliveries_read(r.gw, r.b, r.data) == jobs.FAILED
    assert read == [] and "DELIVERIES_NO_CALENDAR" in r.pages


# ---- E16 / E17 / E22 ----------------------------------------------------------------------------------------------
def test_e16_a_parent_that_fills_after_the_h1_timer_has_its_oto_leg_adopted(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.poll()
    r.clock.sleep(11)
    r.beat()
    r.gw.poll()  # the timer runs out
    r.b.pending_cancel.clear()
    r.b.fill(t.entry_cid, "20.00")  # the rest fills: the OTO leg goes live
    r.gw.poll()
    leg = r.b.stop_leg(t.entry_cid)
    assert t.filled_qty == 10 and t.stop_broker_id == leg.id


def test_e17_arming_needs_the_calendar_to_cover_today(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2027, 1, 5, 10, 30, tzinfo=ET))
    r.arm()
    assert "CALENDAR_NOT_COVERED" in r.gw.arm_refused


def test_e22_a_cancel_intent_withdraws_the_entry_and_never_exits(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered(fill=False)
    res = r.submit(r.intent("cancel", target=doc["intent_id"], reason="WITHDRAW"))
    assert res.status == "accepted" and r.b.rec(t.entry_cid).status == "canceled"
    doc2, t2 = r.entered(symbol="XYZ")
    res2 = r.submit(r.intent("cancel", target=doc2["intent_id"], reason="WITHDRAW2"))
    assert res2.codes == ["NO_WORKING_ENTRY"] and t2.held == 10 and r.b.resting_stops("XYZ")


# ---- G1-G15: guards the review broke without a test going red ---------------------------------------------------
def test_g1_a_gateway_fenced_out_cannot_cancel(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    _, token, exp = r.lease_store.rows["live-main"]
    r.lease_store.rows["live-main"] = ["execution-2", token + 1, exp]
    assert r.sender.cancel(t.stop_broker_id) is False and r.b.orders[t.stop_broker_id].status == "new"


def test_g3_no_second_stop_while_the_last_one_is_unresolved(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 10_000, True
    r.gw.poll()
    r.gw.poll()
    assert len([c for c in r.outbox.legs if "-p" in c]) == 1


def test_g4_an_exit_never_sells_into_shares_already_committed_to_resting_sells(tmp_path: Path) -> None:
    from quantdesk_execution.risk.guard import exit_codes

    assert exit_codes("sell", 10, 10, 4) == ["EXIT_EXCEEDS_POSITION"] and exit_codes("sell", 6, 10, 4) == []


def test_g5_a_restart_keeps_the_sessions_disarms(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.disarm(DisarmReason.LATCH)
    r.restart()
    r.arm_record = r.arm_record  # the api still shows the same arming
    r.beat()
    r.gw.poll()
    r.gw.poll()
    assert not r.gw.armed() and "LATCH" in r.gw.disarmed


def test_g6_a_jobs_journal_never_writes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    n = len(r.journal.records())
    r.build(job=True)
    r.gw.disarm(DisarmReason.OWNER)
    assert len(r.journal.records()) == n


def test_g8_an_untradable_account_cannot_enter(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.status = "ACCOUNT_CLOSED"
    r.quotes.set("ABC", "19.99", "20.01")
    assert "ACCOUNT_NOT_TRADABLE" in r.submit(r.intent()).codes


def test_g10_every_trade_is_flat_by_the_close_minus_10_minutes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.clock.t = dt.datetime(2026, 12, 1, 15, 50, tzinfo=ET)
    r.beat()
    r.quotes.set("ABC", "19.99", "20.01")
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "SESSION_END"


def test_g11_arming_needs_the_lease(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.lease_store.rows["live-main"] = ["execution-2", 7, r.clock() + dt.timedelta(minutes=5)]
    r.arm()
    assert not r.gw.armed() and "LEASE_NOT_HELD" in r.gw.arm_refused


def test_g12_a_restored_arming_is_checked_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.restart()
    r.contracts_ok = False
    r.beat()
    r.gw.poll()
    assert not r.gw.armed() and "CONTRACT_MISMATCH" in r.gw.arm_refused


def test_g13_an_exit_never_sells_more_than_the_account_holds(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, _t = r.entered()
    r.b.pos["ABC"][0] = 6  # four shares sold by hand
    res = r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    assert res.detail["flat"] is False and "EXIT_POSITION_SHORTFALL" in r.pages
    assert not [o for o in r.b.orders.values() if o.type == "limit" and o.side == "sell" and o.qty == 10]


def test_g15_a_contract_mismatch_disarms(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.contracts_ok = False
    r.gw.poll()
    assert "CONTRACT_MISMATCH" in r.gw.disarmed


# ---- L1: the poll cadence fits the routine read pool, stream up or down ---------------------------------------------
def _rig_on_the_real_adapter(tmp_path: Path) -> tuple[Rig, RateBudget]:
    """A gateway on the real broker adapter and its real budget, the clock moved by hand."""
    r = Rig(tmp_path)
    key = SecretStr("k")
    acct = {
        "account_number": "LV12345678",
        "equity": "500",
        "last_equity": "500",
        "buying_power": "500",
        "options_buying_power": "480",
        "status": "ACTIVE",
    }

    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/account":
            return httpx.Response(200, json=acct)
        if req.url.path == "/v2/clock":
            now = r.clock().isoformat()
            return httpx.Response(200, json={"timestamp": now, "is_open": True, "next_open": now, "next_close": now})
        return httpx.Response(200, json=[])  # no open orders, no positions

    broker = verified_adapter(
        key, key, Environment.LIVE, transport=httpx.MockTransport(h), monotonic=lambda: r.clock().timestamp()
    )
    r.gw.b = broker
    return r, broker.budget


def _minute_of_polls(tmp_path: Path, wait_s: float) -> tuple[int, int, int]:
    """One minute of gateway polls `wait_s` apart. Returns (polls, the most routine reads the budget held in its
    one-minute window plus those it refused, reads it refused)."""
    r, budget = _rig_on_the_real_adapter(tmp_path)
    polls, peak = 0, 0
    while polls * wait_s < 60.0:
        r.gw.poll()
        polls += 1
        peak = max(peak, budget.used("routine"))  # the budget's own one-minute window
        r.clock.sleep(wait_s)
    return polls, peak + budget.refused, budget.refused


@pytest.mark.parametrize("stream_healthy", [True, False])
def test_l1_a_minute_of_polls_fits_the_routine_read_pool_stream_up_or_down(
    tmp_path: Path, stream_healthy: bool
) -> None:
    wait_s = cli.poll_wait_s(stream_healthy)
    per_poll = 3  # account, open orders, positions (gateway._view); the measured minute below must agree
    asked = 60.0 / wait_s * per_poll + 60.0 / CLOCK_EVERY_S  # polls a minute x reads a poll, and the broker clock
    assert asked <= ROUTINE_PER_MIN, f"{asked:.0f} routine reads a minute; the pool is {ROUTINE_PER_MIN}"
    polls, reads, refused = _minute_of_polls(tmp_path, wait_s)
    assert (polls, reads, refused) == (60.0 / wait_s, asked, 0)  # counted by the real adapter's real budget


def test_l1_the_stream_down_wait_is_never_shorter_than_the_stream_up_wait() -> None:
    assert cli.poll_wait_s(False) >= cli.poll_wait_s(True) == cli.POLL_STREAM_UP_S == 2.0
    assert cli.poll_wait_s(False) == cli.POLL_STREAM_DOWN_S


def test_l1_the_stream_up_poll_takes_92_of_the_100_routine_reads(tmp_path: Path) -> None:
    polls, reads, refused = _minute_of_polls(tmp_path, cli.POLL_STREAM_UP_S)
    assert (polls, reads, refused, ROUTINE_PER_MIN) == (30, 92, 0, 100)


@pytest.mark.parametrize("stream_healthy", [True, False])
def test_l1_a_minute_of_the_serve_loop_waits_the_poll_wait_after_every_poll_and_no_read_is_refused(
    tmp_path: Path, stream_healthy: bool
) -> None:
    """The loop the gateway runs (`serve_loop`), on the real adapter and budget, for one minute of the hand-moved
    clock: every wait it asks for is `poll_wait_s`, and the routine pool refuses nothing."""
    r, budget = _rig_on_the_real_adapter(tmp_path)
    stop, waits, polls = threading.Event(), [], []

    def wait(seconds: float) -> None:
        waits.append(seconds)
        r.clock.sleep(seconds)
        if sum(waits) >= 60.0 or len(waits) >= 200:  # one minute; the count ends a loop that does not wait at all
            stop.set()

    def poll() -> None:
        r.gw.poll()
        polls.append(budget.used("routine"))

    cli.serve_loop(
        stop,
        wait,
        poll=poll,
        tick=lambda: None,
        stream_healthy=lambda: stream_healthy,
        log=lambda *_a, **_k: None,
        monotonic=lambda: r.clock().timestamp(),
    )
    assert set(waits) == {cli.poll_wait_s(stream_healthy)}
    assert (len(polls), len(waits), budget.refused) == (30, 30, 0)
    assert max(polls) <= ROUTINE_PER_MIN


def test_l1_the_serve_loop_ticks_first_and_then_once_a_minute_and_outlives_a_failing_poll() -> None:
    stop, now, waits, seen, logged = threading.Event(), [1000.0], [], [], []
    healthy = iter([True, False, True] + [True] * 100)

    def wait(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds
        if len(waits) == 62:
            stop.set()

    def poll() -> None:
        seen.append("poll")
        if seen.count("poll") == 3:
            raise RuntimeError("the broker is away")

    cli.serve_loop(
        stop,
        wait,
        poll=poll,
        tick=lambda: seen.append(f"tick@{now[0] - 1000.0:.0f}"),
        stream_healthy=lambda: next(healthy),
        log=lambda event, **kw: logged.append((event, kw)),
        monotonic=lambda: now[0],
    )
    assert seen.count("poll") == 62  # the failing poll did not end the loop
    assert [x for x in seen if x != "poll"] == ["tick@0", "tick@60", "tick@120"]  # first pass, then TICK_S apart
    assert logged == [("poll_failed", {"error": "RuntimeError"})]
    assert waits[:3] == [cli.POLL_STREAM_UP_S, cli.POLL_STREAM_DOWN_S, cli.POLL_STREAM_UP_S]  # also after the failure
    assert cli.TICK_S == 60.0


def test_l1_the_serve_loop_waits_on_stop_itself_so_one_poll_runs_before_a_stop_half_a_second_later() -> None:
    stop, polls = threading.Event(), []

    def poll() -> None:
        polls.append(1)
        if len(polls) == 1:
            threading.Timer(0.5, stop.set).start()
        if len(polls) >= 50:  # a loop that does not wait ends here, not never
            stop.set()

    t0 = time.monotonic()
    cli.serve_loop(stop, poll=poll, tick=lambda: None, stream_healthy=lambda: False, log=lambda *_a, **_k: None)
    assert len(polls) == 1  # the 2 s wait was under way when stop was set
    assert time.monotonic() - t0 < 1.9  # and setting stop ended it: no full wait is served out


def test_l1_the_serve_loop_does_not_poll_once_stop_is_set() -> None:
    stop, calls = threading.Event(), []
    stop.set()
    cli.serve_loop(
        stop,
        lambda _s: calls.append("wait"),
        poll=lambda: calls.append("poll"),
        tick=lambda: calls.append("tick"),
        stream_healthy=lambda: True,
        log=lambda *_a, **_k: None,
    )
    assert calls == []


def test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`main(["serve"])` as it is wired: the loop is given no wait of its own, so it waits on the stop event for
    `poll_wait_s`; its poll is the gateway's poll and the health file, its tick the publish."""
    from types import SimpleNamespace

    from quantdesk_execution import api_client, http_api, runtime
    from quantdesk_execution.broker import stream

    ran: list[str] = []
    stops: list[threading.Event] = []

    def gw_poll() -> None:
        ran.append("poll")
        if ran.count("poll") > 3:  # a loop wired to another wait is still ended, and the test fails below
            stops[0].set()

    gw = SimpleNamespace(
        poll=gw_poll,
        stream_healthy=False,
        on_trade_update=None,
        on_stream_state=None,
        j=SimpleNamespace(healthy=True, seq=0, backlog=[]),
    )
    secrets = SimpleNamespace(
        qd_engine_keys=SecretStr("{}"),
        qd_publish_key=SecretStr("k"),
    )
    published = threading.Event()
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.setenv("QD_ACCOUNT_REF", "live-main")
    broker = SimpleNamespace(verify_account=lambda: True, account_refused=(), env=Environment.LIVE)  # QD-DEC-0005
    monkeypatch.setattr(core_config, "read_broker_keys", lambda _env: (SecretStr("k"), SecretStr("k")))
    monkeypatch.setattr(runtime, "build", lambda *_a, **_k: (gw, broker, secrets, None))
    monkeypatch.setattr(stream, "TradeUpdatesStream", lambda *_a, **_k: SimpleNamespace(run=lambda _stop: None))
    monkeypatch.setattr(http_api.EngineKeys, "parse", lambda _s: None)
    monkeypatch.setattr(
        http_api,
        "Server",
        lambda *_a: SimpleNamespace(start=lambda: ran.append("http"), stop=lambda: ran.append("http_stop")),
    )
    monkeypatch.setattr(api_client, "ApiClient", lambda *_a: None)
    monkeypatch.setattr(jobs, "dead_mans_switch", lambda *_a: None)
    monkeypatch.setattr(jobs, "write_health", lambda *_a: ran.append("health"))

    def publish(*_a: object, **_k: object) -> jobs.Published:
        published.set()
        return jobs.Published(0)

    monkeypatch.setattr(jobs, "publish", publish)
    monkeypatch.setattr("signal.signal", lambda *_a: None)
    real, given, waits, healthy = cli.serve_loop, [], [], []

    def loop(stop: threading.Event, *args: object, **kwargs: Any) -> None:
        given.append((args, sorted(kwargs)))
        stops.append(stop)
        healthy.append(kwargs["stream_healthy"]())
        gw.stream_healthy = True
        healthy.append(kwargs["stream_healthy"]())
        gw.stream_healthy = False

        me = threading.current_thread()

        def wait(timeout: float | None = None) -> bool:
            if threading.current_thread() is me:  # the loop's own wait; the publisher's threads wait on it too
                waits.append(timeout)
            stop.set()
            return True

        stop.wait = wait  # type: ignore[method-assign]
        real(stop, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cli, "serve_loop", loop)
    assert cli.main(["serve"]) == cli.OK
    assert given == [((), ["log", "poll", "stream_healthy", "tick"])]  # no wait and no clock of its own
    assert waits == [cli.POLL_STREAM_DOWN_S] == [cli.poll_wait_s(False)]  # the stop event's wait, for the poll wait
    assert healthy == [False, True]  # the gateway's own reading of the stream, read each time
    assert ran == ["http", "poll", "health", "http_stop"] and published.wait(2)
