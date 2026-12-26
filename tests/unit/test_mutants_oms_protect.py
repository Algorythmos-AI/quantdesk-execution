"""Pins the OMS's protective-stop upkeep: `protect` (re-rest, resize, give up, room, refusals), the stop-limit watch
(E13), the close after protection cannot rest (`_give_up`, C2/E10), a trade's page number (`_tpage`, E2), the H1
timer, the count of other resting sells, the poll's deadline, the quote read and `find`.

Each test drives the real OMS on the broker double and asserts the exact notes, pages and stop request."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import to_utc_iso

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.types import AssetClass, BrokerOrder, Position


# ---- helpers ---------------------------------------------------------------------------------------------------
def opened(
    tmp_path: Path, *, cfg: OmsConfig | None = None, limits: Limits | None = None, qty: int = 10, **kw: Any
) -> tuple[Rig, Trade]:
    """An armed, filled stock entry whose OTO stop rests; no poll deadline (a direct call is not inside a poll)."""
    r = Rig(tmp_path, cfg=cfg, limits=limits)
    r.arm()
    _, t = r.entered(qty=qty, **kw)
    r.oms.deadline = None
    return r, t


def book(r: Rig) -> tuple[dict[str, Position], list[BrokerOrder]]:
    """The poll's view: positions and open orders, with the sender's snapshot refreshed as a poll does."""
    orders = r.b.open_orders()
    r.sender.snapshot(orders)
    return {p.symbol: p for p in r.b.positions()}, orders


def since(t: Trade, n: int) -> list[list[Any]]:
    """The trade's notes written after the first `n`, without their time stamps."""
    return [x[1:] for x in t.notes[n:]]


def lose_stop(r: Rig, t: Trade) -> None:
    r.b.cancel(t.stop_broker_id)


def pos(qty: int, available: int, symbol: str = "ABC") -> Position:
    return Position(symbol, qty, available, Decimal("20.00"), AssetClass.STOCK, Decimal("20.00"))


def order(
    oid: str, *, symbol: str = "ABC", side: str = "sell", status: str = "new", qty: int = 1, typ: str = "limit"
) -> BrokerOrder:
    return BrokerOrder(
        id=oid,
        client_order_id=f"c-{oid}",
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        qty=qty,
        filled_qty=0,
        type=typ,
        limit_price=Decimal("19.00") if typ in ("limit", "stop_limit") else None,
        stop_price=Decimal("19.00") if typ in ("stop", "stop_limit") else None,
        tif="day",
        status=status,
    )


# ---- protect: a lost stop is re-rested ---------------------------------------------------------------------------
@pytest.mark.parametrize("before", [0, 2])
def test_a_lost_stop_is_paged_missing_and_re_rested_for_the_held_lots(tmp_path: Path, before: int) -> None:
    r, t = opened(tmp_path)
    t.rerests = before
    lose_stop(r, t)
    positions, orders = book(r)
    n = len(t.notes)
    r.oms.protect(t, positions, orders)
    assert since(t, n) == [["PROTECT_MISSING", str(before + 1)], ["PROTECTED", "10"]]
    assert t.rerests == before + 1 and not t.protect_given_up
    assert r.pages == ["PROTECT_MISSING_T1", "PROTECT_MISSING"]  # no shortfall page: the stop covers every lot
    rec = r.b.rec(t.stop_cid)
    assert (rec.qty, rec.type, rec.tif, rec.stop, rec.limit) == (10, "stop", "gtc", Decimal(19), None)
    assert rec.status == "new"
    assert t.protect_cids == [t.stop_cid] and t.stop_broker_id == rec.id and t.stop_is_leg is False


@pytest.mark.parametrize(
    ("stop", "deferred", "stop_limit", "want_type", "want_stop", "want_limit"),
    [
        (Decimal("0.50"), None, None, "stop", Decimal("0.50"), None),  # a sub-dollar stop is not floored at 1
        (Decimal(19), Decimal("19.40"), None, "stop", Decimal("19.40"), None),  # a deferred raise rests now
        (Decimal(19), None, Decimal("18.90"), "stop_limit", Decimal(19), Decimal("18.90")),
    ],
)
def test_the_re_rested_stop_carries_the_trades_price_and_kind(
    tmp_path: Path,
    stop: Decimal,
    deferred: Decimal | None,
    stop_limit: Decimal | None,
    want_type: str,
    want_stop: Decimal,
    want_limit: Decimal | None,
) -> None:
    r, t = opened(tmp_path)
    lose_stop(r, t)
    t.stop_broker_id, t.stop_price, t.stop_deferred, t.stop_limit = "", stop, deferred, stop_limit
    positions, orders = book(r)
    n = len(t.notes)
    r.oms.protect(t, positions, orders)
    assert since(t, n) == [["PROTECTED", "10"]]  # no stop id was known: nothing is "missing"
    rec = r.b.rec(t.stop_cid)
    assert (rec.qty, rec.type, rec.stop, rec.limit) == (10, want_type, want_stop, want_limit)
    assert t.stop_price == want_stop and t.stop_deferred is None and r.pages == []


