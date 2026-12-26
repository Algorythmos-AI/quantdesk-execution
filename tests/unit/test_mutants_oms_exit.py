"""The OMS exit path, pinned exactly: `exit`, `_resume_exit`, `_cancel_stop`, `move_stop` and their small helpers.

Every check that can stop a sell runs before the stop is touched; the stop cancel is confirmed before a sell; one
fresh positions read sizes the sell; a working sell is followed to its fill, its timeout or the poll's deadline. These
tests assert the exact notes, pages, return values, order requests and trade fields of each branch.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.rig import OCC, T0, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import EXIT_CALLS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass, BrokerOrder, Position

ISO0 = "2026-12-01T15:30:00+00:00"  # T0 as the OMS writes it


class Budget:
    """A send budget on the broker double: room for `cap` protective sends."""

    def __init__(self, cap: int) -> None:
        self.cap = cap
        self.asked: list[int] = []

    def room(self, n: int, protective: bool = False) -> bool:
        self.asked.append(n)
        return n <= self.cap

    def reserve(self, key: str, n: int) -> bool:
        self.holds = max(getattr(self, "holds", 0), n)
        return True

    def held(self, key: str) -> int:
        return int(getattr(self, "holds", 0))  # what `reserve` answered yes to is held, as the real budget's is

    def release(self, key: str, keep: int = 0) -> None:
        self.holds = 0

    def spending(self, key: str, reads_keep: int) -> AbstractContextManager[None]:
        return nullcontext()

    def polling(self) -> AbstractContextManager[None]:
        return nullcontext()


def opened(tmp_path: Path, **kw: Any) -> tuple[Rig, Trade]:
    """An armed, filled entry with its stop resting, and no poll deadline (each test sets its own)."""
    r = Rig(tmp_path)
    r.arm()
    if kw.get("option"):
        r.quotes.set(OCC, "0.79", "0.81")
    _, t = r.entered(**kw)
    r.oms.deadline = None
    return r, t


def view(r: Rig) -> tuple[dict[str, Position], list[BrokerOrder]]:
    return {p.symbol: p for p in r.b.positions()}, r.b.open_orders()


def do_exit(r: Rig, t: Trade, qty: int = 10, limit: Decimal | None = None, reason: str = "TEST", **kw: Any) -> bool:
    pos, oo = view(r)
    return r.oms.exit(t, qty, limit, reason, pos, oo, **kw)


def codes(t: Trade, since: int = 1) -> list[list[Any]]:
    """The trade's notes after the first `since`, without their timestamps."""
    return [n[1:] for n in t.notes[since:]]


def sells(r: Rig, kind: str) -> list[Rec]:
    return [x for x in r.b.orders.values() if x.side == "sell" and x.type == kind]


def order_terms(x: Rec) -> tuple[str, int, Decimal | None, Decimal | None, str, AssetClass]:
    return (x.type, x.qty, x.limit, x.stop, x.tif, x.asset)


def on_nth_position_read(r: Rig, n: int, action: Callable[[], None]) -> None:
    """Run `action` just before the broker answers its `n`-th single-position read."""
    real = r.b.position
    calls = [0]

    def position(symbol: str) -> Position | None:
        calls[0] += 1
        if calls[0] == n:
            action()
        return real(symbol)

    r.b.position = position  # type: ignore[method-assign]


def once_on_sleep(r: Rig, action: Callable[[], None]) -> None:
    done = [False]

    def f() -> None:
        if not done[0]:
            done[0] = True
            action()

    r.clock.on_sleep.append(f)


def raise_transport() -> None:
    raise TransportError("read timeout")


# ---- refusals before the stop is touched ----------------------------------------------------------------------
def _blocked(r: Rig, t: Trade) -> None:
    t.sell_blocked = True


def _halted(r: Rig, t: Trade) -> None:
    r.quotes.set("ABC", "19.99", "20.01", halted=True)


def _unknown(r: Rig, t: Trade) -> None:
    r.quotes.set("ABC", "19.99", "20.01", halt_state="unknown")


def _no_quote(r: Rig, t: Trade) -> None:
    del r.quotes.q["ABC"]


