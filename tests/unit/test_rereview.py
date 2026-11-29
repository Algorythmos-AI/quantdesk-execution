"""Named tests for the re-review (engine contract A, behaviours B, partial fixes C, stack-run D5) and for the guards
the re-reviewer broke without a red test. Each is in scripts/red_green.py."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.alpaca import AlpacaBroker, order_body
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget
from quantdesk_execution.lease.lease import SAFETY_MARGIN_S
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.protect.orders import stop_request
from quantdesk_execution.types import AssetClass, OrderRequest, StopLoss


def _opt(r: Rig) -> Any:
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    return doc, r.trade(doc)


# ---- A: the engine contract -----------------------------------------------------------------------------------
def test_a1_an_exit_intent_shows_its_own_legs_and_fills(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.fill_sells_when_sleeping("ABC")
    x = r.intent("exit", qty=10, limit=19.98, stop=None)
    r.submit(x)
    v = r.gw.intent_view(x["intent_id"], "gap_hunter")
    assert v is not None and [(leg["kind"], leg["filled_qty"]) for leg in v["legs"]] == [("exit", 10)]
    assert v["filled_qty"] == 10 and v["status"] == "accepted"


def test_a1_the_entry_record_names_its_protective_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered()
    v = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert v is not None and v["stop_order_id"] == t.stop_broker_id
    assert any(leg["broker_order_id"] == t.stop_broker_id and leg["kind"] == "protect" for leg in v["legs"])


def test_a2_a_refused_intent_reposted_is_refused_again_with_the_same_reason(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.kill(1)
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent()
    first = r.submit(doc)
    assert first.status == "refused" and "KILL_1" in first.codes
    (r.control / "ROOT").unlink()
    assert r.submit(doc).status == "refused" and r.submit(doc).codes == first.codes
    r.restart()
    assert r.submit(doc).status == "refused" and not r.b.placed  # after a restart too


def test_a3_protect_at_an_unchanged_level_is_already_protected(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    res = r.submit(r.intent("protect", stop=19.0, reason="KEEP"))
    assert res.status == "already_protected" and len(r.b.placed) == 1


def test_a4_an_exit_with_reason_dne_expiry_sends_do_not_exercise(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _opt(r)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    r.submit(r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="DNE_EXPIRY"))
    assert r.b.dne == [OCC]


def test_a5_kill_state_is_an_integer(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.engine_state("gap_hunter")["kill_state"] == 0
    r.kill(2)
    assert r.gw.engine_state("gap_hunter")["kill_state"] == 2


# ---- C-E5: an entry refused 4xx but placed -------------------------------------------------------------------------
def test_e5_an_entry_refused_403_but_placed_is_resolved_by_id_and_the_engine_hears_503_until_known(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "403_placed", 2, True
    doc = r.intent()
    assert r.submit(doc).status == "unknown"
    r.b.rec(r.trade(doc).entry_cid).hidden = False
    r.gw.poll()
    assert r.submit(doc).status == "duplicate" and r.trade(doc).state == "entering"


def test_e5_a_lookup_that_finds_other_terms_is_not_evidence(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent()
    cid = doc["intent_id"] + "-e0"
    r.b.place(OrderRequest(cid, "ABC", "buy", 3, "limit", "day", AssetClass.STOCK, limit_price=Decimal("1.00")))
    r.submit(doc)
    assert r.outbox.legs[cid].state is not S.WORKING


# ---- B: behaviours -----------------------------------------------------------------------------------------------
def test_bb_no_market_order_while_the_halt_state_is_only_unknown(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.99", "20.01", halt_state="unknown")
    r.kill(3)
    for _ in range(6):
        r.clock.sleep(61)
        r.beat()
        r.gw.poll()
    assert not [o for o in r.b.orders.values() if o.type in ("market", "limit") and o.side == "sell"]
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"


def test_bb_repeated_sell_refusals_page_once_and_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    real = r.b.place

    def refuse_limits(req: OrderRequest) -> Any:
        if req.type == "limit" and req.side == "sell":
            from quantdesk_execution.broker.base import BrokerRejected

            raise BrokerRejected(403, "no")
        return real(req)

    r.b.place = refuse_limits  # type: ignore[method-assign]
    for i in range(5):
        r.submit(r.intent("exit", qty=10, limit=19.9 - i / 100, stop=None, reason=f"X{i}"))
    assert t.sell_blocked and r.pages.count("SELL_REFUSED_REPEATEDLY") == 1 and t.sell_refusals == 3
    assert r.b.resting_stops("ABC")  # protected throughout


def test_bc_the_close_only_window_ends_10_s_before_the_row_can_be_taken(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.lease_store.down = True
    r.clock.sleep(120 - SAFETY_MARGIN_S + 1)
    from quantdesk_execution.lease.lease import LeaseError

    with pytest.raises(LeaseError):
        r.lease.assert_may_reduce()


def test_bc_the_lease_holder_cannot_be_set_from_the_environment() -> None:
    from quantdesk_execution.config import Settings

    a = Settings.from_environ({"QD_HOLDER": "execution"})
    assert a.holder != "execution" and "." in a.holder


def test_bd_a_stale_view_never_sells_what_a_fresh_read_says_is_gone(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.pos["ABC"][0] = 0  # closed by hand in the app
    r.b.cancel(t.stop_broker_id)
    r.b.fail_reads = 1  # this poll's view fails: the 30 s old one says 10 shares
    r.kill(3)
    r.gw.poll()
    assert not [o for o in r.b.orders.values() if o.side == "sell" and o.type in ("limit", "market")]


def test_be_a_stop_limit_with_only_a_bid_through_its_stop_is_left_alone(tmp_path: Path) -> None:
    from quantdesk_execution.risk.limits import Limits

    r = Rig(tmp_path, limits=Limits(stock_stop_limit=True))
    r.arm()
    _, t = r.entered(stop_limit=18.8)
    leg = t.stop_broker_id
    r.quotes.set("ABC", "18.90", "19.10")  # the bid dips under the stop in a wide spread; no trade there
    for _ in range(3):
        r.clock.sleep(11)
        r.beat()
        r.gw.poll()
    assert r.b.orders[leg].status == "new"


def test_bf_reads_can_never_use_the_protective_window_and_relays_have_their_own() -> None:
    b = RateBudget(routine=2, protective=2, relay=1, monotonic=lambda: 0.0)
    b.take("routine")
    b.take("routine")
    with pytest.raises(BudgetExhausted):
        b.take("routine")
    b.take("protect")
    b.take("protect")
    b.take("relay")
    with pytest.raises(BudgetExhausted):
        b.take("relay")
    c = RateBudget(routine=1, protective=1, relay=5, monotonic=lambda: 0.0)
    for _ in range(5):
        c.take("relay")
    c.take("protect")  # relays never touched the protective window


def test_bf_a_kill_3_flatten_sends_one_sell_per_position_per_poll(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.entered(symbol="XYZ")
    r.quotes.set("ABC", "19.99", "20.01")
    r.quotes.set("XYZ", "19.99", "20.01")
    r.kill(3)
    before = len(r.b.placed)
    r.gw.poll()
    sells = [c for c in r.b.placed[before:] if "-f" in c]
    assert len(sells) == 2


def test_bf_a_poll_never_holds_the_lock_across_broker_calls_for_more_than_5_s(tmp_path: Path) -> None:
    from quantdesk_execution.oms.manager import OmsConfig

    r = Rig(tmp_path, cfg=OmsConfig(sell_timeout_s=30.0, poll_s=0.5))
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.99", "20.01")
    r.kill(3)
    start = r.clock()
    r.gw.poll()
    assert (r.clock() - start).total_seconds() <= 5.5 and t.state == "exiting"  # the sell keeps working


# ---- C: partial fixes ----------------------------------------------------------------------------------------------
def test_e2_page_keys_carry_the_new_york_date() -> None:
    from quantdesk_execution.runtime import page_key

    assert (
        page_key("PROTECT_MISSING_T1", dt.datetime(2026, 12, 2, 3, 0, tzinfo=dt.UTC)) == "protect_missing_t1:2026-12-01"
    )


def test_e4_the_oto_leg_of_a_live_entry_is_never_cancelled_as_excess(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", qty=4)
    real = r.b.positions
    r.b.positions = lambda: []  # type: ignore[method-assign]
    r.b.slow_cancel = True
    for _ in range(3):
        r.gw.poll()
    r.b.positions = real  # type: ignore[method-assign]
    assert (
        r.b.stop_leg(t.entry_cid).status in ("held", "canceled")
        and "EXCESS_SELLS_CANCELLED" not in r.gw.reconcile_codes
    )


def test_e24_a_deposit_before_arming_does_not_mask_a_loss(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.b.flows = Decimal(1000)  # deposited this morning
    r.b.equity = Decimal(100400)  # equity up 400 only because of the deposit: a 600 loss
    r.arm()
    assert "LATCH" in r.gw.disarmed


def test_d5_reads_back_off_when_the_broker_is_unreachable_and_page_after_60_s() -> None:
    t = {"now": 0.0}
    calls: list[str] = []

    def h(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        raise httpx.ConnectError("down")

    b = AlpacaBroker(
        SecretStr("k"), SecretStr("s"), Environment.LIVE, transport=httpx.MockTransport(h), monotonic=lambda: t["now"]
    )
    for _ in range(60):  # one read a second for a minute
        with pytest.raises(TransportError):
            b.account()
        t["now"] += 1.0
    assert len(calls) <= 7  # 2, 4, 8, 16, 32 s back-off: a handful of connections, not 60
    assert b.outage_s() >= 59 and b.budget.used("routine") >= len(calls) - 1  # failed attempts are counted


def test_d5_the_gateway_pages_a_broker_outage_past_60_s(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.outage_s = lambda: 61.0  # type: ignore[attr-defined]
    r.gw.poll()
    assert "BROKER_UNREACHABLE" in r.pages


# ---- the guards the re-review broke without a red test ------------------------------------------------------------
def test_g_e1_the_stop_is_sized_to_what_is_actually_held(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.pos["ABC"][0] = 7
    r.b.cancel(t.stop_broker_id)
    r.gw.poll()
    assert [s.qty for s in r.b.resting_stops("ABC")] == [7]


def test_g_e3_a_view_older_than_30_s_is_never_used(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.clock.sleep(31)
    r.beat()
    r.b.fail_reads = 99
    r.gw.poll()
    assert not r.b.resting_stops("ABC") and "BROKER_VIEW_STALE" in r.pages


def test_g_e3_the_resolver_looks_up_at_most_5_legs_a_minute(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.lookup_lag, r.b.hide_new = 10_000, True
    for i in range(8):
        r.quotes.set(f"S{i}", "9.99", "10.01")
        r.b.fail_next_place = "lost_response"
        r.submit(r.intent(symbol=f"S{i}", limit=10.0, stop=9.5, engine="gap_hunter" if i % 2 else "options_clone"))
    r.b.calls.clear()
    r.gw.poll()
    assert r.oms.s.resolver._recent.__len__() <= 5


def test_g_e8_an_unreadable_entitlement_is_not_ok() -> None:
    from quantdesk_execution.quotes import MarketData

    md = MarketData("http://market-data:8081", transport=httpx.MockTransport(lambda req: httpx.Response(503)))
    assert md.entitlement_ok() is False


def test_g_e10_a_given_up_trade_tries_one_close_a_minute(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _opt(r)
    r.b.fill(t.entry_cid, "2.00")
    r.b.refuse_stop_types = {"stop"}
    for _ in range(6):
        r.gw.poll()
    sells = [c for c in r.b.placed if "-f" in c or "-x" in c]
    assert len(sells) <= 1


def test_g_e12_a_torn_journal_starts_close_only(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.journal.path.write_bytes(r.journal.path.read_bytes() + b'{"torn":')
    r.restart()
    assert not r.journal.healthy and r.journal.problems


def test_g_e13_a_halted_quote_never_replaces_a_stop_limit(tmp_path: Path) -> None:
    from quantdesk_execution.risk.limits import Limits

    r = Rig(tmp_path, limits=Limits(stock_stop_limit=True))
    r.arm()
    _, t = r.entered(stop_limit=18.8)
    leg = t.stop_broker_id
    r.quotes.set("ABC", "18.50", "18.70", last="18.90", halted=True)
    for _ in range(3):
        r.clock.sleep(11)
        r.beat()
        r.gw.poll()
    assert r.b.orders[leg].status == "new"


def test_g_e14_a_short_delivery_is_never_touched(tmp_path: Path) -> None:
    import json

    r = Rig(tmp_path)
    (r.data / "deliveries.json").write_text(
        json.dumps({"dlv-20261130-0001": {"symbol": "ABC", "qty": -100, "date": "2026-11-30"}})
    )
    r.b.pos["ABC"] = [-100, Decimal(20), AssetClass.STOCK]
    r.arm()
    r.gw.poll()
    assert "SHORT_DELIVERY" in r.pages and not r.b.placed


def test_g_e16_a_late_leg_is_adopted_only_while_it_can_fill(tmp_path: Path) -> None:
    from quantdesk_execution.broker import statuses

    assert not statuses.can_fill("canceled") and statuses.can_fill("new")
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.poll()
    r.clock.sleep(11)
    r.beat()
    r.gw.poll()
    r.b.pending_cancel.clear()
    r.b.fill(t.entry_cid, "20.00")
    r.b.stop_leg(t.entry_cid).status = "canceled"  # the leg is already gone
    r.gw.poll()
    assert t.stop_broker_id != r.b.stop_leg(t.entry_cid).id


def test_g_e18_a_disarm_is_written_to_its_own_file(tmp_path: Path) -> None:
    import json

    r = Rig(tmp_path)
    r.arm()
    r.gw.disarm("LATCH")
    assert "LATCH" in json.loads((r.data / "disarms.json").read_text())["codes"]


def test_g_e19_protective_stop_limits_round_their_limit_down() -> None:
    body = order_body(
        OrderRequest(
            "c",
            "ABC",
            "buy",
            1,
            "limit",
            "day",
            AssetClass.STOCK,
            limit_price=Decimal(20),
            stop_loss=StopLoss(Decimal("19.00"), Decimal("18.805")),
        )
    )
    assert body["stop_loss"]["limit_price"] == "18.80"
    req = stop_request("c", "ABC", 1, AssetClass.STOCK, Decimal("19.00"), Decimal("18.805"))
    assert req.limit_price == Decimal("18.80")


def test_g_e20_qty_available_bounds_a_sell(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, _t = r.entered()
    real = r.b.position

    def short_available(sym: str) -> Any:
        p = real(sym)
        return None if p is None else p.__class__(p.symbol, p.qty, 6, p.avg_entry_price, p.asset_class, p.current_price)

    r.b.position = short_available  # type: ignore[method-assign,assignment]
    r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    assert [o.qty for o in r.b.orders.values() if o.type == "limit" and o.side == "sell"] == [6]


def test_g_e21_a_refused_send_is_looked_up_once_by_id(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.refuse_stop_types = {"stop"}
    r.b.calls.clear()
    r.gw.poll()
    assert r.b.calls.get("get_by_client_id", 0) >= 1  # E21: one lookup by id after the refusal
    assert any("-p" in c for c in r.outbox.legs)


def test_g_e22_a_cancel_from_another_engine_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, _ = r.entered(fill=False)
    res = r.submit(r.intent("cancel", engine="options_clone", target=doc["intent_id"], reason="WD"))
    assert res.codes == ["NO_SUCH_INTENT"], res.codes


def test_g_e23_the_internal_engine_never_trips_the_correlated_latch(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    t.engine = "execution"
    t.sells = {"b-x": ["10", "10.00"]}  # a big realised loss on an internal trade
    r.gw.poll()
    assert "LATCH" not in r.gw.disarmed


def test_g_e25_the_live_key_client_trusts_nothing_from_the_environment() -> None:
    b = AlpacaBroker(
        SecretStr("k"), SecretStr("s"), Environment.LIVE, transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    assert b._c._trust_env is False


def test_g_e26_lease_queries_carry_a_statement_timeout() -> None:
    from quantdesk_execution.lease.lease import PostgresLeaseStore

    seen: list[str] = []

    class Conn:
        closed = False

        def execute(self, sql: str, params: Any = None) -> Any:
            seen.append(sql)

            class R:
                def fetchone(self) -> Any:
                    return (True,) if "advisory" in sql else (1, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))

            return R()

    PostgresLeaseStore(Conn).acquire("live-main", "h", dt.timedelta(minutes=2))
    assert any("statement_timeout" in x for x in seen)
