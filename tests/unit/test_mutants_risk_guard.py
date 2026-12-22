"""The pre-trade guard's exact answers, pinned at every edge (risk/guard.py).

`_quote_codes` at the age, open, crossed, spread and collar boundaries; `entry` with each check failing alone (the
exact code tuple, in order, deduplicated), the entry window and expiry cut-off edges, and the sizing, concentration
and margin inputs; `exit_codes` for every position sign. Every context is built by hand around one that passes."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from typing import Any

import pytest
from quantdesk_core.clock import ET, Session
from quantdesk_core.config import Environment
from quantdesk_core.kill import KillReading, KillState
from quantdesk_core.safety import AccountPolicy, ArmingRecord

from quantdesk_execution.risk.guard import (
    Decision,
    EntryAsk,
    EntryContext,
    _quote_codes,
    entry,
    exit_codes,
    option_stop_below_bid,
    option_stop_below_entry,
    option_stop_limit_fills,
)
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.risk.sizing import Size
from quantdesk_execution.types import Account, Quote

NOW = dt.datetime(2026, 12, 1, 10, 30, tzinfo=ET)
OPEN = dt.datetime(2026, 12, 1, 9, 30, tzinfo=ET)
CLOSE = dt.datetime(2026, 12, 1, 16, 0, tzinfo=ET)
NUMBER = "LV12345678"
LIM = Limits()


def account(**over: Any) -> Account:
    base: dict[str, Any] = {
        "account_number": NUMBER,
        "equity": Decimal(100000),
        "last_equity": Decimal(100000),
        "buying_power": Decimal(100000),
        "options_buying_power": Decimal(100000),
        "trading_blocked": False,
        "account_blocked": False,
        "status": "ACTIVE",
        "maintenance_margin": Decimal(0),
        "last_maintenance_margin": Decimal(0),
        "multiplier": "1",
        "shorting_enabled": False,
        "options_approved_level": 2,
        "options_trading_level": 2,
    }
    base.update(over)
    return Account(**base)


ARM = ArmingRecord(
    account_ref="live-main",
    env=Environment.LIVE,
    budgets_usd={"gh": Decimal(5000)},
    per_trade_max_loss_usd=Decimal(200),
    per_day_max_loss_usd=Decimal(500),
    per_week_max_loss_usd=Decimal(1000),
    max_positions=4,
    max_gross_usd=Decimal(20000),
    issued_at=dt.datetime(2026, 12, 1, 9, 0, tzinfo=ET),
    expires_at=dt.datetime(2026, 12, 1, 16, 30, tzinfo=ET),
    actor="owner",
)


def quote(bid: str = "19.99", ask: str = "20.01", *, ts: dt.datetime = NOW, feed: str = "sip", **over: Any) -> Quote:
    return Quote("ABC", Decimal(bid), Decimal(ask), ts, feed, **over)


def ctx(**over: Any) -> EntryContext:
    base: dict[str, Any] = {
        "now": NOW,
        "arming": ARM,
        "disarmed_codes": (),
        "account": account(),
        "env": Environment.LIVE,
        "policy": AccountPolicy(
            env=Environment.LIVE, account_ref="live-main", account_number=NUMBER, deny=frozenset({"PA3VG00001"})
        ),
        "kill": KillReading(None, "none", False),
        "latches": (),
        "lease_ok": True,
        "reconcile_clean": True,
        "broker_view_fresh": True,
        "heartbeat_ok": True,
        "session": Session(NOW.date(), OPEN, CLOSE),
        "calendar_ok": True,
        "quote": quote(),
        "engine_committed_usd": Decimal(0),
        "gross_usd": Decimal(0),
        "symbol_usd": Decimal(0),
        "open_positions": 0,
        "engine_unresolved": 0,
        "orders_last_minute": 0,
        "holds_symbol": False,
        "expiry_day": False,
        "market_halt": False,
    }
    base.update(over)
    return EntryContext(**base)


def ask(**over: Any) -> EntryAsk:
    base: dict[str, Any] = {
        "engine": "gh",
        "option": False,
        "side": "buy",
        "qty": 10,
        "limit_price": Decimal("20.00"),
        "stop_price": Decimal("19.00"),
        "engine_max_loss": Decimal(200),
    }
    base.update(over)
    return EntryAsk(**base)


def option_ask(**over: Any) -> EntryAsk:
    return ask(**{"option": True, "limit_price": Decimal("2.00"), "stop_price": Decimal("1.50"), **over})


def option_quote(**over: Any) -> Quote:
    return quote("1.99", "2.01", feed="opra", **over)


S = dt.timedelta(seconds=1)
US = dt.timedelta(microseconds=1)


@pytest.mark.parametrize(
    ("a", "q", "now", "expected"),
    [
        # #725: a quote stamped exactly future_tolerance (1 s) ahead is accepted; a hair more is refused
        (ask(), quote(ts=NOW + S), NOW, []),
        (ask(), quote(ts=NOW + S + US), NOW, ["QUOTE_FUTURE_DATED"]),
        # a stock quote exactly 2 s old is fresh; a hair older is stale
        (ask(), quote(ts=NOW - 2 * S), NOW, []),
        (ask(), quote(ts=NOW - 2 * S - US), NOW, ["QUOTE_STALE"]),
        # an option quote 3 s old is inside the option's 5 s, though past the stock's 2 s
        (option_ask(), option_quote(ts=NOW - 3 * S), NOW, []),
        # M7: a quote stamped at the open is from the session; one before it is not, once the open has come
        (ask(), quote(ts=OPEN), OPEN + S, []),
        (ask(), quote(ts=OPEN - S), OPEN, ["QUOTE_BEFORE_OPEN"]),
        (ask(), quote(usable=False), NOW, ["QUOTE_NOT_USABLE"]),
        # crossed or locked: a zero bid, a locked book, an ask of a dollar is still a normal quote
        (ask(limit_price=Decimal("0.50")), quote("0", "1.00"), NOW, ["QUOTE_CROSSED_OR_LOCKED"]),
        (ask(), quote("20.00", "20.00"), NOW, ["QUOTE_CROSSED_OR_LOCKED"]),
        (ask(limit_price=Decimal("1.0010")), quote("1.000", "1.002"), NOW, []),
        (ask(limit_price=Decimal("0.9995")), quote("0.999", "1.000"), NOW, []),
        # a spread of exactly 0.5 % of the mid is allowed; the collar at exactly 1 % of the mid too
        (ask(limit_price=Decimal(100)), quote("99.75", "100.25"), NOW, []),
        (ask(limit_price=Decimal(101)), quote("99.99", "100.01"), NOW, []),
        (ask(limit_price=Decimal("101.01")), quote("99.99", "100.01"), NOW, ["PRICE_COLLAR"]),
    ],
)
def test_quote_codes_at_each_boundary(a: EntryAsk, q: Quote, now: dt.datetime, expected: list[str]) -> None:
    assert _quote_codes(a, ctx(quote=q, now=now), LIM) == expected


@pytest.mark.parametrize(
    ("over", "a", "expected"),
    [
        ({"disarmed_codes": ("JOURNAL",)}, ask(), ("DISARMED_JOURNAL",)),
        ({"disarmed_codes": ("X" * 30,)}, ask(), ("DISARMED_" + "X" * 23,)),
        ({"kill": KillReading(KillState.FLATTEN, "root", True)}, ask(), ("KILL_UNREADABLE",)),
        ({"kill": KillReading(KillState.FLATTEN, "root", False)}, ask(), ("KILL_3",)),
        ({"latches": ("engine:gh", "day", "day")}, ask(), ("LATCH_ENGINE", "LATCH_DAY")),
        ({"lease_ok": False}, ask(), ("LEASE_NOT_HELD",)),
        ({"broker_view_fresh": False}, ask(), ("BROKER_VIEW_STALE",)),
        ({"holds_symbol": True}, ask(), ("ALREADY_HELD",)),
        ({}, ask(side="sell"), ("ENTRY_NOT_A_BUY",)),
        ({}, ask(stop_price=Decimal(0)), ("ENTRY_WITHOUT_PROTECTION",)),
        ({}, ask(stop_price=None), ("ENTRY_WITHOUT_PROTECTION",)),
        ({"session": None}, ask(), ("MARKET_CLOSED",)),
        # the entry window opens at the open, inclusive, and shuts flat_before_close (10 min) before the close
        ({"now": OPEN, "quote": quote(ts=OPEN)}, ask(), ()),
        (
            {"now": CLOSE - LIM.flat_before_close, "quote": quote(ts=CLOSE - LIM.flat_before_close)},
            ask(),
            ("OUTSIDE_ENTRY_WINDOW",),
        ),
    ],
)
def test_each_entry_check_alone_gives_its_exact_code(
    over: dict[str, Any], a: EntryAsk, expected: tuple[str, ...]
) -> None:
    assert entry(a, ctx(**over), LIM).codes == expected


@pytest.mark.parametrize(
    ("limit", "stop", "expected"),
    [
        ("2.00", "1.95", ()),  # one tick below the limit
        ("2.00", "2.00", ("ENTRY_STOP_NOT_BELOW",)),  # at the limit
        ("2.00", "2.50", ("ENTRY_STOP_NOT_BELOW",)),  # above it
        # as sent: the stop rounds up to the grid and the buy limit rounds down, so these two meet at 1.55 and 1.00
        ("1.55", "1.51", ("ENTRY_STOP_NOT_BELOW",)),
        ("1.04", "0.96", ("ENTRY_STOP_NOT_BELOW",)),
        ("1.04", "0.95", ()),
    ],
)
def test_o1_an_option_entry_stop_at_or_above_the_entry_limit_is_refused(
    limit: str, stop: str, expected: tuple[str, ...]
) -> None:
    a = option_ask(limit_price=Decimal(limit), stop_price=Decimal(stop))
    q = quote(str(Decimal(limit) - Decimal("0.01")), str(Decimal(limit) + Decimal("0.01")), feed="opra")
    assert entry(a, ctx(quote=q), LIM).codes == expected


@pytest.mark.parametrize(
    ("stop", "expected"),
    [
        ("0.90", ()),  # below the bid of 0.92
        ("0.91", ("ENTRY_STOP_AT_BID",)),  # as sent: rounded up to 0.95, above the bid
        ("0.92", ("ENTRY_STOP_AT_BID",)),  # at the bid
        ("0.95", ("ENTRY_STOP_AT_BID",)),  # still below the limit (1.00 as sent), so O1 passes it
        ("1.04", ("ENTRY_STOP_NOT_BELOW",)),  # not below the limit: that code alone
    ],
)
def test_g_d5_an_option_entry_stop_at_or_above_the_bid_is_refused(stop: str, expected: tuple[str, ...]) -> None:
    a = option_ask(limit_price=Decimal("1.04"), stop_price=Decimal(stop))
    q = quote("0.92", "1.04", feed="opra")  # 12 % spread, limit 6 % over mid: inside both option limits
    assert entry(a, ctx(quote=q), LIM).codes == expected


def test_g_d5_a_bid_that_is_not_a_price_never_proves_the_stop_is_below_it() -> None:
    assert option_stop_below_bid(Decimal("0.90"), Decimal("0.92")) is True
    assert option_stop_below_bid(Decimal("0.90"), Decimal(0)) is False
    assert option_stop_below_bid(Decimal("0.90"), Decimal("-0.92")) is False
    assert option_stop_below_bid(Decimal(0), Decimal("0.92")) is False
    # a quote with no bid is the quote checks' refusal, not this one
    d = entry(option_ask(), ctx(quote=quote("0", "2.01", feed="opra")), LIM)
    assert "QUOTE_CROSSED_OR_LOCKED" in d.codes and "ENTRY_STOP_AT_BID" not in d.codes


def test_o1_a_limit_that_is_not_a_price_never_proves_the_stop_is_below_it() -> None:
    assert option_stop_below_entry(Decimal("1.50"), Decimal("2.00")) is True
    assert option_stop_below_entry(Decimal("1.50"), Decimal(0)) is False
    assert option_stop_below_entry(Decimal("1.50"), Decimal("-2.00")) is False


@pytest.mark.parametrize("stop", [None, Decimal(0), Decimal("-1.50")])
def test_o1_an_option_entry_with_no_stop_is_refused_with_one_code(stop: Decimal | None) -> None:
    # no stop is ENTRY_WITHOUT_PROTECTION alone: the below-the-limit check is not also run on a stop that is absent
    d = entry(option_ask(stop_price=stop), ctx(quote=option_quote()), LIM)
    assert d.codes == ("ENTRY_WITHOUT_PROTECTION",)


@pytest.mark.parametrize(
    ("stop", "stop_limit", "expected"),
    [
        ("1.50", None, ()),  # a plain stop
        ("1.50", "1.50", ()),  # at the stop
        ("1.50", "1.45", ()),  # a tick of room
        ("1.50", "1.55", ("ENTRY_STOP_LIMIT_ABOVE_STOP",)),  # one tick above
        ("0.95", "5.00", ("ENTRY_STOP_LIMIT_ABOVE_STOP",)),
        # as sent: the stop rounds up to the grid and its limit rounds down, so 1.51 and 1.54 are 1.55 and 1.50
        ("1.51", "1.54", ()),
        ("1.51", "1.55", ()),
        ("1.50", "1.59", ("ENTRY_STOP_LIMIT_ABOVE_STOP",)),
        ("1.50", "0", ("ENTRY_STOP_LIMIT_ABOVE_STOP",)),  # not a price
        ("1.50", "-1.00", ("ENTRY_STOP_LIMIT_ABOVE_STOP",)),
        ("1.50", "NaN", ("ENTRY_STOP_LIMIT_ABOVE_STOP",)),
    ],
)
def test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused(
    stop: str, stop_limit: str | None, expected: tuple[str, ...]
) -> None:
    sl = None if stop_limit is None else Decimal(stop_limit)
    a = option_ask(stop_price=Decimal(stop), stop_limit_price=sl)
    assert entry(a, ctx(quote=option_quote()), LIM).codes == expected


def test_o1_a_stop_limit_is_measured_only_with_a_stop_and_only_for_an_option() -> None:
    bad = Decimal("5.00")
    # no stop: the one code for that, and the stop limit is not also measured
    d = entry(option_ask(stop_price=None, stop_limit_price=bad), ctx(quote=option_quote()), LIM)
    assert d.codes == ("ENTRY_WITHOUT_PROTECTION",)
    # a stop that is not below the limit and a stop limit above the stop: both are named
    d = entry(option_ask(stop_price=Decimal("2.50"), stop_limit_price=bad), ctx(quote=option_quote()), LIM)
    assert d.codes == ("ENTRY_STOP_NOT_BELOW", "ENTRY_STOP_LIMIT_ABOVE_STOP")
    # a stock entry is not measured here (its stop limit is dropped unless the owner's config enables stop-limits)
    assert entry(ask(stop_limit_price=Decimal("25.00")), ctx(), LIM).codes == ()
    assert option_stop_limit_fills(Decimal("1.50"), Decimal("1.50")) is True
    assert option_stop_limit_fills(Decimal("1.55"), Decimal("1.50")) is False
    assert option_stop_limit_fills(Decimal("1.50"), Decimal(0)) is False  # no stop to measure against


def test_o1_a_stock_entry_is_not_measured_on_the_option_grid() -> None:
    # 20.01 under 20.04 on the cent grid; on the option grid they would meet (20.10 against 20.00)
    a = ask(limit_price=Decimal("20.04"), stop_price=Decimal("20.01"))
    assert entry(a, ctx(), LIM).codes == ()


def test_an_option_on_its_expiry_day_opens_nothing_from_90_minutes_before_the_close() -> None:
    cut = CLOSE - LIM.option_no_open_before_close
    c = ctx(now=cut, quote=option_quote(ts=cut), expiry_day=True)
    assert entry(option_ask(), c, LIM).codes == ("EXPIRY_NO_OPENINGS",)
    before = dataclasses.replace(c, now=cut - S, quote=option_quote(ts=cut - S))
    assert entry(option_ask(), before, LIM).codes == ()


def test_no_size_is_reported_when_the_session_is_not_armed() -> None:
    d = entry(ask(), ctx(arming=None), LIM)
    assert d.codes == ("NOT_ARMED",) and d.size is None


@pytest.mark.parametrize(
    ("over", "a", "expected"),
    [
        ({}, ask(), Decision((), Size(10, "asked"))),
        # an option's loss per contract is its whole premium (200), not a gapped stop: 1 contract at $200 per trade
        ({"quote": option_quote()}, option_ask(), Decision((), Size(1, "loss"))),
        # the engine's budget less what it has committed: 1000 / 20 = 50 shares
        (
            {"engine_committed_usd": Decimal(4000)},
            ask(qty=1000, stop_price=Decimal("19.90")),
            Decision((), Size(50, "budget")),
        ),
        # max gross less current gross: 1000 / 20 = 50 shares
        ({"gross_usd": Decimal(19000)}, ask(qty=1000, stop_price=Decimal("19.90")), Decision((), Size(50, "gross"))),
        # one symbol holds at most half of max gross (10000): 9900 already, 10 x 20 more is too much
        ({"symbol_usd": Decimal(9900)}, ask(), Decision(("CONCENTRATION",), Size(10, "asked"))),
        # exactly one share over what is left still trips it
        ({"symbol_usd": Decimal(9990)}, ask(qty=1), Decision(("CONCENTRATION",), Size(1, "asked"))),
        # an option's exposure is per contract (x100)
        (
            {"symbol_usd": Decimal(9900), "quote": option_quote()},
            option_ask(qty=1),
            Decision(("CONCENTRATION",), Size(1, "asked")),
        ),
        # a zero size is SIZE_ZERO only, even with no room left in the symbol
        (
            {"symbol_usd": Decimal(10001), "engine_committed_usd": Decimal(5000)},
            ask(),
            Decision(("SIZE_ZERO",), Size(0, "budget")),
        ),
        # margin: an option is checked against options buying power, not stock buying power
        (
            {"quote": option_quote(), "account": account(buying_power=Decimal(0))},
            option_ask(qty=1),
            Decision((), Size(1, "asked")),
        ),
        # the working entries' added requirement and their cost both count
        ({"reserved_requirement_usd": Decimal(99900)}, ask(), Decision(("MARGIN_DEFICIT",), Size(10, "asked"))),
        ({"reserved_cost_usd": Decimal(99900)}, ask(), Decision(("MARGIN_DEFICIT",), Size(10, "asked"))),
    ],
)
def test_sizing_concentration_and_margin_inputs(over: dict[str, Any], a: EntryAsk, expected: Decision) -> None:
    assert entry(a, ctx(**over), LIM) == expected


@pytest.mark.parametrize(
    ("side", "qty", "position", "resting", "expected"),
    [
        ("sell", 0, 10, 0, ["QTY_NOT_POSITIVE"]),
        ("sell", 1, 0, 0, ["NO_POSITION"]),
        ("buy", 1, 0, 0, ["NO_POSITION"]),
        ("buy", 1, 10, 0, ["EXIT_WRONG_SIDE"]),
        ("sell", 6, 10, 5, ["EXIT_EXCEEDS_POSITION"]),
        ("sell", 5, 10, 5, []),
        # a short is covered only by a buy of at most its size
        ("sell", 1, -5, 0, ["EXIT_EXCEEDS_POSITION"]),
        ("buy", 1, -5, 0, []),
        ("buy", 5, -5, 0, []),
        ("buy", 6, -5, 0, ["EXIT_EXCEEDS_POSITION"]),
    ],
)
def test_exit_codes_for_every_position_sign(
    side: str, qty: int, position: int, resting: int, expected: list[str]
) -> None:
    assert exit_codes(side, qty, position, resting) == expected