def _opening(r: Rig, t: Trade) -> None:
    r.oms.opening_minute = lambda: True


def _zero_bid(r: Rig, t: Trade) -> None:
    r.quotes.set("ABC", "0", "20.01")


def _nan_bid(r: Rig, t: Trade) -> None:
    r.quotes.set("ABC", "NaN", "20.01")


def _budget(r: Rig, t: Trade) -> None:
    r.b.budget = Budget(EXIT_CALLS - 1)  # type: ignore[attr-defined]


def _no_position_read(r: Rig, t: Trade) -> None:
    r.b.fail_reads = 1


@pytest.mark.parametrize(
    ("setup", "kw", "code", "pages"),
    [
        (_blocked, {}, "SELL_BLOCKED", []),
        (_halted, {}, "EXIT_DEFERRED_HALT", []),
        (_unknown, {}, "EXIT_DEFERRED_HALT", []),
        (_halted, {"halt_unknown_ok": True}, "EXIT_DEFERRED_HALT", []),
        (_no_quote, {"market": True}, "MARKET_REFUSED", []),
        (_unknown, {"market": True, "halt_unknown_ok": True}, "MARKET_REFUSED", []),
        (_opening, {"market": True}, "MARKET_REFUSED", []),
        (_no_quote, {}, "EXIT_NO_QUOTE", []),
        (_zero_bid, {}, "EXIT_NO_BID", ["EXIT_NO_BID_T1", "EXIT_NO_BID"]),
        (_nan_bid, {}, "EXIT_NO_BID", ["EXIT_NO_BID_T1", "EXIT_NO_BID"]),
        (_budget, {}, "EXIT_DEFERRED_BUDGET", []),
        (_no_position_read, {}, "EXIT_DEFERRED_NO_FRESH_POSITION", []),
    ],
)
def test_an_exit_refused_before_the_stop_is_touched_sends_nothing_and_keeps_the_stop(
    tmp_path: Path, setup: Callable[[Rig, Trade], None], kw: dict[str, Any], code: str, pages: list[str]
) -> None:
    r, t = opened(tmp_path)
    stop, placed = t.stop_broker_id, list(r.b.placed)
    pos, oo = view(r)
    setup(r, t)
    assert r.oms.exit(t, 10, None, "TEST", pos, oo, **kw) is False
    assert codes(t) == [[code]]
    assert r.pages == pages and r.b.placed == placed and t.state == "open" and t.exit_reason == ""
    assert t.stop_broker_id == stop and [s.id for s in r.b.resting_stops("ABC")] == [stop]


