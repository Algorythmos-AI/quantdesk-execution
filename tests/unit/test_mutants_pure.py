"""Behaviour pins for the pure modules, written against the mutation survivors of CI run 47608762640: the tick grid,
order statuses, expiry-day times, static limits, the margin and sizing arithmetic, the order builders, the leg state
machine and the trade record. Each test asserts the exact boundary, code, field or value a surviving mutant changed."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET, is_expiry_day, occ_expiry

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.ticks import CENT, DIME, NICKEL, SUB, increment, on_tick, to_tick
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.outbox.machine import IllegalTransition, S, from_broker, step
from quantdesk_execution.protect.orders import collared_sell_price, sell_request, stop_request
from quantdesk_execution.protect.stocks import entry_request, stop_leg
from quantdesk_execution.reconcile.expiry import expiring_today, past
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.risk.margin import margin_codes
from quantdesk_execution.risk.sizing import Size, SizeInputs, loss_per_unit, size
from quantdesk_execution.types import Account, AssetClass, BrokerOrder, Position, Quote

D = Decimal
STOCK, OPTION = AssetClass.STOCK, AssetClass.OPTION
OCC = "ABC261204C00020000"  # expires Friday 2026-12-04
NY_NOON = dt.datetime(2026, 12, 4, 12, 0, tzinfo=ET)


def order(**over: Any) -> BrokerOrder:
    base: dict[str, Any] = {
        "id": "o1",
        "client_order_id": "c1",
        "symbol": "ABC",
        "side": "sell",
        "qty": 10,
        "filled_qty": 0,
        "type": "stop",
        "limit_price": None,
        "stop_price": D("19.00"),
        "tif": "gtc",
        "status": "new",
    }
    base.update(over)
    return BrokerOrder(**base)


# ---- broker.ticks -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "ac", "want"),
    [
        (D("2.99"), OPTION, NICKEL),
        (D(3), OPTION, DIME),  # the dime grid starts AT $3
        (D(5), OPTION, DIME),
        (D("0.9999"), STOCK, SUB),
        (D(1), STOCK, CENT),  # the penny grid starts AT $1
        (D(20), STOCK, CENT),
    ],
)
def test_the_increment_changes_exactly_at_three_dollars_for_options_and_one_dollar_for_stocks(
    price: Decimal, ac: AssetClass, want: Decimal
) -> None:
    assert increment(price, ac) == want


@pytest.mark.parametrize(
    ("price", "ac", "penny", "want"),
    [
        (D("2.99"), OPTION, True, CENT),
        (D(3), OPTION, True, NICKEL),  # the nickel grid of a penny class starts AT $3
        (D(5), OPTION, True, NICKEL),
        (D("2.99"), OPTION, False, NICKEL),
        (D("2.99"), OPTION, 1, NICKEL),  # only the bool True is a penny class
        (D("2.99"), OPTION, "true", NICKEL),
        (D(1), STOCK, True, CENT),  # a stock ignores it
        (D("0.9999"), STOCK, True, SUB),
    ],
)
def test_the_penny_class_grid_changes_at_three_dollars_and_only_for_a_bool_true(
    price: Decimal, ac: AssetClass, penny: object, want: Decimal
) -> None:
    assert increment(price, ac, penny) == want  # type: ignore[arg-type]
    assert on_tick(want, ac, penny) is True  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [D(0), D("-1"), D("Infinity"), D("NaN"), 20.0, "20", None])
def test_to_tick_refuses_anything_but_a_positive_finite_decimal_with_one_message(bad: object) -> None:
    with pytest.raises(ValueError, match=r"^a price must be a positive Decimal$"):
        to_tick(bad, STOCK, "up")  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["UP", "Down", "dwn", "", None, 1])
@pytest.mark.parametrize("ac", [STOCK, OPTION])
def test_to_tick_refuses_a_direction_that_is_not_up_or_down(bad: object, ac: AssetClass) -> None:
    with pytest.raises(ValueError, match=r'^a direction is "up" or "down"$'):
        to_tick(D("1.52"), ac, bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("price", "ac", "direction", "want"),
    [
        (D("0.00001"), STOCK, "down", SUB),  # rounding down to zero gives the smallest increment, never 0
        (D("0.01"), OPTION, "down", NICKEL),
        (D("0.00001"), STOCK, "up", SUB),
        (D("0.1234"), STOCK, "down", D("0.1234")),
        (D("20.123"), STOCK, "up", D("20.13")),
        (D("1.52"), OPTION, "down", D("1.50")),
        (D("3.11"), OPTION, "up", D("3.20")),
    ],
)
def test_to_tick_never_returns_zero_and_rounds_in_the_named_direction(
    price: Decimal, ac: AssetClass, direction: str, want: Decimal
) -> None:
    assert to_tick(price, ac, direction) == want  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("price", "ac", "want"),
    [
        (D("20.01"), STOCK, True),
        (D("20.015"), STOCK, False),
        (D("0.1234"), STOCK, True),
        (D("0.12345"), STOCK, False),
        (D("1.05"), OPTION, True),
        (D("1.01"), OPTION, False),
        (D("3.10"), OPTION, True),
        (D("3.05"), OPTION, False),  # a nickel is not on the dime grid from $3
    ],
)
def test_on_tick_is_the_remainder_against_the_price_s_own_grid(price: Decimal, ac: AssetClass, want: bool) -> None:
    assert on_tick(price, ac) is want


# ---- broker.statuses ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("filled", "want"), [(10, False), (9, True), (0, True)])
def test_a_resting_stop_needs_a_remaining_quantity_of_at_least_one(filled: int, want: bool) -> None:
    assert statuses.is_resting_protection(order(filled_qty=filled)) is want


# ---- reconcile.expiry ---------------------------------------------------------------------------------------------


def test_expiring_today_takes_only_long_option_positions_of_today_s_expiry() -> None:
    from doubles.rig import calendar

    cal = calendar()
    today = dt.date(2026, 12, 4)
    long = Position(OCC, 1, 1, D(2), OPTION)
    flat = Position(OCC, 0, 0, D(2), OPTION)
    later = Position("ABC261218C00020000", 1, 1, D(2), OPTION)
    stock = Position("ABC", 10, 10, D(20), STOCK)
    asked: list[str] = []

    def expires_today(occ: str) -> bool:
        asked.append(occ)
        return is_expiry_day(occ_expiry(occ), today, cal)

    assert expiring_today([flat, later, stock, long], expires_today) == [long]
    assert asked == [later.symbol, long.symbol]  # only a long option position is asked about


@pytest.mark.parametrize(
    ("now", "hhmm", "want"),
    [
        (dt.datetime(2026, 12, 4, 19, 30, tzinfo=dt.UTC), "14:30", True),  # exactly 14:30 New York
        (dt.datetime(2026, 12, 4, 19, 29, 59, tzinfo=dt.UTC), "14:30", False),
        (dt.datetime(2026, 12, 5, 2, 0, tzinfo=dt.UTC), "14:30", True),  # 21:00 New York on the 4th, not the 5th
        (dt.datetime(2026, 12, 5, 2, 0, tzinfo=dt.UTC), "23:00", False),
        (dt.datetime(2026, 12, 4, 14, 55, tzinfo=ET), "14:55", True),
    ],
)
def test_past_compares_against_the_new_york_date_of_the_instant(now: dt.datetime, hhmm: str, want: bool) -> None:
    assert past(now, hhmm) is want


# ---- risk.limits --------------------------------------------------------------------------------------------------


def test_the_option_and_stock_limits_are_picked_by_the_option_flag() -> None:
    lim = Limits()
    assert (lim.max_quote_age_s(True), lim.max_quote_age_s(False)) == (5.0, 2.0)
    assert (lim.max_spread_pct(True), lim.max_spread_pct(False)) == (D(15), D("0.5"))
    assert (lim.collar_pct(True), lim.collar_pct(False)) == (D(10), D("1.0"))


# ---- risk.margin --------------------------------------------------------------------------------------------------


def acct(**over: Decimal | None) -> Account:
    f: dict[str, Decimal | None] = {"equity": D(1000), "bp": D(10000), "obp": D(10000), "mm": D(0), "last": D(0)}
    f.update(over)
    equity, bp, obp = f["equity"], f["bp"], f["obp"]
    assert equity is not None and bp is not None and obp is not None
    return Account(
        "LV1",
        equity,
        equity,
        bp,
        obp,
        False,
        False,
        "ACTIVE",
        maintenance_margin=f["mm"],
        last_maintenance_margin=f["last"],
    )


@pytest.mark.parametrize(
    ("a", "option"),
    [
        (acct(mm=None), False),
        (acct(last=None), False),
        (acct(mm=D(-1)), False),
        (acct(last=D(-1)), False),
        (acct(bp=D(-1)), False),  # a stock reads buying_power
        (acct(obp=D(-1)), True),  # an option reads options_buying_power
    ],
)
def test_a_missing_or_negative_margin_field_is_unreadable_not_a_deficit(a: Account, option: bool) -> None:
    assert margin_codes(a, option, D(100), D(1)) == ["MARGIN_UNREADABLE"]


def test_a_negative_field_on_the_other_asset_class_s_buying_power_is_not_read() -> None:
    assert margin_codes(acct(obp=D(-1)), False, D(1), D(1)) == []
    assert margin_codes(acct(bp=D(-1)), True, D(1), D(1)) == []


def test_zero_buying_power_is_readable_and_a_deficit_once_there_is_a_cost() -> None:
    assert margin_codes(acct(bp=D(0)), False, D(1), D(1)) == ["MARGIN_DEFICIT"]


@pytest.mark.parametrize(
    ("a", "option", "cost", "rate", "reserved_req", "reserved_cost", "want"),
    [
        # the excess (equity - mm - reserved) at exactly zero is not a deficit
        (acct(equity=D(1000), mm=D(1000)), False, D(0), D(1), D(0), D(0), []),
        (acct(equity=D(1000), mm=D(1000)), False, D("0.01"), D(1), D(0), D(0), ["MARGIN_DEFICIT"]),
        # equity equal to the previous close's requirement is not a deficit; below it is
        (acct(equity=D(1000), last=D(1000)), False, D(0), D(1), D(0), D(0), []),
        (acct(equity=D(1000), last=D("1000.01")), False, D(0), D(1), D(0), D(0), ["MARGIN_DEFICIT"]),
        # an option adds its whole premium: excess 100 - 100 = 0 passes, 99 does not
        (acct(equity=D(1000), mm=D(900)), True, D(100), D("0.5"), D(0), D(0), []),
        (acct(equity=D(1000), mm=D(901)), True, D(100), D("0.5"), D(0), D(0), ["MARGIN_DEFICIT"]),
        # a stock adds cost x the maintenance rate: 100 x 0.5 = 50 against an excess of 50 passes, 49 does not
        (acct(equity=D(1000), mm=D(950)), False, D(100), D("0.5"), D(0), D(0), []),
        (acct(equity=D(1000), mm=D(951)), False, D(100), D("0.5"), D(0), D(0), ["MARGIN_DEFICIT"]),
        # working entries' requirement is taken off the excess first
        (acct(equity=D(1000), mm=D(900)), True, D(100), D(1), D(1), D(0), ["MARGIN_DEFICIT"]),
        # cost plus the working entries' cost against buying power: 60 + 50 > 100 is a deficit, 60 + 40 is not
        (acct(bp=D(100)), False, D(60), D(1), D(0), D(50), ["MARGIN_DEFICIT"]),
        (acct(bp=D(100)), False, D(60), D(1), D(0), D(40), []),
    ],
)
def test_the_margin_deficit_boundaries(
    a: Account,
    option: bool,
    cost: Decimal,
    rate: Decimal,
    reserved_req: Decimal,
    reserved_cost: Decimal,
    want: list[str],
) -> None:
    assert margin_codes(a, option, cost, rate, reserved_req, reserved_cost) == want


# ---- risk.sizing --------------------------------------------------------------------------------------------------


def inputs(**over: Any) -> SizeInputs:
    base: dict[str, Any] = {
        "asked": 100,
        "price": D(20),
        "stop": D(19),
        "multiplier": 1,
        "option": False,
        "budget_left": D(1_000_000),
        "equity": D(1_000_000),
        "equity_fraction": D(1),
        "buying_power": D(1_000_000),
        "per_trade_max_loss": D(1_000_000),
        "gap_through_factor": D(2),
        "gross_left": D(1_000_000),
    }
    base.update(over)
    return SizeInputs(**base)


@pytest.mark.parametrize(
    ("s", "want"),
    [
        (inputs(option=True, multiplier=100, price=D(2)), D(200)),  # an option can lose its whole premium
        (inputs(price=D(20), stop=D("19.5")), D("1.0")),  # 0.5 distance, gapped through twice
        (inputs(price=D(20), stop=D(19), multiplier=100), D(200)),  # the multiplier scales the loss
        (inputs(price=D(20), stop=D(21)), D(0)),  # a stop above the entry has no loss distance
    ],
)
def test_loss_per_unit(s: SizeInputs, want: Decimal) -> None:
    assert loss_per_unit(s) == want


@pytest.mark.parametrize(
    ("s", "want"),
    [
        (inputs(asked=0), Size(0, "invalid")),
        (inputs(price=D(0)), Size(0, "invalid")),
        (inputs(price=D(-1)), Size(0, "invalid")),
        (inputs(price=D(1), stop=D("0.5"), asked=5), Size(5, "asked")),  # a one-dollar unit is valid
        (inputs(stop=D(20)), Size(0, "stop_not_below_entry")),
        (inputs(stop=D(21)), Size(0, "stop_not_below_entry")),
    ],
)
def test_the_refusals_name_their_reason_with_a_zero_size(s: SizeInputs, want: Size) -> None:
    assert size(s) == want


@pytest.mark.parametrize(
    ("s", "want"),
    [
        (inputs(asked=7), Size(7, "asked")),
        (inputs(budget_left=D("119.99")), Size(5, "budget")),
        (inputs(equity=D(1000), equity_fraction=D("0.25")), Size(12, "equity")),
        (inputs(buying_power=D(200)), Size(10, "buying_power")),
        (inputs(per_trade_max_loss=D(9)), Size(4, "loss")),  # 2 dollars of loss per share
        (inputs(gross_left=D(60)), Size(3, "gross")),
        (inputs(gross_left=D(19)), Size(0, "gross")),
    ],
)
def test_the_smallest_cap_binds_and_is_named(s: SizeInputs, want: Size) -> None:
    assert size(s) == want


# ---- protect.orders -----------------------------------------------------------------------------------------------


def test_a_stock_stop_rests_gtc_and_an_option_stop_rests_for_the_day() -> None:
    st = stop_request("c1", "ABC", 10, STOCK, D("18.991"), None)
    assert (st.client_order_id, st.symbol, st.side, st.qty, st.type, st.tif, st.asset_class) == (
        "c1",
        "ABC",
        "sell",
        10,
        "stop",
        "gtc",
        STOCK,
    )
    assert (st.stop_price, st.limit_price, st.stop_loss) == (D("19.00"), None, None)
    op = stop_request("c2", OCC, 1, OPTION, D("1.51"), D("1.52"))
    assert (op.client_order_id, op.symbol, op.side, op.qty, op.type, op.tif, op.asset_class) == (
        "c2",
        OCC,
        "sell",
        1,
        "stop_limit",
        "day",
        OPTION,
    )
    assert (op.stop_price, op.limit_price) == (D("1.55"), D("1.50"))  # the stop up a nickel, the limit down one
    sl = stop_request("c3", "ABC", 10, STOCK, D("18.991"), D("18.985"))
    assert (sl.type, sl.tif, sl.stop_price, sl.limit_price) == ("stop_limit", "gtc", D("19.00"), D("18.98"))
    plain = stop_request("c4", OCC, 1, OPTION, D("1.51"), None)
    assert (plain.type, plain.tif, plain.stop_price, plain.limit_price) == ("stop", "day", D("1.55"), None)


def quote(bid: str) -> Quote:
    return Quote("ABC", D(bid), D(bid) + D("0.02"), NY_NOON, "sip")


@pytest.mark.parametrize(
    ("bid", "pct", "ac", "want"),
    [
        ("0", D(1), STOCK, D("0.01")),  # no bid: the floor price, never a raise
        ("0", D(1), OPTION, D("0.05")),  # the floor on the option grid
        ("-1", D(1), STOCK, D("0.01")),
        ("Infinity", D(1), STOCK, D("0.01")),
        ("1", D(1), STOCK, D("0.99")),  # a one-dollar bid is a real bid
        ("2.00", D(1), OPTION, D("1.95")),  # 1.98 rounded down to the nickel grid
        ("1000", D(1), STOCK, D("990.00")),  # exactly one per cent off
        ("100", D("0.5"), STOCK, D("99.50")),
    ],
)
def test_the_collared_sell_price(bid: str, pct: Decimal, ac: AssetClass, want: Decimal) -> None:
    assert collared_sell_price(quote(bid), pct, ac) == want


def test_sell_requests_are_day_orders_on_the_asset_s_grid() -> None:
    m = sell_request("c1", "ABC", 10, STOCK, None, "market")
    assert (m.client_order_id, m.symbol, m.side, m.qty, m.type, m.tif, m.asset_class, m.limit_price) == (
        "c1",
        "ABC",
        "sell",
        10,
        "market",
        "day",
        STOCK,
        None,
    )
    lim = sell_request("c2", OCC, 1, OPTION, D("1.52"))
    assert (lim.client_order_id, lim.symbol, lim.side, lim.qty, lim.type, lim.tif, lim.asset_class) == (
        "c2",
        OCC,
        "sell",
        1,
        "limit",
        "day",
        OPTION,
    )
    assert lim.limit_price == D("1.50")


# ---- protect.stocks -----------------------------------------------------------------------------------------------


def entry(**over: Any) -> Any:
    kw: dict[str, Any] = {
        "cid": "c1",
        "symbol": "ABC",
        "qty": 10,
        "order_type": "limit",
        "limit": D("20.004"),
        "trigger": None,
        "stop": D("18.991"),
        "stop_limit": None,
        "tif": "day",
    }
    kw.update(over)
    return entry_request(**kw)


def test_a_limit_entry_is_an_oto_buy_with_the_stop_leg_rounded_in_the_safe_directions() -> None:
    e = entry(stop_limit=D("18.985"))
    assert (e.client_order_id, e.symbol, e.side, e.qty, e.type, e.tif, e.asset_class) == (
        "c1",
        "ABC",
        "buy",
        10,
        "limit",
        "day",
        STOCK,
    )
    assert (e.limit_price, e.stop_price) == (D("20.00"), None)
    assert e.stop_loss is not None
    assert (e.stop_loss.stop_price, e.stop_loss.limit_price) == (D("19.00"), D("18.98"))
    assert entry().stop_loss.limit_price is None


def test_a_stop_limit_entry_carries_its_trigger_and_a_limit_entry_never_does() -> None:
    e = entry(order_type="stop_limit", trigger=D("19.506"))
    assert (e.type, e.limit_price, e.stop_price) == ("stop_limit", D("20.00"), D("19.50"))
    assert (entry(trigger=D("19.5")).type, entry(trigger=D("19.5")).stop_price) == ("limit", None)
    assert (entry(order_type="stop").type, entry(order_type="stop").stop_price) == ("limit", None)


@pytest.mark.parametrize(("tif", "want"), [("gtc", "gtc"), ("day", "day"), ("ioc", "day"), ("GTC", "day")])
def test_only_an_exact_gtc_is_gtc(tif: str, want: str) -> None:
    assert entry(tif=tif).tif == want


def leg(**over: Any) -> BrokerOrder:
    return order(**{"id": "leg", "client_order_id": "x", "group_role": None, **over})


@pytest.mark.parametrize(
    ("legs", "want"),
    [
        ((leg(group_role="stop_loss", side="buy", type="limit", stop_price=None, limit_price=D(1)),), "leg"),
        ((leg(side="sell", type="stop"),), "leg"),
        ((leg(side="sell", type="stop_limit", limit_price=D(1)),), "leg"),
        ((leg(group_role="take_profit", side="sell", type="limit", stop_price=None, limit_price=D(1)),), None),
        ((leg(side="buy", type="stop"),), None),
        ((leg(side="sell", type="market", stop_price=None),), None),
        ((), None),
    ],
)
def test_the_stop_leg_is_found_by_role_or_by_a_sell_stop(legs: tuple[BrokerOrder, ...], want: str | None) -> None:
    parent = order(
        id="p", client_order_id="c1", side="buy", type="limit", stop_price=None, limit_price=D(20), legs=legs
    )
    found = stop_leg(parent)
    assert (found.id if found is not None else None) == want


# ---- outbox.machine -----------------------------------------------------------------------------------------------


def test_an_illegal_transition_names_both_states() -> None:
    with pytest.raises(IllegalTransition, match=r"^planned -> filled$"):
        step(S.PLANNED, S.FILLED)


@pytest.mark.parametrize(
    ("status", "filled", "want"),
    [
        ("filled", 10, S.FILLED),
        ("canceled", 0, S.CANCELED),
        ("replaced", 0, S.CANCELED),
        ("expired", 0, S.EXPIRED),
        ("rejected", 0, S.REJECTED),
        ("partially_filled", 0, S.PARTIAL),
        ("new", 1, S.PARTIAL),  # one share filled under any other status is a partial
        ("new", 0, S.WORKING),
        ("held", 0, S.WORKING),
        ("something_new", 0, S.WORKING),
    ],
)
def test_from_broker_maps_each_status_word_exactly(status: str, filled: int, want: S) -> None:
    assert from_broker(order(status=status, filled_qty=filled)) is want


# ---- oms.trades ---------------------------------------------------------------------------------------------------


def trade(**over: Any) -> Trade:
    kw: dict[str, Any] = {
        "trade_id": "qd-gap_hunter-20261201-abcdef",
        "engine": "gap_hunter",
        "asset_class": STOCK,
        "symbol": "ABC",
        "underlying": "ABC",
        "date": "2026-12-01",
        "qty": 10,
        "entry_cid": "c1",
        "entry_limit": D(20),
        "stop_price": D(19),
        "stop_limit": None,
        "ttl_s": 60,
        "entry_sent_at": NY_NOON.isoformat(),
    }
    kw.update(over)
    return Trade(**kw)


def test_book_sell_books_only_a_growing_cumulative_fill_with_a_price_and_an_id() -> None:
    t = trade()
    assert t.book_sell("", 5, D(21)) == 0
    assert t.book_sell("b1", 0, D(21)) == 0
    assert t.book_sell("b1", 5, None) == 0
    assert t.sells == {}
    assert t.book_sell("b1", 5, D(21)) == 5
    assert t.book_sell("b1", 5, D(22)) == 0  # the same report again books nothing and keeps the first price
    assert t.sells == {"b1": ["5", "21"]}
    assert t.book_sell("b1", 8, D(22)) == 3
    assert t.sells == {"b1": ["8", "22"]}
    assert t.book_sell("b1", 7, D(23)) == 0


def test_realised_is_exit_value_less_entry_cost_times_the_multiplier() -> None:
    t = trade(avg_entry=D(20), filled_qty=10)
    assert t.realised() == D(0)
    t.book_sell("b1", 10, D(21))
    assert t.realised() == D(10)
    o = trade(asset_class=OPTION, symbol=OCC, avg_entry=D(2), filled_qty=1)
    o.book_sell("b1", 1, D("2.5"))
    assert o.realised() == D(50)
    assert trade(avg_entry=None, sells={"b1": ["1", "21"]}).realised() == D(0)


def test_a_trade_file_is_sorted_one_space_json_with_exactly_the_record_s_fields(tmp_path: Path) -> None:
    store = TradeStore(tmp_path / "deep" / "trades")  # a missing parent folder is created too
    t = trade(asset_class=OPTION, symbol=OCC, stop_deferred=D("19.5"))
    store.save(t)
    text = store.path(t.trade_id).read_text(encoding="utf-8")
    assert text == json.dumps(json.loads(text), indent=1, sort_keys=True)
    doc = json.loads(text)
    assert set(doc) == {f for f in t.__dataclass_fields__}
    assert (doc["asset_class"], doc["stop_deferred"], doc["stop_limit"]) == ("option", "19.5", None)
    (back,) = store.load_all()
    assert back == t and back.asset_class is OPTION
