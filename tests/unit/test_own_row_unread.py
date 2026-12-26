"""FW-2: an answer that cannot be read about a contract we hold is no answer. It is not "0 held": on that the service
took its own resting stop for a sell too many, cancelled it, rested none and refused every close.

The positions, all of them and one, go through the real adapter, over a transport that answers from the double."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.night import NightRig, disarm_codes
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import RateBudget
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, option_entry, polls

POLL_S = 2.0
Row = dict[str, Any]
BAD: dict[str, Callable[[Row], Any]] = {
    "null": lambda row: None,
    "empty": lambda row: {},
    "no-quantity": lambda row: {k: v for k, v in row.items() if k != "qty"},
    "quantity-null": lambda row: row | {"qty": None},
    "quantity-text": lambda row: row | {"qty": "abc"},
    "no-symbol-either": lambda row: row | {"qty": None, "symbol": None},
}
KINDS = pytest.mark.parametrize("kind", list(BAD))
FOREIGN = [
    pytest.param(None, id="null"),
    pytest.param({}, id="empty"),
    pytest.param({"symbol": "XYZ", "qty": None}, id="named"),
]


class Wire:
    """`bad`: what becomes of our own row while it is set; `beside`: rows of the list that are not ours, `after` ours."""

    def __init__(self, r: Rig) -> None:
        self.r, self.held = r, r.b.positions
        self.bad: Callable[[Row], Any] | None = None
        self.beside: list[Any] = []
        self.after: list[Any] = []
        self.garbled = False  # no positions answer is what it should be
        self.only = ""  # "list" or "one": the other read is good
        key = SecretStr("k" * 20)

        def mono() -> float:
            return r.clock().timestamp()

        real = verified_adapter(
            key,
            key,
            Environment.PAPER,
            transport=httpx.MockTransport(self.answer),
            monotonic=mono,
            budget=RateBudget(monotonic=mono),
        )
        r.b.positions = real.positions  # type: ignore[method-assign]
        r.b.position = real.position  # type: ignore[method-assign]

    def answer(self, q: httpx.Request) -> httpx.Response:
        rows: list[Any] = [
            {
                "symbol": p.symbol,
                "qty": str(p.qty),
                "qty_available": str(p.qty_available),
                "avg_entry_price": str(p.avg_entry_price),
                "current_price": str(p.current_price),
                "asset_class": "us_option" if p.asset_class is AssetClass.OPTION else "us_equity",
            }
            for p in self.held()
        ]
        one = unquote(q.url.path).removeprefix("/v2/positions").strip("/")
        if one:
            rows = [x for x in rows if x["symbol"] == one]
            if not rows:
                return httpx.Response(404)
        if self.only and self.only != ("one" if one else "list"):
            return httpx.Response(200, content=json.dumps(rows[0] if one else rows))
        if self.garbled:
            return httpx.Response(200, content='"x"')
        if self.bad is not None:
            rows = [self.bad(x) for x in rows]
        return httpx.Response(
            200, content=json.dumps(rows[0] if one else [*self.beside, *rows, *self.after])
        )  # `null` too


def night(tmp_path: Path) -> tuple[Rig, Trade, Wire]:
    r = NightRig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r)
    return r, t, Wire(r)


def stopped(r: Rig) -> list[str]:
    """Every disarm but the row a new journal begins with."""
    return [x for x in disarm_codes(r) if x != "OWNER"]


def our_sells(r: Rig) -> list[str]:
    return [x.id for x in r.b.orders.values() if x.symbol == OCC and x.side == "sell"]


def untouched(r: Rig, t: Trade, before: list[str]) -> None:
    """The one stop rests as it did, nothing was sent or cancelled, and nothing was held against the night."""
    assert [x.id for x in r.b.resting_stops(OCC)] == [t.stop_broker_id] and our_sells(r) == before
    assert r.b.held_qty(OCC) == t.held == 1 and t.state in ("open", "exiting")
    assert stopped(r) == [] and r.gw.armed()
    assert not {"POSITION_SHORTFALL", "EXCESS_SELLS_CANCELLED"} & {*r.gw.reconcile_codes, *r.pages}


def flat_by_one_sell(r: Rig, before: list[str]) -> None:
    assert r.b.held_qty(OCC) == 0 and len(our_sells(r)) == len(before) + 1 and r.b.resting_stops(OCC) == []


# ---- the adapter ----------------------------------------------------------------------------------------------------
@KINDS
def test_fw2_one_position_that_says_nothing_is_a_failed_read(tmp_path: Path, kind: str) -> None:
    r, _, w = night(tmp_path)
    w.bad = BAD[kind]
    with pytest.raises(TransportError):
        r.b.position(OCC)


def test_fw2_a_plain_zero_and_a_404_are_nothing_held(tmp_path: Path) -> None:
    r, _, w = night(tmp_path)
    w.bad = lambda row: row | {"qty": "0"}
    zero = r.b.position(OCC)
    assert zero is not None and zero.qty == 0
    assert r.b.position("XYZ") is None


# ---- the stop rests -------------------------------------------------------------------------------------------------
@KINDS
@pytest.mark.parametrize("n", [1, 2, 3, 150])
def test_fw2_the_resting_stop_stays(tmp_path: Path, kind: str, n: int) -> None:
    r, t, w = night(tmp_path)
    before = our_sells(r)
    w.bad = BAD[kind]
    polls(r, n * POLL_S, every=POLL_S)
    untouched(r, t, before)
    w.bad = None  # the way back
    polls(r, 60, every=POLL_S)
    untouched(r, t, before)
    assert r.gw.view_fresh() and r.gw.reconcile_codes == []


@pytest.mark.parametrize("readable_first", [True, False])
def test_fw2_a_second_unreadable_row_of_our_symbol(tmp_path: Path, readable_first: bool) -> None:
    """The gateway keeps the last row of a symbol: when that is the unreadable one, ours was not read."""
    r, t, w = night(tmp_path)
    before, row = our_sells(r), {"symbol": OCC, "qty": None}
    w.after, w.beside = ([row], []) if readable_first else ([], [row])
    polls(r, 60, every=POLL_S)
    untouched(r, t, before)


# ---- before the first stop ------------------------------------------------------------------------------------------
@KINDS
def test_fw2_a_lot_just_bought_gets_its_stop_with_the_first_readable_answer(tmp_path: Path, kind: str) -> None:
    r = NightRig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    w = Wire(r)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    w.bad = BAD[kind]
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    polls(r, 20, every=POLL_S)
    assert stopped(r) == [] and "POSITION_SHORTFALL" not in r.gw.reconcile_codes
    w.bad = None
    polls(r, 3 * POLL_S, every=POLL_S)
    untouched(r, r.trade(doc), our_sells(r))
    assert len(our_sells(r)) == 1


# ---- a close is wanted ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["null", "quantity-text", "no-symbol-either"])
@pytest.mark.parametrize("how", ["exit", "kill3", "15:50"])
@pytest.mark.parametrize("seconds", [4, 60])
def test_fw2_a_close_waits_under_its_stop_and_goes_out_once_after(
    tmp_path: Path, kind: str, how: str, seconds: int
) -> None:
    r, t, w = night(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    before = our_sells(r)
    if how == "15:50":
        r.clock.t = dt.datetime.combine(r.gw.ny_date(), dt.time(15, 49, 50), tzinfo=ET)
        polls(r, 4, every=POLL_S)
    w.bad, doc = BAD[kind], exit_intent(r)
    if how == "kill3":
        r.kill(3, ENGINE)
    start = r.clock()

    def go(s: float) -> None:
        until = r.clock() + dt.timedelta(seconds=s)
        while r.clock() < until and r.b.held_qty(OCC):
            if how == "exit":
                r.submit(doc)
            polls(r, POLL_S, every=POLL_S)

    go(seconds + (10 if how == "15:50" else 0))
    assert (r.clock() - start).total_seconds() >= seconds  # it was held all the while
    assert [x.id for x in r.b.resting_stops(OCC)] == [t.stop_broker_id] and our_sells(r) == before
    assert not {"POSITION_SHORTFALL", "EXCESS_SELLS_CANCELLED"} & {*r.gw.reconcile_codes, *r.pages}
    w.bad = None
    go(60)
    flat_by_one_sell(r, before)


# ---- a row that is not ours -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("row", FOREIGN)
@pytest.mark.parametrize("how", ["exit", "kill3", "15:50"])
def test_fw2_a_bad_row_beside_our_good_one_holds_no_close_back(tmp_path: Path, row: Any, how: str) -> None:
    r, _, w = night(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    before = our_sells(r)
    w.beside = [row]
    polls(r, 60, every=POLL_S)
    assert our_sells(r) == before and r.gw.view_fresh()
    if how == "15:50":
        r.clock.t = dt.datetime.combine(r.gw.ny_date(), dt.time(15, 50), tzinfo=ET)
    elif how == "kill3":
        r.kill(3, ENGINE)
    else:
        r.submit(exit_intent(r))
    took = polls(r, 60, until=lambda: r.b.held_qty(OCC) == 0, every=POLL_S)
    flat_by_one_sell(r, before)
    assert took <= 15


@pytest.mark.parametrize("row", FOREIGN)
@pytest.mark.parametrize("told", [True, False])
def test_fw2_our_stop_that_fills_beside_a_bad_row(tmp_path: Path, row: Any, told: bool) -> None:
    """Our row is gone because the lot is sold, and the bad row could be ours. The trade stream tells the fill, and the
    trade closes at once. With the stream silent too it waits for the first answer read whole, and sends nothing."""
    r, t, w = night(tmp_path)
    w.beside, before = [row], our_sells(r)
    polls(r, 10, every=POLL_S)
    stop = r.b.rec(t.stop_broker_id)
    r.b.fill(stop.id, "1.50")
    if told:
        r.gw.on_trade_update(TradeUpdate("fill", r.b.view(stop), Decimal("1.50"), 1, 0, "x", ""))
    polls(r, 120, every=POLL_S)
    assert (t.state == "closed") is told and r.gw.view_fresh() is told
    w.beside = []
    polls(r, 10, every=POLL_S)
    assert t.state == "closed" and r.gw.view_fresh() and our_sells(r) == before and stopped(r) == []


# ---- as a read that failed ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("how", ["nothing", "exit", "kill3", "15:50", "restart"])
def test_fw2_our_unread_row_goes_the_way_of_a_failed_read(tmp_path: Path, how: str) -> None:
    """The same pages, orders, notes and disarms, for six minutes and after, as when no positions answer is a list."""

    def scene(own_row: bool) -> Any:
        r, _, w = night(tmp_path / str(own_row))
        r.fill_sells_when_sleeping(OCC)
        if how == "15:50":
            r.clock.t = dt.datetime.combine(r.gw.ny_date(), dt.time(15, 49, 50), tzinfo=ET)
            polls(r, 4, every=POLL_S)
        w.bad, w.garbled, doc = BAD["quantity-null"] if own_row else None, not own_row, exit_intent(r)
        if how == "restart":
            r.holder = "execution.serve.2"
            r.restart()
        if how == "kill3":
            r.kill(3, ENGINE)
        seen = []
        for n in range(230):
            if n == 180:
                w.bad, w.garbled = None, False
            if how == "exit" and r.b.held_qty(OCC):
                r.submit(doc)
            polls(r, POLL_S, every=POLL_S)
            seen.append((r.b.held_qty(OCC), len(our_sells(r)), len(r.b.resting_stops(OCC)), r.gw.armed()))
        (t,) = r.oms.trades.values()
        assert all(rests == 1 for _, _, rests, _ in seen[:180])  # the stop rests as long as nothing is read
        return seen, r.pages, stopped(r), r.gw.reconcile_codes, [x[1:2] for x in t.notes], t.state

    assert scene(True) == scene(False)


# ---- one of the two reads alone -------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["null", "quantity-text"])
@pytest.mark.parametrize("only", ["list", "one"])
@pytest.mark.parametrize("how", ["nothing", "exit", "kill3", "15:50"])
@pytest.mark.parametrize("late", [False, True])
def test_fw2_only_one_of_the_two_reads_is_bad(tmp_path: Path, kind: str, only: str, how: str, late: bool) -> None:
    """The stop rests until a sell goes, and nothing disarms for a row nobody could read. Only the list bad: a close
    goes out while the last whole view is under 30 s old, as after any failed read; asked for `late` (a minute in) it
    waits under its stop. Only the single read bad: it waits, too. Either way it goes with the first good answer."""
    r, t, w = night(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    before, doc = our_sells(r), exit_intent(r)
    if how == "15:50":
        at = dt.time(15, 48, 50) if late else dt.time(15, 49, 50)
        r.clock.t = dt.datetime.combine(r.gw.ny_date(), at, tzinfo=ET)
        polls(r, 4, every=POLL_S)
    w.bad, w.only = BAD[kind], only

    def go(s: float, asked: bool = True) -> None:
        until = r.clock() + dt.timedelta(seconds=s)
        while r.clock() < until and r.b.held_qty(OCC):
            if asked and how == "exit":
                r.submit(doc)
            polls(r, POLL_S, every=POLL_S)
            if not our_sells(r)[len(before) :]:
                assert [x.id for x in r.b.resting_stops(OCC)] == [t.stop_broker_id]
            assert not {"POSITION_SHORTFALL", "EXCESS_SELLS_CANCELLED"} & {*r.gw.reconcile_codes, *r.pages}

    if late:
        go(60, asked=False)
    if how == "kill3":
        r.kill(3, ENGINE)
    go(24)
    goes = only == "list" and not late and how != "nothing"
    if goes:
        flat_by_one_sell(r, before)
    else:
        assert our_sells(r) == before and r.b.held_qty(OCC) == 1
        go(280)
        assert our_sells(r) == before and [x.id for x in r.b.resting_stops(OCC)] == [t.stop_broker_id]
    # an exit the engine asks for five minutes in vain latches, whatever held it back: the only disarm there is
    assert stopped(r) == (["LATCH"] if how == "exit" and only == "one" else [])
    w.bad = None
    go(60)
    if how == "nothing":
        untouched(r, t, before)
    else:
        flat_by_one_sell(r, before)


# ---- the calls it takes ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("late", [False, True])
def test_fw2_a_bad_list_takes_no_call_from_an_exit(tmp_path: Path, late: bool) -> None:
    """Every read, send and cancel through the adapter's one call budget. With the list bad to the end nothing looks
    for a sell too many, so no poll takes a protective call for it: an exit is never held back by our own budget. The
    reads for the closes are what they are after any failed read, and leave the calls of a close (`_closing_view`)."""

    def scene(garbled: bool) -> tuple[list[str], dict[str, int], int]:
        r = NightRig(tmp_path / str(garbled))
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
        t = option_entry(r)
        w = Wire(r)
        held = w.held
        r.b.positions = held  # type: ignore[method-assign]
        net = RealReads(r)
        w.only = "list"
        asked: list[tuple[float, str]] = []

        def answer(q: httpx.Request) -> httpx.Response:
            path = unquote(q.url.path)
            asked.append((r.clock().timestamp(), path if path.startswith("/v2/positions") else "other"))
            return w.answer(q) if path.startswith("/v2/positions") else net._answer(q)

        net.real._c._transport = httpx.MockTransport(answer)
        take = net.budget.take

        def counted(pool: Any, *a: Any, **kw: Any) -> None:
            take(pool, *a, **kw)
            asked.append((r.clock().timestamp(), str(pool)))

        net.budget.take = counted  # type: ignore[assignment]
        del net.real.positions
        r.b.positions, r.b.position = net.real.positions, net.real.position  # type: ignore[method-assign]
        r.fill_sells_when_sleeping(OCC)
        w.bad, w.garbled, doc = None if garbled else BAD["null"], garbled, exit_intent(r)
        if late:
            polls(r, 60, every=POLL_S)
        start = r.clock()
        for n in range(600):
            if n % 5 == 0 and r.b.held_qty(OCC):  # as the bot does, every 10 s
                r.submit(doc)
            polls(r, POLL_S, every=POLL_S)
        notes = [str(x[1]) for x in t.notes]
        most = {
            k: max((sum(k == b and 0 <= y - a < 60 for y, b in asked) for a, _ in asked), default=0)
            for k in (f"/v2/positions/{OCC}", "priority")
        }
        assert (r.clock() - start).total_seconds() >= 1200
        return notes, most, r.b.held_qty(OCC)

    notes, most, left = scene(False)
    assert "EXIT_DEFERRED_BUDGET" not in notes
    assert left == (1 if late else 0)
    assert most["priority"] <= 10 and most[f"/v2/positions/{OCC}"] <= 2  # of 20 protective calls a minute
    plain = scene(True)
    assert (notes, left) == (plain[0], plain[2]) and most["priority"] <= plain[1]["priority"]


# ---- what stays as it was -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("gone", ["zero", "absent"])
def test_fw2_a_whole_answer_without_our_lot_is_still_nothing_held(tmp_path: Path, gone: str) -> None:
    r, _, w = night(tmp_path)
    if gone == "zero":
        w.bad = lambda row: row | {"qty": "0"}
    else:
        r.b.pos.pop(OCC)
    assert len(r.b.resting_stops(OCC)) == 1
    polls(r, 10, every=POLL_S)
    assert "POSITION_SHORTFALL" in r.gw.reconcile_codes and stopped(r) != []
    assert r.b.resting_stops(OCC) == [] and "EXCESS_SELLS_CANCELLED" in r.pages + r.gw.reconcile_codes  # else: a short