def test_no_bid_is_journalled_on_every_ask_and_paged_once(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.quotes.set("ABC", "0", "20.01")
    assert do_exit(r, t) is False
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_NO_BID"], ["EXIT_NO_BID"]] and r.pages == ["EXIT_NO_BID_T1", "EXIT_NO_BID"]


# ---- the sell itself ------------------------------------------------------------------------------------------
STOCK_SELL = ("limit", 10, Decimal("19.89"), None, "day", AssetClass.STOCK)


@pytest.mark.parametrize(
    ("entry", "quote", "kw", "state", "cap", "terms"),
    [
        # the stock collar (0.5 %) off the bid, rounded down onto the cent grid
        ({}, ("19.99", {}), {}, "open", None, STOCK_SELL),
        # a bid of exactly 1.00 is a bid: sold at 1.00 less 0.5 %, on the sub-dollar grid
        ({}, ("1", {}), {}, "open", None, ("limit", 10, Decimal("0.9950"), None, "day", AssetClass.STOCK)),
        # a trade already exiting (no sell working) sells like an open one
        ({}, ("19.99", {}), {}, "exiting", None, STOCK_SELL),
        # F1: an unknown halt state with the bound run out sells a collared limit off the bid
        ({}, ("19.99", {"halt_state": "unknown"}), {"halt_unknown_ok": True}, "open", None, STOCK_SELL),
        # a budget with room for exactly the calls the exit needs
        ({}, ("19.99", {}), {}, "open", EXIT_CALLS, STOCK_SELL),
        # a market order on a symbol positively trading
        ({}, ("19.99", {}), {"market": True}, "open", None, ("market", 10, None, None, "day", AssetClass.STOCK)),
        # an option: the option collar (5 %), on the nickel grid, a DAY order
        (
            {"option": True, "limit": 0.8, "stop": 0.5},
            ("2.00", {}),
            {},
            "open",
            None,
            ("limit", 2, Decimal("1.90"), None, "day", AssetClass.OPTION),
        ),
    ],
)
def test_an_exit_with_no_limit_sells_the_trades_lots_off_the_collared_bid(
    tmp_path: Path,
    entry: dict[str, Any],
    quote: tuple[str, dict[str, Any]],
    kw: dict[str, Any],
    state: str,
    cap: int | None,
    terms: tuple[Any, ...],
) -> None:
    r, t = opened(tmp_path, **entry)
    r.quotes.set(t.symbol, quote[0], "20.01", **quote[1])
    budget = Budget(cap) if cap is not None else None
    if budget is not None:
        r.b.budget = budget  # type: ignore[attr-defined]
    t.state = state
    r.fill_sells_when_sleeping(t.symbol, terms[0], "1.00" if terms[0] == "market" else None)
    assert do_exit(r, t, qty=t.held, reason="TARGET", **kw) is True
    (sell,) = sells(r, terms[0])
    assert order_terms(sell) == terms
    assert t.state == "closed" and t.exit_reason == "TARGET" and codes(t)[-1] == ["CLOSED", "TARGET"]
    if budget is not None:
        assert budget.asked == [EXIT_CALLS] == [7]


@pytest.mark.parametrize(("reason", "closed_as"), [("", "exit"), ("TARGET", "TARGET")])
def test_a_filled_exit_closes_the_trade_with_its_reason_or_exit(tmp_path: Path, reason: str, closed_as: str) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping("ABC")
    assert do_exit(r, t, reason=reason) is True
    assert t.exit_reason == closed_as and codes(t) == [["CLOSED", closed_as]]
    assert t.stop_broker_id == "" and t.stop_cid == "" and t.stop_is_leg is False and t.sold_qty == 10
    assert t.exit_hold_until == "" and t.exit_hold_stop == "" and r.pages == []
    assert r.clock() == T0 + dt.timedelta(seconds=0.5)  # filled at the first wait, seen at the next read


@pytest.mark.parametrize(("state", "flat"), [("closed", True), ("aborted", False)])
def test_exit_on_a_finished_trade_only_reports_whether_it_is_closed(tmp_path: Path, state: str, flat: bool) -> None:
    r, t = opened(tmp_path)
    placed = list(r.b.placed)
    t.state = state
    assert do_exit(r, t) is flat
    assert r.b.placed == placed and codes(t) == [] and t.state == state


@pytest.mark.parametrize(("asked", "account", "sold"), [(20, 15, 10), (10, 15, 10)])
def test_an_exit_never_sells_more_than_the_trades_own_lots(tmp_path: Path, asked: int, account: int, sold: int) -> None:
    r, t = opened(tmp_path)
    r.b.pos["ABC"][0] = account  # other shares of the symbol in the account are not this trade's
    r.fill_sells_when_sleeping("ABC")
    assert do_exit(r, t, qty=asked) is True
    assert [x.qty for x in sells(r, "limit")] == [sold] and t.sold_qty == sold and t.held == 0


# ---- the stop filled before the exit, and a short position ----------------------------------------------------
def test_a_stop_filled_since_the_last_poll_closes_the_trade_as_stopped(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    placed = list(r.b.placed)
    r.b.fill(t.stop_broker_id, "18.90")
    assert do_exit(r, t) is True
    assert t.state == "closed" and t.exit_reason == "stop" and codes(t) == [["CLOSED", "stop"]]
    assert t.stop_broker_id == "" and t.stop_cid == "" and t.stop_is_leg is False
    assert r.b.placed == placed and t.sold_qty == 10 and r.pages == []


def test_a_stop_filled_behind_a_lagging_position_row_closes_the_trade_as_stopped(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    placed = list(r.b.placed)
    r.b.fill(t.stop_broker_id, "18.90")
    r.b.pos["ABC"][0] = 10  # the account row has not caught up with the stop's fill
    assert do_exit(r, t) is True
    assert t.state == "closed" and t.exit_reason == "stop" and codes(t) == [["CLOSED", "stop"]]
    assert r.b.placed == placed and t.sold_qty == 10


def test_a_stop_partly_filled_since_the_last_poll_leaves_one_share_that_is_sold(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    stop = t.stop_broker_id
    r.b.fill(stop, "18.90", qty=9)
    r.fill_sells_when_sleeping("ABC")
    assert do_exit(r, t) is True
    assert [x.qty for x in sells(r, "limit")] == [1]
    assert t.exit_reason == "TEST" and codes(t) == [["CLOSED", "TEST"]]
    assert t.sells[stop] == ["9", "18.90"] and t.held == 0


@pytest.mark.parametrize("stop_read_fails", [False, True])
def test_an_account_short_of_the_trades_lots_sells_nothing_and_keeps_the_stop(
    tmp_path: Path, stop_read_fails: bool
) -> None:
    r, t = opened(tmp_path)
    stop, placed = t.stop_broker_id, list(r.b.placed)
    r.b.pos["ABC"][0] = 5  # five shares taken by hand
    pos, oo = view(r)
    r.b.fail_gets = 1 if stop_read_fails else 0
    assert r.oms.exit(t, 10, None, "TEST", pos, oo) is False
    assert codes(t) == [["EXIT_POSITION_SHORTFALL"]]
    assert r.pages == ["EXIT_POSITION_SHORTFALL_T1", "EXIT_POSITION_SHORTFALL"]
    assert r.b.placed == placed and t.stop_broker_id == stop and t.state == "open" and t.held == 10


# ---- the stop cancel cannot be confirmed (DEC-0071) -----------------------------------------------------------
@pytest.mark.parametrize("fault", ["read_fails", "slow_cancel"])
def test_an_unconfirmed_stop_cancel_defers_the_exit_and_holds_the_stop_back_once(tmp_path: Path, fault: str) -> None:
    r, t = opened(tmp_path)
    stop, placed = t.stop_broker_id, list(r.b.placed)

    def arm_fault() -> None:
        if fault == "read_fails":
            r.b.fail_gets = 1
        else:
            r.b.slow_cancel = True

    pos, oo = view(r)
    arm_fault()
    assert r.oms.exit(t, 10, None, "TEST", pos, oo) is False
    until = (r.clock() + dt.timedelta(seconds=15)).astimezone(dt.UTC).isoformat()
    assert codes(t) == [["EXIT_DEFERRED_STOP_UNCONFIRMED", stop]] and r.pages == []
    assert t.exit_hold_stop == stop and t.exit_hold_until == until
    assert r.b.placed == placed and t.state == "open" and t.exit_reason == ""
    r.clock.sleep(5)
    pos, oo = view(r)
    arm_fault()
    assert r.oms.exit(t, 10, None, "TEST", pos, oo) is False
    assert codes(t) == [["EXIT_DEFERRED_STOP_UNCONFIRMED", stop]] * 2
    assert t.exit_hold_stop == stop and t.exit_hold_until == until  # never extended
    r.b.slow_cancel = False
    r.b.settle()
    r.fill_sells_when_sleeping("ABC")
    assert do_exit(r, t) is True
    assert t.exit_hold_until == "" and t.exit_hold_stop == "" and t.state == "closed"


@pytest.mark.parametrize(("offset_us", "active"), [(-1, True), (0, False), (1, False)])
def test_the_exit_hold_lasts_until_its_instant_and_not_at_it(tmp_path: Path, offset_us: int, active: bool) -> None:
    r, t = opened(tmp_path)
    assert r.oms._hold_active(t) is False  # no hold
    t.exit_hold_until = (T0 + dt.timedelta(seconds=15)).astimezone(dt.UTC).isoformat()
    r.clock.t = T0 + dt.timedelta(seconds=15, microseconds=offset_us)
    assert r.oms._hold_active(t) is active


# ---- the fresh read after the stop is cancelled ---------------------------------------------------------------
def test_a_failed_fresh_read_after_the_cancel_pages_and_puts_the_stop_back(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    on_nth_position_read(r, 2, raise_transport)
    assert do_exit(r, t) is False
    assert codes(t) == [["PROTECTED", "10"]]
    assert r.pages == ["SELL_NO_FRESH_POSITION_T1", "SELL_NO_FRESH_POSITION"]
    assert [order_terms(s) for s in r.b.resting_stops("ABC")] == [
        ("stop", 10, None, Decimal("19.00"), "gtc", AssetClass.STOCK)
    ]
    assert sells(r, "limit") == [] and t.state == "open"


def test_a_lot_taken_after_the_cancel_sells_nothing_and_protects_what_is_left(tmp_path: Path) -> None:
    r, t = opened(tmp_path)

    def take_five() -> None:
        r.b.pos["ABC"][0] = 5

    on_nth_position_read(r, 2, take_five)
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_POSITION_SHORTFALL"], ["PROTECTED", "10"]]
    assert r.pages == [
        "EXIT_POSITION_SHORTFALL_T1",
        "EXIT_POSITION_SHORTFALL",
        "PROTECTED_SHORTFALL_T1",
        "PROTECTED_SHORTFALL",
    ]
    assert [s.qty for s in r.b.resting_stops("ABC")] == [5] and sells(r, "limit") == [] and t.state == "open"


def test_a_position_gone_after_the_cancel_sells_nothing_and_judges_the_stop_on_the_last_view(tmp_path: Path) -> None:
    r, t = opened(tmp_path)

    def take_all() -> None:
        r.b.pos["ABC"][0] = 0

    on_nth_position_read(r, 2, take_all)
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_POSITION_SHORTFALL"], ["STOP_REFUSED_BY_BROKER", "BROKER_REJECTED_403"]]
    assert r.pages == ["EXIT_POSITION_SHORTFALL_T1", "EXIT_POSITION_SHORTFALL"]
    assert sells(r, "limit") == [] and t.state == "open" and t.rerests == 1


def test_an_exit_of_nothing_sells_nothing_and_puts_the_stop_back(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    assert do_exit(r, t, qty=0) is False
    assert codes(t) == [["EXIT_NOTHING_AVAILABLE"], ["PROTECTED", "10"]] and r.pages == []
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and sells(r, "limit") == [] and t.state == "open"


# ---- a partial exit -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("stop_limit", "stop_terms"),
    [
        (None, ("stop", 5, None, Decimal("19.00"), "gtc", AssetClass.STOCK)),
        (18.9, ("stop_limit", 5, Decimal("18.90"), Decimal("19.00"), "gtc", AssetClass.STOCK)),
    ],
)
def test_a_partial_exit_rests_the_remainders_stop_before_the_sell_even_close_only(
    tmp_path: Path, stop_limit: float | None, stop_terms: tuple[Any, ...]
) -> None:
    r, t = opened(tmp_path)
    t.stop_limit = None if stop_limit is None else Decimal(str(stop_limit))  # a trade protected by a stop-limit
    r.lease.token = None  # close-only: the lease is lost, risk reduction still goes out
    r.oms.deadline = r.clock()  # the poll's budget is spent: the sell is left working
    assert do_exit(r, t, qty=5, requester="owner") is False
    assert codes(t) == [["EXIT_WORKING"]] and t.state == "exiting" and t.exit_reason == "TEST"
    (pcid,) = t.protect_cids
    assert pcid == t.entry_cid[:-2] + "p0"  # the trade's own protect id, never a reused one
    leg = r.outbox.legs[pcid]
    assert leg.kind == "protect" and leg.requested_by == "owner"
    assert t.stop_cid == pcid and t.stop_broker_id == r.b.by_cid[pcid]
    assert order_terms(r.b.rec(pcid)) == stop_terms
    (sell,) = sells(r, "limit")
    assert order_terms(sell) == ("limit", 5, Decimal("19.89"), None, "day", AssetClass.STOCK)
    assert t.exit_cids == [sell.cid] and r.outbox.legs[sell.cid].requested_by == "owner"
    assert t.exit_sent_at == ISO0


def test_a_remainder_stop_whose_send_is_unresolved_has_no_broker_id_yet(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.fail_next_place = "never_arrived"  # the first send of the exit is the remainder's stop
    r.oms.deadline = r.clock()
    assert do_exit(r, t, qty=5) is False
    (pcid,) = t.protect_cids
    assert r.outbox.legs[pcid].unresolved and t.stop_cid == pcid and t.stop_broker_id == ""
    assert codes(t) == [["EXIT_WORKING"]] and [x.qty for x in sells(r, "limit")] == [5]


def test_a_refused_remainder_stop_sends_no_sell(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.refuse_stop_types = {"stop"}
    assert do_exit(r, t, qty=5) is False
    assert codes(t) == [["PARTIAL_REMAINDER_STOP_REFUSED"], ["STOP_REFUSED_BY_BROKER", "BROKER_REJECTED_422"]]
    assert t.state == "open" and sells(r, "limit") == [] and t.exit_cids == [] and len(t.protect_cids) == 2


# ---- refused sells --------------------------------------------------------------------------------------------
def test_a_refused_sell_is_journalled_and_the_third_blocks_further_sells(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.refuse_stop_types = {"limit"}  # the broker refuses our limit sells, not our stops
    for _ in range(3):
        assert do_exit(r, t) is False
        assert t.state == "open" and [s.qty for s in r.b.resting_stops("ABC")] == [10]
    refused = ["EXIT_REFUSED_BY_BROKER", "BROKER_REJECTED_422"]
    assert codes(t) == [refused, ["PROTECTED", "10"]] * 3
    assert t.sell_refusals == 3 and t.sell_blocked is True
    assert r.pages == ["SELL_REFUSED_REPEATEDLY_T1", "SELL_REFUSED_REPEATEDLY"]
    assert do_exit(r, t) is False
    assert codes(t)[-1] == ["SELL_BLOCKED"] and len(sells(r, "limit")) == 0


# ---- a working sell -------------------------------------------------------------------------------------------
def _working(tmp_path: Path) -> tuple[Rig, Trade]:
    r, t = opened(tmp_path)
    r.oms.deadline = r.clock()
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_WORKING"]] and t.exit_sent_at == ISO0
    return r, t


def test_a_working_sell_reaching_its_timeout_is_cancelled_and_the_stop_goes_back(tmp_path: Path) -> None:
    r, t = _working(tmp_path)
    r.clock.sleep(2.0)  # exactly sell_timeout_s after the send
    r.oms.deadline = r.clock()
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_WORKING"], ["PROTECTED", "10"]] and t.state == "open"
    assert [s.status for s in sells(r, "limit")] == ["canceled"]
    assert [order_terms(s) for s in r.b.resting_stops("ABC")] == [
        ("stop", 10, None, Decimal("19.00"), "gtc", AssetClass.STOCK)
    ]


def test_a_working_sell_short_of_its_timeout_is_left_working_at_the_deadline(tmp_path: Path) -> None:
    r, t = _working(tmp_path)
    r.clock.sleep(1.5)
    r.oms.deadline = r.clock()
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_WORKING"]] * 2 and t.state == "exiting"
    assert [s.status for s in sells(r, "limit")] == ["new"] and r.b.resting_stops("ABC") == []


def test_a_working_sell_with_no_send_time_is_timed_from_now(tmp_path: Path) -> None:
    r, t = _working(tmp_path)
    t.exit_sent_at = ""
    r.oms.deadline = None
    start = r.clock()
    assert do_exit(r, t) is False
    assert r.clock() - start == dt.timedelta(seconds=2.0)
    assert codes(t) == [["EXIT_WORKING"], ["PROTECTED", "10"]] and t.state == "open"


def test_a_working_sell_filled_between_polls_closes_the_trade(tmp_path: Path) -> None:
    r, t = _working(tmp_path)
    (sell,) = sells(r, "limit")
    r.b.fill(sell.id, "19.89")
    assert do_exit(r, t) is True  # the deadline is still past: the fill is read before it is checked
    assert codes(t) == [["EXIT_WORKING"], ["CLOSED", "TEST"]] and t.sells == {sell.id: ["10", "19.89"]}
    assert r.clock() == T0


def test_an_unresolved_sell_is_resolved_until_its_timeout(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.fail_next_place = "never_arrived"
    r.oms.deadline = r.clock()
    assert do_exit(r, t) is False
    assert r.outbox.legs[t.exit_cids[0]].unresolved
    r.oms.deadline = None
    assert do_exit(r, t) is False
    assert r.clock() == T0 + dt.timedelta(seconds=2.0) and codes(t) == [["EXIT_WORKING"]]


def test_a_sell_cancel_unconfirmed_at_the_timeout_books_its_fills_and_waits(tmp_path: Path) -> None:
    r, t = _working(tmp_path)
    (sell,) = sells(r, "limit")
    r.b.fill(sell.id, "19.89", qty=4)
    r.b.slow_cancel = True
    r.clock.sleep(2.0)
    r.oms.deadline = None
    assert do_exit(r, t) is False
    assert codes(t) == [["EXIT_WORKING"], ["EXIT_CANCEL_UNCONFIRMED"]]
    assert t.sells == {sell.id: ["4", "19.89"]} and t.held == 6 and t.state == "exiting"


def test_a_sell_that_leaves_one_share_reopens_the_trade_with_a_stop_for_it(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    once_on_sleep(r, lambda: r.b.fill(sells(r, "limit")[0].id, "19.89", qty=9))
    assert do_exit(r, t) is False
    assert codes(t) == [["PROTECTED", "1"]] and t.state == "open" and t.held == 1
    assert [s.qty for s in r.b.resting_stops("ABC")] == [1]


@pytest.mark.parametrize(("sold", "flat"), [(10, True), (9, False), (0, False)])
def test_resume_with_no_working_sell_reports_whether_the_trade_is_flat(tmp_path: Path, sold: int, flat: bool) -> None:
    r, t = opened(tmp_path)
    if sold:
        t.sells = {"b-x": [str(sold), "19.89"]}
    pos, oo = view(r)
    assert r.oms._resume_exit(t, pos, oo) is flat
    assert codes(t) == []


def test_booking_a_sell_unknown_to_the_outbox_books_nothing(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.oms._book_leg(t, "b-unknown")
    assert t.sells == {} and t.held == 10


# ---- cancelling the stop --------------------------------------------------------------------------------------
def test_cancel_stop_with_no_stop_is_done_at_once(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    t.stop_broker_id = ""
    gets = r.b.calls.get("get", 0)
    assert r.oms._cancel_stop(t) is True
    assert r.b.calls.get("get", 0) == gets


def test_cancel_stop_on_a_live_stop_cancels_confirms_and_forgets_it(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    stop = t.stop_broker_id
    assert t.stop_is_leg is True
    assert r.oms._cancel_stop(t) is True
    assert (t.stop_broker_id, t.stop_cid, t.stop_is_leg) == ("", "", False)
    assert r.b.orders[stop].status == "canceled"


def test_cancel_stop_on_a_stop_already_ended_sends_no_cancel(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    stop = t.stop_broker_id
    r.b.orders[stop].status = "canceled"
    t.stop_cid = "c-old"
    cancels: list[str] = []
    real = r.b.cancel

    def cancel(broker_order_id: str, *, protective: bool = True) -> None:
        cancels.append(broker_order_id)
        real(broker_order_id, protective=protective)

    r.b.cancel = cancel  # type: ignore[method-assign]
    assert r.oms._cancel_stop(t) is True
    assert cancels == [] and t.stop_broker_id == "" and t.stop_cid == ""
    assert t.stop_is_leg is True  # the early return forgets the ids only


@pytest.mark.parametrize("fault", ["read_fails", "slow_cancel"])
def test_cancel_stop_unconfirmed_keeps_the_stop(tmp_path: Path, fault: str) -> None:
    r, t = opened(tmp_path)
    stop = t.stop_broker_id
    if fault == "read_fails":
        r.b.fail_gets = 1
    else:
        r.b.slow_cancel = True
    assert r.oms._cancel_stop(t) is False
    assert (t.stop_broker_id, t.stop_is_leg) == (stop, True)
    assert r.b.orders[stop].status == "new"


def test_cancel_stop_books_a_fill_that_lands_while_the_cancel_is_confirmed(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    stop = t.stop_broker_id
    r.b.slow_cancel = True

    def fill_then_cancel() -> None:
        r.b.fill(stop, "18.90", qty=3)
        r.b.settle()

    once_on_sleep(r, fill_then_cancel)
    assert r.oms._cancel_stop(t) is True
    assert t.sells == {stop: ["3", "18.90"]} and t.held == 7 and t.stop_broker_id == ""


# ---- journal helpers ------------------------------------------------------------------------------------------
def test_closed_is_journalled_once_with_the_first_reason(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.oms._closed(t, "stop")
    r.oms._closed(t, "exit")
    assert t.state == "closed" and t.exit_reason == "stop" and codes(t) == [["CLOSED", "stop"]]


def test_note_once_matches_a_prior_note_with_details_on_its_code(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.oms.note(t, "EXIT_NO_BID", "earlier")
    r.oms.note_once(t, "EXIT_NO_BID")
    assert codes(t) == [["EXIT_NO_BID", "earlier"]] and r.pages == []


# ---- moving the stop ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("state", "new", "code", "resting"),
    [
        ("exiting", "19.5", "NOT_OPEN", Decimal("19.00")),
        ("open", "19.0", "STOP_NOT_RAISED", Decimal("19.00")),
        ("open", "18.5", "STOP_NOT_RAISED", Decimal("19.00")),
        ("open", "19.01", "", Decimal("19.01")),
    ],
)
def test_move_stop_raises_only_an_open_trades_stop_and_only_upwards(
    tmp_path: Path, state: str, new: str, code: str, resting: Decimal
) -> None:
    r, t = opened(tmp_path)
    t.state = state
    pos, oo = view(r)
    assert r.oms.move_stop(t, Decimal(new), pos, oo) == code
    assert [s.stop for s in r.b.resting_stops("ABC")] == [resting]
    assert t.stop_price == resting


def test_a_deferred_move_keeps_the_highest_stop_asked(tmp_path: Path) -> None:
    r, t = opened(tmp_path, option=True, limit=0.8, stop=0.5)
    r.b.slow_cancel = True
    pos, oo = view(r)
    assert r.oms.move_stop(t, Decimal("0.70"), pos, oo) == "STOP_MOVE_DEFERRED"
    assert t.stop_deferred == Decimal("0.70")
    assert r.oms.move_stop(t, Decimal("0.60"), pos, oo) == "STOP_MOVE_DEFERRED"
    assert t.stop_deferred == Decimal("0.70") and t.stop_price == Decimal("0.5")
    assert codes(t, 2) == [["STOP_MOVE_DEFERRED", "0.70"], ["STOP_MOVE_DEFERRED", "0.60"]]


def test_a_refused_new_stop_puts_the_old_price_back(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    refused = [False]
    real = r.b.place

    def place(req: Any) -> BrokerOrder:
        r.b.refuse_stop_types = set() if refused[0] else {"stop"}
        refused[0] = True
        return real(req)

    r.b.place = place  # type: ignore[method-assign]
    pos, oo = view(r)
    assert r.oms.move_stop(t, Decimal("19.5"), pos, oo) == "STOP_MOVE_REFUSED"
    assert t.stop_price == Decimal("19.0") and ["STOP_MOVE_REFUSED", "19.5"] in codes(t)
    assert [s.stop for s in r.b.resting_stops("ABC")] == [Decimal("19.00")]


def test_a_new_stop_whose_send_is_unresolved_counts_as_sent(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.fail_next_place = "never_arrived"
    pos, oo = view(r)
    assert r.oms.move_stop(t, Decimal("19.5"), pos, oo) == ""
    assert t.stop_price == Decimal("19.5") and t.stop_cid and t.stop_broker_id == ""
    assert codes(t)[-1] == ["PROTECTED", "10"]
