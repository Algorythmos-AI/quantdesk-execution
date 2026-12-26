"""Reconciliation's exact findings, pinned where the mutation run found them loose.

Pins: which working orders are ours (id prefix, OTO group from a trade or an outbox leg, stop leg id); the exact
`Report.codes` list, its order and its dedup; which stray buys are cancelled (`cancelled`, and the broker's order);
late evidence applied as RECONCILE; the position findings at their boundaries (held by all trades of a symbol,
deliveries counted as known, SHORT vs UNKNOWN vs SHORTFALL); and the excess-sell rule: which sells count, `excess`,
the E4 two-poll rule with `confirmed_excess`, the fresh-read guard, the OTO leg of a live entry, newest first, and
stopping exactly when the resting quantity is back within the position.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest

from doubles.rig import Rig
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.reconcile.poll import Report, reconcile
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, Position

IID = "qd-gap_hunter-20261201-0123456789abcdef"


class _Sym(str):
    """A symbol whose place in a set is fixed by `rank`, so the order symbols are visited in is deterministic."""

    rank: int

    def __new__(cls, s: str, rank: int) -> _Sym:
        o = super().__new__(cls, s)
        o.rank = rank
        return o

    def __hash__(self) -> int:
        return self.rank


def armed(tmp: Path) -> Rig:
    r = Rig(tmp)
    r.arm()
    return r


def pos(sym: str, qty: int) -> Position:
    return Position(sym, qty, 0, Decimal("20.00"), AssetClass.STOCK)


def bo(
    oid: str,
    cid: str,
    side: str = "buy",
    qty: int = 10,
    *,
    symbol: str = "ABC",
    status: str = "new",
    group: str | None = None,
    limit: str = "20.00",
) -> BrokerOrder:
    return BrokerOrder(
        oid,
        cid,
        symbol,
        side,  # type: ignore[arg-type]
        qty,
        0,
        "limit",
        Decimal(limit),
        None,
        "day",
        status,
        group_id=group,
    )


def req(cid: str, side: str = "buy", qty: int = 10, symbol: str = "ABC") -> OrderRequest:
    return OrderRequest(
        client_order_id=cid,
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        qty=qty,
        type="limit",
        tif="day",
        asset_class=AssetClass.STOCK,
        limit_price=Decimal("20.00"),
    )


def leg_of(r: Rig, cid: str, side: str = "buy", kind: str = "entry") -> Leg:
    return r.outbox.sent(kind, IID, "gap_hunter", req(cid, side), must_journal=True)


def run(
    r: Rig,
    positions: Mapping[str, Position],
    orders: list[BrokerOrder],
    confirmed: set[str] | None = None,
    deliveries: Mapping[str, int] | None = None,
) -> Report:
    rep = reconcile(r.oms, positions, orders, confirmed, deliveries)
    assert isinstance(rep, Report)
    return rep


# ---- orders ---------------------------------------------------------------------------------------------------
STRAY = bo("b-stray", f"{IID}-e5")


@pytest.mark.parametrize(
    ("orders", "codes", "cancelled"),
    [
        ([bo("b-1", "manual-1", status="canceled")], [], []),
        ([bo("b-1", "manual-1", status="canceled"), STRAY], ["STRAY_ORDER_CANCELLED"], ["b-stray"]),
        ([bo("b-1", "manual-1"), STRAY], ["UNKNOWN_ORDER", "STRAY_ORDER_CANCELLED"], ["b-stray"]),
        ([bo("b-2", "manual-2", group="g-other")], ["UNKNOWN_ORDER"], []),
        ([bo("b-1", f"{IID}-x5", "sell")], [], []),
        (
            [STRAY, bo("b-1", "manual-1"), bo("b-3", f"{IID}-e6")],
            ["STRAY_ORDER_CANCELLED", "UNKNOWN_ORDER"],
            ["b-stray", "b-3"],
        ),
    ],
)
def test_working_orders_that_are_not_ours_are_unknown_and_our_stray_buys_are_cancelled(
    tmp_path: Path, orders: list[BrokerOrder], codes: list[str], cancelled: list[str]
) -> None:
    r = armed(tmp_path)
    rep = run(r, {}, orders)
    assert rep.codes == codes  # each code once, in the order first found
    assert rep.cancelled == cancelled
    assert rep.clean is ("UNKNOWN_ORDER" not in codes)


def test_a_stray_buy_is_cancelled_at_the_broker(tmp_path: Path) -> None:
    r = armed(tmp_path)
    o = r.b.place(req(f"{IID}-e5"))
    rep = run(r, {}, r.b.open_orders())
    assert rep.cancelled == [o.id] and rep.codes == ["STRAY_ORDER_CANCELLED"]
    assert r.b.orders[o.id].status == "canceled"


def test_an_order_with_a_legs_client_id_but_other_terms_is_unknown_leg_evidence(tmp_path: Path) -> None:
    r = armed(tmp_path)
    leg = leg_of(r, f"{IID}-e0")
    rep = run(r, {}, [bo("b-1", leg.cid, qty=7), STRAY])
    assert rep.codes == ["UNKNOWN_LEG_EVIDENCE", "STRAY_ORDER_CANCELLED"]
    assert leg.state is S.SENT and not rep.clean


def test_an_order_of_a_known_leg_is_applied_as_reconcile_evidence_and_left_working(tmp_path: Path) -> None:
    r = armed(tmp_path)
    leg = leg_of(r, f"{IID}-e0")
    rep = run(r, {}, [bo("b-1", leg.cid), STRAY])
    assert rep.codes == ["STRAY_ORDER_CANCELLED"] and rep.cancelled == ["b-stray"]
    assert leg.state is S.WORKING and leg.broker_id == "b-1"
    events = [(x["event"], x["reason_code"]) for x in r.journal.records() if x.get("client_order_id") == leg.cid]
    assert ("resolved", "FOUND_RECONCILE") in events


@pytest.mark.parametrize(("side", "cancels"), [("buy", True), ("sell", False)])
def test_a_working_buy_of_a_leg_believed_refused_is_cancelled_but_a_sell_is_not(
    tmp_path: Path, side: str, cancels: bool
) -> None:
    r = armed(tmp_path)
    r.b.pos["ABC"] = [10, Decimal(20), AssetClass.STOCK]
    cid = f"{IID}-e0" if side == "buy" else f"{IID}-x0"
    leg = leg_of(r, cid, side, "entry" if side == "buy" else "exit")
    r.outbox.refused(leg, "BROKER_REJECTED_403")
    o = r.b.place(req(cid, side))
    rep = run(r, {"ABC": pos("ABC", 10)} if side == "sell" else {}, r.b.open_orders())
    assert rep.cancelled == ([o.id] if cancels else [])
    assert rep.codes == (["STRAY_ORDER_CANCELLED"] if cancels else ["UNKNOWN_POSITION"])
    assert r.b.orders[o.id].status == ("canceled" if cancels else "new")


def test_the_working_entry_of_an_aborted_trade_is_cancelled(tmp_path: Path) -> None:
    r = armed(tmp_path)
    _, t = r.entered(fill=False)
    t.state = "aborted"
    entry = r.b.rec(t.entry_cid)
    rep = run(r, {}, r.b.open_orders())
    assert rep.cancelled == [entry.id] and rep.codes == ["STRAY_ORDER_CANCELLED"]
    assert entry.status == "canceled"


def test_an_order_in_a_group_only_an_outbox_leg_knows_is_ours(tmp_path: Path) -> None:
    r = armed(tmp_path)
    leg = leg_of(r, f"{IID}-e0")
    r.outbox.evidence(leg.cid, bo("b-1", leg.cid, group="g-z"))
    rep = run(r, {}, [bo("b-2", "uuid-b-1", "sell", group="g-z")])
    assert rep.codes == []


def test_a_foreign_buy_in_our_group_is_neither_unknown_nor_cancelled(tmp_path: Path) -> None:
    r = armed(tmp_path)
    _, t = r.entered()
    orders = [*r.b.open_orders(), bo("b-9", "uuid-9", "buy", group=t.group_id)]
    rep = run(r, {"ABC": pos("ABC", 10)}, orders)
    assert rep.codes == [] and rep.cancelled == []


# ---- positions ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("positions", "deliveries", "codes"),
    [
        ({"ABC": 10}, None, []),
        ({"ABC": 11}, None, ["UNKNOWN_POSITION"]),
        ({"ABC": 9}, None, ["POSITION_SHORTFALL"]),
        ({}, None, ["POSITION_SHORTFALL"]),
        ({"ABC": -1}, None, ["SHORT_POSITION", "POSITION_SHORTFALL"]),
        ({"ABC": 10, "XYZ": 0}, None, []),
        ({"ABC": 10, "XYZ": 1}, None, ["UNKNOWN_POSITION"]),
        ({"ABC": 10, "XYZ": 1}, {}, ["UNKNOWN_POSITION"]),
        ({"ABC": 10, "XYZ": 1}, {"OTHER": 5}, ["UNKNOWN_POSITION"]),
        ({"ABC": 10, "XYZ": 1}, {"XYZ": -3}, ["UNKNOWN_POSITION"]),
        ({"ABC": 10, "XYZ": 5}, {"XYZ": 5}, []),
        ({"ABC": 10, "XYZ": 6}, {"XYZ": 5}, ["UNKNOWN_POSITION"]),
        ({"ABC": 11, "XYZ": -2}, None, ["UNKNOWN_POSITION", "SHORT_POSITION"]),
        ({"ABC": 110}, {"ABC": 100}, []),  # the engine's ten, and a delivery no trade holds yet
        ({"ABC": 111}, {"ABC": 100}, ["UNKNOWN_POSITION"]),
    ],
)
def test_position_findings_at_their_boundaries(
    tmp_path: Path, positions: dict[str, int], deliveries: dict[str, int] | None, codes: list[str]
) -> None:
    r = armed(tmp_path)
    r.entered()  # one trade holding 10 ABC
    rep = run(r, {s: pos(s, q) for s, q in positions.items()}, [], deliveries=deliveries)
    assert rep.codes == codes
    assert rep.clean is (codes == [])


@pytest.mark.parametrize(("qty", "codes"), [(20, []), (21, ["UNKNOWN_POSITION"]), (15, ["POSITION_SHORTFALL"])])
def test_the_trades_of_one_symbol_hold_together(tmp_path: Path, qty: int, codes: list[str]) -> None:
    r = armed(tmp_path)
    _, t = r.entered()
    twin = dataclasses.replace(t, trade_id=t.trade_id[:-4] + "ffff")
    r.oms.trades[twin.trade_id] = twin
    assert run(r, {"ABC": pos("ABC", qty)}, []).codes == codes


# ---- excess sells: which count --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("order", "xyz", "excess"),
    [
        (bo("b-1", f"{IID}-x1", "sell", 1, symbol="XYZ"), None, True),
        (bo("b-1", f"{IID}-x1", "sell", 1, symbol="XYZ"), 0, True),
        (bo("b-1", f"{IID}-x1", "sell", 1, symbol="XYZ"), 1, False),
        (bo("b-1", f"{IID}-x1", "sell", 2, symbol="XYZ"), 1, True),
        (bo("LEG", "uuid-1", "sell", 1, symbol="XYZ"), None, True),
        (bo("b-1", "uuid-1", "sell", 1, symbol="XYZ", group="GROUP"), None, True),
        (bo("b-1", "uuid-1", "sell", 1, symbol="XYZ"), None, False),
        (bo("b-1", f"{IID}-x1", "sell", 1, symbol="XYZ", status="canceled"), None, False),
        (bo("b-1", f"{IID}-x1", "sell", 1, symbol="XYZ", status="held"), None, False),
        (bo("b-1", f"{IID}-x1", "buy", 1, symbol="XYZ"), None, False),
    ],
)
def test_only_our_working_released_sells_count_towards_an_excess(
    tmp_path: Path, order: BrokerOrder, xyz: int | None, excess: bool
) -> None:
    r = armed(tmp_path)
    _, t = r.entered()
    if order.id == "LEG":
        order = dataclasses.replace(order, id=t.stop_broker_id)
    if order.group_id == "GROUP":
        order = dataclasses.replace(order, group_id=t.group_id)
    positions = {"ABC": pos("ABC", 10)}
    if xyz is not None:
        positions["XYZ"] = pos("XYZ", xyz)
    rep = run(r, positions, [order], confirmed=set())
    assert rep.excess == ({"XYZ"} if excess else set())
    assert rep.cancelled == [] or order.side == "buy"


# ---- excess sells: what is cancelled --------------------------------------------------------------------------
def sells(r: Rig, qtys: list[int], held: int, symbol: str = "ABC", first: int = 0) -> list[BrokerOrder]:
    """Our sells resting at the broker, oldest first, one second apart; then the broker holds `held`."""
    r.b.pos[symbol] = [sum(qtys), Decimal(20), AssetClass.STOCK]
    out = []
    for i, q in enumerate(qtys):
        r.clock.t += dt.timedelta(seconds=1)
        out.append(r.b.place(req(f"{IID}-x{first + i}", "sell", q, symbol)))
    if held:
        r.b.pos[symbol][0] = held
    else:
        del r.b.pos[symbol]
    return out


@pytest.mark.parametrize(
    ("qtys", "held", "cancel"),
    [
        ([5, 5, 5], 10, [2]),
        ([4, 1], 3, [1, 0]),
        ([2, 2, 2], 1, [2, 1, 0]),
        ([1], -1, [0]),
        ([1], 0, [0]),
    ],
)
def test_excess_sells_are_cancelled_newest_first_until_the_rest_fits_the_position(
    tmp_path: Path, qtys: list[int], held: int, cancel: list[int]
) -> None:
    r = armed(tmp_path)
    placed = sells(r, qtys, held)
    positions = {"ABC": pos("ABC", held)} if held else {}
    rep = run(r, positions, list(reversed(r.b.open_orders())), confirmed={"ABC"})
    assert rep.cancelled == [placed[i].id for i in cancel]
    assert "EXCESS_SELLS_CANCELLED" in rep.codes and rep.excess == {"ABC"}
    assert [r.b.orders[o.id].status for o in placed] == [
        "canceled" if i in cancel else "new" for i in range(len(placed))
    ]


def test_sells_that_exactly_fit_the_position_need_no_fresh_read_and_cancel_nothing(tmp_path: Path) -> None:
    r = armed(tmp_path)
    sells(r, [5, 5], 10)
    r.b.calls.clear()
    rep = run(r, {"ABC": pos("ABC", 10)}, r.b.open_orders(), confirmed={"ABC"})
    assert rep.cancelled == [] and rep.excess == set()
    assert "position" not in r.b.calls


def test_a_sell_with_no_submit_time_counts_as_the_oldest(tmp_path: Path) -> None:
    r = armed(tmp_path)
    placed = sells(r, [5, 5], 5)
    orders = r.b.open_orders()
    orders = [dataclasses.replace(orders[0], submitted_at=None), orders[1]]
    rep = run(r, {"ABC": pos("ABC", 5)}, list(reversed(orders)), confirmed={"ABC"})
    assert rep.cancelled == [placed[1].id]


def test_a_sell_the_fresh_read_shows_done_for_the_day_is_not_resting(tmp_path: Path) -> None:
    r = armed(tmp_path)
    placed = sells(r, [5, 5], 5)
    stale = r.b.open_orders()
    r.b.orders[placed[0].id].status = "done_for_day"
    rep = run(r, {"ABC": pos("ABC", 5)}, stale, confirmed={"ABC"})
    assert rep.cancelled == [] and rep.excess == {"ABC"}


def test_the_oto_leg_of_a_live_entry_is_never_cancelled_but_an_older_sell_is(tmp_path: Path) -> None:
    r = armed(tmp_path)
    entry = leg_of(r, f"{IID}-e0")
    r.outbox.evidence(entry.cid, bo("b-live", entry.cid, group="g-live"))
    placed = sells(r, [5, 5], 5)
    orders = r.b.open_orders()
    orders[1] = dataclasses.replace(orders[1], group_id="g-live")
    rep = run(r, {"ABC": pos("ABC", 5)}, orders, confirmed={"ABC"})
    assert rep.cancelled == [placed[0].id]


def two_symbols(r: Rig, a: list[int], a_held: int, b: list[int], b_held: int) -> tuple[_Sym, _Sym, list[BrokerOrder]]:
    """Sells in AAA (visited first) and BBB (visited second)."""
    sa, sb = _Sym("AAA", 1), _Sym("BBB", 2)
    pa = sells(r, a, a_held, "AAA")
    pb = sells(r, b, b_held, "BBB", first=len(a))
    orders = [dataclasses.replace(o, symbol=sa) for o in pa] + [dataclasses.replace(o, symbol=sb) for o in pb]
    return sa, sb, orders


@pytest.mark.parametrize(
    ("aaa", "confirmed_bbb_only", "fail_reads", "excess", "cancel"),
    [
        ([5, 5], True, 0, ["AAA", "BBB"], 3),  # AAA seen once (waits), BBB seen twice (cancelled)
        ([5], False, 0, ["BBB"], 2),  # AAA has no excess: BBB is still looked at
        ([5, 5], False, 1, ["AAA", "BBB"], 3),  # AAA's fresh read fails: nothing of AAA is cancelled, BBB is
    ],
)
def test_what_happens_to_the_first_symbol_never_stops_the_next_symbols_cancel(
    tmp_path: Path, aaa: list[int], confirmed_bbb_only: bool, fail_reads: int, excess: list[str], cancel: int
) -> None:
    r = armed(tmp_path)
    sa, sb, orders = two_symbols(r, aaa, 5, [5, 5], 5)
    r.b.fail_reads = fail_reads
    rep = run(r, {sa: pos(sa, 5), sb: pos(sb, 5)}, orders, confirmed={sb} if confirmed_bbb_only else None)
    assert sorted(rep.excess) == excess
    assert rep.cancelled == [orders[cancel].id]
    assert [r.b.orders[o.id].status for o in orders[: len(aaa)]] == ["new"] * len(aaa)