# ---- protect: the stop id is resolved from its client id ---------------------------------------------------------
def test_a_stop_known_by_client_id_only_is_found_and_left_resting(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    lose_stop(r, t)
    r.oms.protect(t, *book(r))
    cid, bid = t.stop_cid, t.stop_broker_id
    t.stop_broker_id = ""  # the trade file lost the broker id; the outbox leg still has it
    n = len(t.notes)
    r.oms.protect(t, *book(r))
    assert t.stop_broker_id == bid and t.stop_cid == cid and since(t, n) == []
    assert [s.id for s in r.b.resting_stops("ABC")] == [bid]


def test_beside_a_stale_broker_id_the_stop_that_rests_is_the_trades_stop_again(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    old = t.stop_broker_id
    lose_stop(r, t)
    r.oms.protect(t, *book(r))
    rests, t.stop_broker_id = t.stop_broker_id, old  # a stale id: that stop has ended, and another one rests
    n, pages = len(t.notes), list(r.pages)
    r.oms.protect(t, *book(r))
    assert since(t, n) == [["PART_STOP_IS_THE_STOP"]] and t.stop_broker_id == rests
    assert r.pages == pages  # its lots are under a stop: no page says otherwise


# ---- protect: a stop that filled closes the trade -------------------------------------------------------------
# ---- protect: the target size follows the account's row ---------------------------------------------------------
@pytest.mark.parametrize(("row", "stop_qty"), [(6, 6), (1, 1), (0, 10), (None, 10)])
def test_a_stop_sized_to_the_smaller_of_held_and_the_row_counts_as_protection(
    tmp_path: Path, row: int | None, stop_qty: int
) -> None:
    r, t = opened(tmp_path)
    r.b.orders[t.stop_broker_id].qty = stop_qty
    _, orders = book(r)
    positions = {} if row is None else {"ABC": pos(row, 0)}
    n = len(t.notes)
    r.oms.protect(t, positions, orders)
    assert since(t, n) == [] and [s.qty for s in r.b.resting_stops("ABC")] == [stop_qty]


def test_a_stop_being_cancelled_is_waited_for(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.orders[t.stop_broker_id].status = "pending_cancel"
    n = len(t.notes)
    r.oms.protect(t, *book(r))
    assert since(t, n) == [] and r.b.placed == [t.entry_cid] and r.pages == []


# ---- protect: the wrong size is cancelled, confirmed and rested anew ---------------------------------------------
def test_a_wrong_sized_stop_is_cancelled_confirmed_and_rested_for_every_lot(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    old = t.stop_broker_id
    r.b.orders[old].qty = 6
    positions, orders = book(r)  # kept stale: the old stop is still in this list
    n = len(t.notes)
    r.oms.protect(t, positions, orders)
    assert r.b.orders[old].status == "canceled"
    assert since(t, n) == [["PROTECTED", "10"]] and t.rerests == 0 and r.pages == []
    assert r.b.rec(t.stop_cid).qty == 10


def test_a_fill_on_the_stop_during_its_cancel_is_booked_before_the_new_stop(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    old = t.stop_broker_id
    r.b.orders[old].qty = 6
    positions, orders = book(r)
    r.b.slow_cancel = True

    def fill_then_settle() -> None:
        if r.b.pending_cancel:
            r.b.fill(old, "18.90", qty=2)
            r.b.settle()

    r.clock.on_sleep.append(fill_then_settle)
    n = len(t.notes)
    r.oms.protect(t, positions, orders)
    assert t.sells == {old: ["2", "18.90"]} and t.held == 8
    assert since(t, n) == [["PROTECTED", "8"]] and r.b.rec(t.stop_cid).qty == 8


@pytest.mark.parametrize(("filled", "notes"), [(10, [["CLOSED", "stop"]]), (9, [["PROTECTED", "1"]])])
def test_a_resize_whose_cancel_meets_the_stops_fills_closes_or_rests_the_rest(
    tmp_path: Path, filled: int, notes: list[list[str]]
) -> None:
    r, t = opened(tmp_path)
    old = t.stop_broker_id
    _, orders = book(r)
    r.b.slow_cancel = True

    def fill_then_settle() -> None:
        if r.b.pending_cancel:
            r.b.fill(old, "18.90", qty=filled)
            r.b.settle()

    r.clock.on_sleep.append(fill_then_settle)
    n = len(t.notes)
    r.oms.protect(t, {"ABC": pos(9, 9)}, orders)  # the row shows 9: the 10-lot stop is the wrong size
    assert since(t, n) == notes and t.held == 10 - filled
    assert t.state == ("closed" if filled == 10 else "open") and t.exit_reason == ("stop" if filled == 10 else "")


def test_an_unconfirmed_resize_cancel_is_deferred(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    old = t.stop_broker_id
    r.b.orders[old].qty = 6
    r.b.slow_cancel = True
    n = len(t.notes)
    r.oms.protect(t, *book(r))
    assert since(t, n) == [["STOP_RESIZE_DEFERRED"]] and t.stop_broker_id == old and r.b.placed == [t.entry_cid]


# ---- protect: giving up ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("before", "given_up", "fills", "notes"),
    [
        (3, False, True, [["PROTECT_MISSING", "4"], ["PROTECT_GIVEN_UP"]]),
        (3, False, False, [["PROTECT_MISSING", "4"], ["PROTECT_GIVEN_UP"]]),
        (0, True, True, [["PROTECT_MISSING", "1"]]),  # already given up: straight to the close, no second note
        (0, True, False, [["PROTECT_MISSING", "1"]]),
    ],
)
def test_a_lost_stop_past_max_rerest_or_already_given_up_closes_the_position(
    tmp_path: Path, before: int, given_up: bool, fills: bool, notes: list[list[str]]
) -> None:
    r, t = opened(tmp_path)
    t.rerests, t.protect_given_up = before, given_up
    lose_stop(r, t)
    if fills:
        r.fill_sells_when_sleeping("ABC")
    positions, orders = book(r)
    n, start = len(t.notes), to_utc_iso(r.clock())
    r.oms.protect(t, positions, orders)
    assert since(t, n)[: len(notes)] == notes and ["PROTECTED", "10"] not in since(t, n)
    assert ["PROTECT_GIVEN_UP"] not in since(t, n)[len(notes) :]
    assert t.protect_given_up is True and t.exit_reason == "PROTECT_FAILED"
    assert "PROTECT_FAILED_CLOSING_T1" in r.pages and t.give_up_at == start
    sells = [x for x in r.b.orders.values() if x.side == "sell" and x.type == "limit"]
    assert [(x.qty, x.limit) for x in sells] == [(10, Decimal("19.89"))]
    assert t.state == ("closed" if fills else "open")  # unfilled: cancelled after its time, the trade still managed


@pytest.mark.parametrize(("before", "gives_up", "fills"), [(1, False, True), (2, True, True), (2, True, False)])
def test_a_broker_refusal_counts_toward_giving_up_past_max_rerest(
    tmp_path: Path, before: int, gives_up: bool, fills: bool
) -> None:
    r, t = opened(tmp_path)
    t.rerests = before
    lose_stop(r, t)
    r.b.refuse_stop_types = {"stop"}
    if fills:  # the close fills: no later protect() call re-marks the trade given up
        r.fill_sells_when_sleeping("ABC")
    positions, orders = book(r)
    n = len(t.notes)
    r.oms.protect(t, positions, orders)
    assert since(t, n)[:2] == [["PROTECT_MISSING", str(before + 1)], ["STOP_REFUSED_BY_BROKER", "BROKER_REJECTED_422"]]
    assert t.rerests == before + 2 and t.protect_given_up is gives_up and t.stop_cid == "" and t.stop_broker_id == ""
    assert len(t.protect_cids) == 1
    assert t.exit_reason == ("PROTECT_FAILED" if gives_up else "")
    assert ("PROTECT_FAILED_CLOSING_T1" in r.pages) is gives_up


def test_a_local_rate_limit_is_retried_next_poll_and_never_counted(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    lose_stop(r, t)
    t.stop_broker_id = ""
    r.b.local_budget_refusals = 1
    n = len(t.notes)
    r.oms.protect(t, *book(r))
    assert since(t, n) == [["STOP_RATE_LIMITED"]] and t.rerests == 0
    assert r.pages == [] and r.oms.stop_rate_limited == {t.trade_id}  # the gateway's poll pages it, as a condition
    r.oms.protect(t, *book(r))
    assert since(t, n)[1:] == [["PROTECTED", "10"]] and t.rerests == 0


# ---- protect: room for the stop ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("row", "others", "notes", "pages", "stop_qty"),
    [
        (pos(0, 0), 0, [["FLAT_READ_LAGGING"]], [], None),
        (pos(10, 7), 3, [["PROTECTED", "10"]], ["PROTECTED_SHORTFALL_T1", "PROTECTED_SHORTFALL"], 7),
        (pos(10, 0), 10, [["STOP_NO_ROOM", "10", "10"]], ["UNPROTECTED_NO_ROOM_T1", "UNPROTECTED_NO_ROOM"], None),
    ],
)
def test_the_stop_fits_in_the_position_less_other_resting_sells(
    tmp_path: Path, row: Position, others: int, notes: list[list[str]], pages: list[str], stop_qty: int | None
) -> None:
    r, t = opened(tmp_path)
    lose_stop(r, t)
    t.stop_broker_id = ""
    _, orders = book(r)
    if others:
        orders = [*orders, order("x-1", qty=others), order("x-2", symbol="XYZ", qty=5)]
    n = len(t.notes)
    r.oms.protect(t, {"ABC": row}, orders)
    assert since(t, n) == notes and r.pages == pages
    assert [s.qty for s in r.b.resting_stops("ABC")] == ([] if stop_qty is None else [stop_qty])


# ---- the stop-limit watch (E13) -----------------------------------------------------------------------------------
def stop_limited(tmp_path: Path) -> tuple[Rig, Trade]:
    return opened(tmp_path, limits=Limits(stock_stop_limit=True), stop_limit=18.9)


def test_a_traded_through_stop_limit_is_replaced_by_a_plain_stop_after_ten_seconds(tmp_path: Path) -> None:
    r, t = stop_limited(tmp_path)
    old = t.stop_broker_id
    assert r.b.orders[old].type == "stop_limit"
    r.quotes.set("ABC", "18.80", "19.10", last="19.00")  # a print AT the stop is a trade through it
    n = len(t.notes)
    r.oms.protect(t, *book(r))
    first = to_utc_iso(r.clock())
    assert t.stop_crossed_at == first and since(t, n) == []
    r.clock.sleep(9)
    r.oms.protect(t, *book(r))
    assert t.stop_crossed_at == first and since(t, n) == [] and r.pages == []
    r.clock.sleep(1)
    r.oms.protect(t, *book(r))
    assert since(t, n) == [["STOP_LIMIT_UNFILLED"], ["PROTECTED", "10"]]
    assert r.pages == ["STOP_LIMIT_UNFILLED_T1", "STOP_LIMIT_UNFILLED"]
    assert r.b.orders[old].status == "canceled" and t.stop_limit is None and t.stop_crossed_at == ""
    assert TradeStore(r.data / "trades").load_all()[0].stop_crossed_at == ""
    rec = r.b.rec(t.stop_cid)
    assert (rec.type, rec.stop, rec.limit, rec.qty) == ("stop", Decimal(19), None, 10)


def test_a_stop_limit_back_above_its_stop_clears_the_crossing(tmp_path: Path) -> None:
    r, t = stop_limited(tmp_path)
    r.quotes.set("ABC", "18.80", "19.10", last="19.00")
    r.oms.protect(t, *book(r))
    assert t.stop_crossed_at
    r.quotes.set("ABC", "19.00", "19.10", last="19.01")
    r.oms.protect(t, *book(r))
    assert t.stop_crossed_at == "" and TradeStore(r.data / "trades").load_all()[0].stop_crossed_at == ""


# ---- _give_up: one close a minute (E10) ---------------------------------------------------------------------------
@pytest.mark.parametrize(("ago", "closes"), [(59, False), (60, True)])
def test_a_give_up_close_is_tried_once_a_minute(tmp_path: Path, ago: int, closes: bool) -> None:
    r, t = opened(tmp_path)
    t.protect_given_up = True
    earlier = to_utc_iso(r.clock() - dt.timedelta(seconds=ago))
    t.give_up_at = earlier
    r.fill_sells_when_sleeping("ABC")
    start = to_utc_iso(r.clock())
    r.oms._give_up(t, *book(r))
    assert r.pages[:2] == ["PROTECT_FAILED_CLOSING_T1", "PROTECT_FAILED_CLOSING"]
    if closes:
        assert t.give_up_at == start and t.state == "closed"
        assert t.exit_reason == "PROTECT_FAILED"
    else:
        assert t.give_up_at == earlier and t.state == "open" and t.exit_reason == ""


# ---- _tpage: a trade's number that day (E2) ------------------------------------------------------------------------
def test_a_trades_page_number_counts_numbered_trades_of_its_own_day_once(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    others = [("a", t.date, 4), ("b", t.date, 0), ("c", "2026-11-30", 2), ("d", "2026-11-30", 3)]
    for tid, date, no in others:
        r.oms.trades[tid] = dataclasses.replace(t, trade_id=tid, date=date, page_no=no, notes=[])
    r.oms._tpage(t, "CODE")
    assert t.page_no == 2 and r.pages == ["CODE_T2", "CODE"]
    assert TradeStore(r.data / "trades").load_all()[0].page_no == 2
    r.oms.trades["e"] = dataclasses.replace(t, trade_id="e", page_no=9, notes=[])
    r.oms._tpage(t, "AGAIN")
    assert t.page_no == 2 and r.pages[-2:] == ["AGAIN_T2", "AGAIN"]


# ---- _h1_timer ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("ago", "expired"), [(9.999, False), (10, True)])
def test_the_h1_timer_expires_at_exactly_its_seconds(tmp_path: Path, ago: float, expired: bool) -> None:
    r, t = opened(tmp_path)
    t.state, t.h1_started_at = "entering", (r.clock() - dt.timedelta(seconds=ago)).isoformat()
    n = len(t.notes)
    r.oms._h1_timer(t)
    if expired:
        assert since(t, n) == [["H1_TIMER_EXPIRED"]]
        assert r.pages == ["H1_PROTECTION_TIMEOUT_T1", "H1_PROTECTION_TIMEOUT"]
        saved = TradeStore(r.data / "trades").load_all()[0]
        assert (t.state, t.protect_given_up, saved.state, saved.protect_given_up) == ("open", True, "open", True)
    else:
        assert since(t, n) == [] and r.pages == [] and t.state == "entering" and not t.protect_given_up


# ---- _resting_sells -----------------------------------------------------------------------------------------------
def test_other_resting_sells_count_only_working_unheld_sells_of_the_symbol(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.sender.gone.add("gone")
    orders = [
        order("a", qty=1),
        order("b", qty=2, status="partially_filled", typ="stop"),
        order("c", qty=4, status="held", typ="stop"),
        order("d", qty=8, status="canceled"),
        order("e", qty=16, side="buy"),
        order("f", qty=32, symbol="XYZ"),
        order("gone", qty=64),
    ]
    assert r.oms._resting_sells("ABC", orders) == 3
    assert r.oms._resting_sells("XYZ", orders) == 32


# ---- past_deadline, _quote, find ----------------------------------------------------------------------------------
def test_the_poll_deadline_is_reached_at_its_instant(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    assert r.oms.deadline is None and r.oms.past_deadline() is False
    for seconds_left, past in ((-1, True), (0, True), (1, False)):
        r.oms.deadline = r.clock() + dt.timedelta(seconds=seconds_left)
        assert r.oms.past_deadline() is past


def test_an_option_trade_reads_its_quote_as_an_option(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    o = dataclasses.replace(t, trade_id="opt", asset_class=AssetClass.OPTION, symbol=OCC)
    r.quotes.set(OCC, "1.00", "1.20")
    q = r.oms._quote(o)
    assert q is not None and q.feed == "opra" and r.oms.marks["opt"] == (Decimal("1.10"), q.ts)


def test_find_looks_only_at_the_engines_active_trades(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    assert r.oms.find("gap_hunter", "ABC") is t
    assert r.oms.find("options_clone", "ABC") is None and r.oms.find("gap_hunter", "XYZ") is None
    t.state = "closed"
    assert r.oms.find("gap_hunter", "ABC") is None
