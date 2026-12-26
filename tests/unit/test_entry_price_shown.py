"""FP-2: the broker tells the entry's fill without its price. While any trade holds a lot no read is made for a price: one
read without an answer (13 s) makes every call look that slow to the rule for a lost database for two minutes, and it then
never closes. The engine still needs the price, so it is taken from the positions the poll has read anyway, when that row
can be this trade's only. The order's own price takes its place as soon as it is told."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.night import PatientRig
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.alpaca import parse_position
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest, Position
from unit.test_database_lost import Store
from unit.test_t1_t2_exit_and_restart import ENGINE, polls
from unit.test_two_stops import resting

SHOWN = "ENTRY_PRICE_SHOWN"
OTHER = "DEF261222C00021000"
Rows = Callable[[list[Position]], list[Position]]


def _rig(tmp: Path, *, slow: float = 0.0) -> tuple[Rig, RealReads]:
    r = PatientRig(tmp)
    r.lease_store = Store(r.clock)
    r.build()
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
    net = RealReads(r, slow=slow)
    r.gw.on_stream_state(True)
    return r, net


def _buy(r: Rig, *, qty: int = 1, occ: str = OCC, symbol: str = "ABC") -> Trade:
    r.quotes.set(occ, "1.98", "2.00")
    doc = r.intent(
        engine=ENGINE, symbol=symbol, option=True, occ=occ, qty=qty, limit=2.0, stop=1.5, max_loss=600, ttl=600
    )
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    return r.trade(doc)


def _tell(r: Rig, ref: str) -> None:
    x = r.b.rec(ref)
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(x), x.avg, 1, 1, "x", ""))


def _filled(r: Rig, ref: str, price: str = "2.00", qty: int | None = None) -> None:
    """Filled, and told by every way there is without the price."""
    r.b.fill(ref, price, qty)
    r.b.rec(ref).avg = None
    _tell(r, ref)


def _rows(r: Rig, change: Rows) -> None:
    real = r.b.positions
    r.b.positions = lambda *a, **kw: change(real(*a, **kw))  # type: ignore[method-assign]


def _price_reads(r: Rig, net: RealReads) -> list[str]:
    """The reads `price_fills` makes, by kind."""
    real, seen = r.oms.price_fills, list[str]()

    def price_fills(today: str) -> None:
        before = len(net.calls)
        real(today)
        seen.extend(c[1] for c in net.calls[before:])

    r.oms.price_fills = price_fills  # type: ignore[method-assign]
    return seen


def _notes(t: Trade, code: str) -> list[str]:
    return [n[2] for n in t.notes if n[1] == code]


def _status(r: Rig, t: Trade) -> Any:
    st = r.gw.intent_view(t.trade_id, t.engine)
    assert st is not None
    return st["avg_entry"]


# ---- no read while a lot is held ------------------------------------------------------------------------------------
@pytest.mark.parametrize("after_s", [4.0, 12.0, 20.0])
def test_fp2_a_price_nobody_tells_never_keeps_the_lost_database_from_its_close(tmp_path: Path, after_s: float) -> None:
    """The stop rests and the store is well when the price is missed; the store is lost a few seconds later."""
    r, net = _rig(tmp_path, slow=13.0)
    t = _buy(r)
    entry = r.b.rec(t.entry_cid).id
    net.dead = lambda kind, key: kind == "id" and key == entry
    r.fill_sells_when_sleeping(OCC)
    _filled(r, t.entry_cid)
    lost = r.clock() + dt.timedelta(seconds=after_s)
    polls(r, 60, every=2.0, until=lambda: r.clock() >= lost)
    r.lease_store.down = True
    polls(r, 100, every=2.0, until=lambda: not t.active)
    assert t.state == "closed" and t.exit_reason == "DATABASE_LOST" and r.b.held_qty(OCC) == 0


@pytest.mark.parametrize("when", ["the stop rests", "the stop is refused", "the store is lost", "a close is due"])
def test_fp2_no_price_is_read_while_a_lot_is_held(tmp_path: Path, when: str) -> None:
    r, net = _rig(tmp_path)
    t = _buy(r)

    def refuse(req: OrderRequest) -> None:
        if req.side == "sell":
            raise BrokerRejected(422, "refused")

    if when == "the stop is refused":
        r.b.on_place.append(refuse)
    elif when == "the store is lost":
        r.lease_store.down = True
    elif when == "a close is due":
        close = r.clock() + r.gw.lim.flat_before_close
        r.gw._close_at = lambda: close  # type: ignore[method-assign]
    seen = _price_reads(r, net)
    _filled(r, t.entry_cid)
    polls(r, 10, every=2.0)
    assert t.held == 1 and seen == []


def test_fp2_the_price_of_an_earlier_sale_waits_until_nothing_is_held_and_is_then_booked(tmp_path: Path) -> None:
    r, net = _rig(tmp_path)
    first, second = _buy(r), _buy(r, occ=OTHER, symbol="DEF")
    r.b.fill(first.entry_cid, "2.00")
    r.b.fill(second.entry_cid, "2.00")
    polls(r, 6, every=2.0)
    stop = first.stop_broker_id
    _filled(r, stop, "1.45")
    r.b.rec(stop).avg = Decimal("1.45")  # known to whoever asks
    seen = _price_reads(r, net)
    polls(r, 90, every=2.0)
    assert first.state == "closed" and first.result_unknown and seen == []
    assert len([p for p in r.pages if p.startswith("FILL_PRICE_MISSING_T")]) == 1  # the minute runs all the same
    r.b.fill(second.stop_broker_id, "1.45")
    _tell(r, second.stop_broker_id)
    polls(r, 6, every=2.0)
    assert second.state == "closed" and seen == ["id"] and first.realised() == Decimal("-55")


@pytest.mark.parametrize("told", [False, True], ids=["read when nothing is held", "told by the stream"])
def test_fp2_the_price_of_the_stop_the_broker_made_waits_like_the_others(tmp_path: Path, told: bool) -> None:
    r, net = _rig(tmp_path)
    r.quotes.set("GHI", "19.99", "20.01")
    doc = r.intent(symbol="GHI", qty=10)
    assert r.submit(doc).status == "accepted"
    shares, option = r.trade(doc), _buy(r)
    r.b.fill(shares.entry_cid, "20.00")
    r.b.fill(option.entry_cid, "2.00")
    polls(r, 6, every=2.0)
    own = shares.stop_broker_id
    r.b.fill(own, "18.90")
    r.b.rec(own).avg = None
    polls(r, 4, every=2.0)
    assert shares.state == "closed" and shares.unpriced == {own: 10}
    seen, r.b.rec(own).avg = _price_reads(r, net), Decimal("18.90")
    if told:
        _tell(r, own)
    polls(r, 40, every=2.0)
    assert seen == [] and shares.result_unknown == (not told)
    r.b.fill(option.stop_broker_id, "1.45")
    polls(r, 6, every=2.0)
    assert shares.realised() == Decimal("-11") and not shares.result_unknown


def test_fp2_a_lot_told_and_not_booked_yet_is_held_too(tmp_path: Path) -> None:
    """Nothing is booked while there is no view to act on, and the price of an earlier sale is still asked for."""
    r, net = _rig(tmp_path)
    first = _buy(r)
    r.b.fill(first.entry_cid, "2.00")
    second = _buy(r, occ=OTHER, symbol="DEF")
    polls(r, 4, every=2.0)
    _filled(r, first.stop_broker_id, "1.45")
    r.gw.poll()
    assert first.state == "closed" and first.result_unknown

    def dead() -> Any:
        raise TransportError("timeout")

    r.b.account = dead  # type: ignore[method-assign]
    r.gw._may_close = lambda: False  # type: ignore[method-assign]
    seen = _price_reads(r, net)
    _filled(r, second.entry_cid)
    polls(r, 40, every=2.0)
    assert second.held == 0 and r.b.held_qty(OTHER) == 1 and seen == []


def test_fp2_an_entry_settled_as_never_arrived_and_then_told_as_filled_is_held_too(tmp_path: Path) -> None:
    """No lookup finds it for three minutes, and then the stream tells its fill while there is no view to book it by."""
    r, net = _rig(tmp_path)
    first = _buy(r)
    r.b.fill(first.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    r.b.fail_next_place = "lost_response"

    def hidden(kind: str, _key: str, body: Any) -> Any:
        return [x for x in body if x["symbol"] != OTHER] if isinstance(body, list) else None if kind == "cid" else body

    net.change = hidden
    r.quotes.set(OTHER, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, symbol="DEF", option=True, occ=OTHER, qty=1, limit=2.0, stop=1.5, max_loss=600)
    r.submit(doc)
    second = r.trade(doc)
    polls(r, 240, every=2.0, until=lambda: second.state == "absent")
    assert second.state == "absent" and second.held == 0
    _filled(r, first.stop_broker_id, "1.45")
    r.gw.poll()
    assert first.state == "closed" and first.result_unknown

    def dead() -> Any:
        raise TransportError("timeout")

    r.b.account = dead  # type: ignore[method-assign]
    r.gw._may_close = lambda: False  # type: ignore[method-assign]
    _filled(r, second.entry_cid)
    seen = _price_reads(r, net)
    polls(r, 40, every=2.0)
    assert second.state == "absent" and second.held == 0 and r.b.held_qty(OTHER) == 1 and seen == []


@pytest.mark.parametrize("ends", ["its time", "refused", "canceled", "never arrived", "filled"])
def test_fp2_no_price_is_read_while_an_entry_can_fill_and_it_is_once_the_entry_has_ended(
    tmp_path: Path, ends: str
) -> None:
    """A read without an answer takes 13 s, and an entry that fills meanwhile has no stop until the poll after it."""
    r, net = _rig(tmp_path)
    first = _buy(r)
    _filled(r, first.entry_cid)
    polls(r, 4, every=2.0)
    assert _status(r, first) == 2.0 and first.held == 1  # the row gave it, its order still has not told it
    r.b.fill(first.stop_broker_id, "1.45")
    _tell(r, first.stop_broker_id)
    seen = _price_reads(r, net)
    polls(r, 70, every=2.0)
    assert first.state == "closed" and seen
    r.quotes.set(OTHER, "1.98", "2.00")

    def refuse(req: OrderRequest) -> None:
        if ends == "refused" and req.side == "buy":
            raise BrokerRejected(403, "insufficient buying power")

    r.b.on_place.append(refuse)
    r.b.fail_next_place = "never_arrived" if ends == "never arrived" else None
    doc = r.intent(
        engine=ENGINE, symbol="DEF", option=True, occ=OTHER, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=90
    )
    res = r.submit(doc)
    assert ends in ("refused", "never arrived") or res.status == "accepted", res.codes
    second = r.trade(doc)
    if second.state == "entering":
        seen.clear()
        polls(r, 40, every=2.0)
        assert seen == []
    if ends == "canceled":
        r.b.rec(second.entry_cid).status = "canceled"
    elif ends == "filled":
        r.b.fill(second.entry_cid, "2.00")
        polls(r, 2, every=2.0)
        assert second.held == 1 and len(r.b.resting_stops(OTHER)) == 1 and seen == []
        r.b.fill(second.stop_broker_id, "1.45")
    r.b.rec(first.entry_cid).avg = Decimal("2.00")
    seen.clear()
    polls(r, 180, every=2.0)  # refused or never arrived: known after three minutes
    assert not second.held and seen and r.oms.s.ob.legs[first.entry_cid].avg_price == Decimal("2.00")


def test_fp2_a_price_the_stream_tells_while_a_lot_is_held_is_booked(tmp_path: Path) -> None:
    r, net = _rig(tmp_path)
    first, second = _buy(r), _buy(r, occ=OTHER, symbol="DEF")
    r.b.fill(first.entry_cid, "2.00")
    r.b.fill(second.entry_cid, "2.00")
    polls(r, 6, every=2.0)
    stop = first.stop_broker_id
    _filled(r, stop, "1.45")
    polls(r, 6, every=2.0)
    seen = _price_reads(r, net)
    r.b.rec(stop).avg = Decimal("1.45")
    _tell(r, stop)
    polls(r, 4, every=2.0)
    assert second.held == 1 and first.realised() == Decimal("-55") and not first.result_unknown and seen == []


# ---- the engine's price, from the poll's own positions ----------------------------------------------------------------
@pytest.mark.parametrize("told", ["one poll late", "never"])
def test_fp2_the_engine_has_its_entry_price_at_the_poll_that_books_the_fill(tmp_path: Path, told: str) -> None:
    r, net = _rig(tmp_path)
    t = _buy(r)
    seen = _price_reads(r, net)
    _filled(r, t.entry_cid)
    r.gw.poll()
    assert resting(r) == [1] and t.avg_entry == Decimal("2.00") and _status(r, t) == 2.0
    if told != "never":
        r.b.rec(t.entry_cid).avg = Decimal("2.00")
        _tell(r, t.entry_cid)
    polls(r, 90, every=2.0)
    assert _status(r, t) == 2.0 and _notes(t, SHOWN) == ["2.00"] and seen == []
    assert not [p for p in r.pages if "PRICE" in p]


def _zero(rows: list[Position]) -> list[Position]:
    return [replace(p, avg_entry_price=Decimal(0)) for p in rows]


def _one_more(rows: list[Position]) -> list[Position]:
    return [replace(p, qty=p.qty + 1, broker_qty=None) for p in rows]


def _a_fraction_more(rows: list[Position]) -> list[Position]:
    return [replace(p, broker_qty=Decimal(p.qty) + Decimal("0.5")) for p in rows]


def _none(rows: list[Position]) -> list[Position]:
    return []


@pytest.mark.parametrize("change", [_zero, _one_more, _a_fraction_more, _none])
def test_fp2_a_row_that_is_not_exactly_this_trades_gives_no_price(tmp_path: Path, change: Rows) -> None:
    r, _ = _rig(tmp_path)
    t = _buy(r)
    _filled(r, t.entry_cid)
    _rows(r, change)
    polls(r, 10, every=2.0)
    assert t.held == 1 and t.avg_entry is None and _status(r, t) is None


@pytest.mark.parametrize("ended", ["closed today", "of yesterday, closed today", "still open"])
def test_fp2_a_row_an_earlier_trade_of_the_day_may_have_left_gives_no_price(tmp_path: Path, ended: str) -> None:
    """The positions can show the earlier trade's lot a while longer, with its price."""
    r, _ = _rig(tmp_path)
    first = _buy(r)
    r.b.fill(first.entry_cid, "1.90")
    polls(r, 4, every=2.0)
    r.b.fill(first.stop_broker_id, "1.45")
    polls(r, 4, every=2.0)
    assert first.state == "closed"
    second = _buy(r)
    if ended == "of yesterday, closed today":
        first.date = (r.clock() - dt.timedelta(days=1)).date().isoformat()
    _filled(r, second.entry_cid)
    if ended == "still open":  # for days, and not worked on today
        _rows(r, _zero)
        r.gw.poll()
        first.state, first.date, first.notes = "exiting", "2026-01-02", [["2026-01-02T15:00:00+00:00", "X"]]
        row = Position(OCC, 1, 1, Decimal("1.90"), second.asset_class)
        r.oms.entry_prices_shown({OCC: row}, r.gw.ny_date().isoformat())
    else:
        _rows(r, lambda rows: [replace(p, avg_entry_price=Decimal("1.90")) for p in rows])
        r.gw.poll()
    assert second.held == 1 and second.avg_entry is None


def test_fp2_a_trade_of_an_earlier_day_on_the_symbol_takes_no_price_away(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    first = _buy(r)
    r.b.fill(first.entry_cid, "1.90")
    polls(r, 4, every=2.0)
    r.b.fill(first.stop_broker_id, "1.45")
    polls(r, 4, every=2.0)
    first.date, first.notes = "2026-01-02", [["2026-01-02T15:00:00+00:00", "CLOSED"]]
    second = _buy(r)
    _filled(r, second.entry_cid)
    r.gw.poll()
    assert second.avg_entry == Decimal("2.00")


@pytest.mark.parametrize("missing", ["account", "positions"])
def test_fp2_an_old_or_incomplete_view_gives_no_price(tmp_path: Path, missing: str) -> None:
    """The protective work goes on with the last view; a price is taken from this poll's own only."""
    r, _ = _rig(tmp_path)
    t = _buy(r)
    r.gw.poll()
    _filled(r, t.entry_cid)
    held = {p.symbol: p for p in r.b.positions()}
    real = getattr(r.b, missing)

    def dead(*a: Any, **kw: Any) -> Any:
        raise TransportError("timeout")

    setattr(r.b, missing, dead)
    r.gw.positions = held  # the last view, not this poll's
    r.gw.poll()
    assert t.held == 1 and t.avg_entry is None
    setattr(r.b, missing, real)
    r.gw.poll()
    assert t.avg_entry == Decimal("2.00")


@pytest.mark.parametrize("priced", [False, True], ids=["without its price", "with it"])
def test_fp2_a_lot_already_sold_leaves_the_row_out(tmp_path: Path, priced: bool) -> None:
    """Of two lots one is sold: the row fits what is held, but the books have begun."""
    r, _ = _rig(tmp_path)
    t = _buy(r, qty=2)
    _rows(r, lambda rows: rows if t.held == 1 else _zero(rows))
    _filled(r, t.entry_cid)
    polls(r, 4, every=2.0)
    if priced:
        r.b.fill(t.stop_broker_id, "1.45", 1)
    else:
        _filled(r, t.stop_broker_id, "1.45", 1)
    polls(r, 6, every=2.0)
    assert t.held == 1 and bool(t.sells) == priced and t.avg_entry is None


# ---- the order's own price ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
@pytest.mark.parametrize("by", ["stream", "read when flat"])
def test_fp2_the_orders_own_price_takes_the_place_of_the_row(tmp_path: Path, by: str, restart: bool) -> None:
    r, _ = _rig(tmp_path)
    t = _buy(r)
    _filled(r, t.entry_cid, "1.99")
    _rows(r, lambda rows: [replace(p, avg_entry_price=Decimal("2.01")) for p in rows])
    polls(r, 4, every=2.0)
    assert t.avg_entry == Decimal("2.01")
    if restart:
        r.restart()
        r.gw.on_stream_state(True)
        t = r.oms.trades[t.trade_id]
        assert t.avg_entry == Decimal("2.01")
    r.b.rec(t.entry_cid).avg = Decimal("1.99")
    if by == "stream":
        _tell(r, t.entry_cid)
        polls(r, 4, every=2.0)
        assert t.held == 1 and t.avg_entry == Decimal("1.99")
    r.b.fill(t.stop_broker_id, "1.45")
    polls(r, 8, every=2.0)
    assert t.state == "closed" and t.avg_entry == Decimal("1.99") and t.realised() == Decimal("-54")
    assert _notes(t, SHOWN) == ["2.01"] and _notes(t, "ENTRY_PRICE_LATE") == ["1.99"]


def test_fp2_a_restart_before_the_first_poll_takes_the_row_too(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    t = _buy(r)
    _filled(r, t.entry_cid)
    r.restart()
    polls(r, 6, every=2.0)
    t = r.oms.trades[t.trade_id]
    assert t.held == 1 and t.avg_entry == Decimal("2.00")


def test_fp2_an_entry_that_goes_on_filling_has_the_average_of_all_its_lots(tmp_path: Path) -> None:
    r, _ = _rig(tmp_path)
    t = _buy(r, qty=2)
    r.b.cancel = lambda *a, **kw: None  # type: ignore[method-assign]  # the entry's cancel takes its time to land
    _filled(r, t.entry_cid, "2.00", 1)
    r.gw.poll()
    assert t.filled_qty == 1 and t.avg_entry == Decimal("2.00")
    _filled(r, t.entry_cid, "1.90", 1)
    r.gw.poll()
    assert t.filled_qty == 2 and t.avg_entry == Decimal("1.95") and _status(r, t) == 1.95


def test_fp2_shares_under_the_stop_of_their_own_entry(tmp_path: Path) -> None:
    r, net = _rig(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(qty=10)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    seen = _price_reads(r, net)
    r.b.fill(t.entry_cid, "20.00")
    r.b.rec(t.entry_cid).avg = None  # the polls show the fill, and the stop with it
    r.gw.poll()
    assert t.held == 10 and t.avg_entry == Decimal("20.00") and seen == []
    r.b.fill(t.stop_broker_id, "18.90")
    r.b.rec(t.entry_cid).avg = Decimal("20.00")
    polls(r, 6, every=2.0)
    assert t.state == "closed" and t.realised() == Decimal("-11")


# ---- this service's own closes need no entry price ------------------------------------------------------------------
def _no_field(rows: list[Position]) -> list[Position]:
    """The rows as the adapter reads them when the broker leaves the price out."""
    return [
        parse_position(
            {
                "symbol": p.symbol,
                "qty": str(p.qty),
                "qty_available": str(p.qty_available),
                "asset_class": p.asset_class.value,
            }
        )
        for p in rows
    ]


NO_PRICE = pytest.mark.parametrize("row", [_zero, _no_field], ids=["price 0", "price left out"])


def _closes_without_a_price(tmp: Path, row: Rows, reason: str, due: Callable[[Rig], None]) -> str:
    """One option lot under its stop, and nobody ever tells what it was bought for: sold once, for `reason`. Returns when
    the sell went out, in New York."""
    r, _ = _rig(tmp)
    t = _buy(r)
    _filled(r, t.entry_cid)
    _rows(r, row)
    polls(r, 70, every=2.0)  # longer than the minute after which the missing price is paged
    assert t.state == "open" and t.held == 1 and t.avg_entry is None and resting(r) == [1]
    known: list[tuple[str, Decimal | None, Decimal | None]] = []
    at: list[str] = []

    def at_the_send(req: OrderRequest) -> None:
        known.append((f"{req.side} {req.type} {req.qty}", t.avg_entry, r.oms.s.ob.legs[t.entry_cid].avg_price))
        at.append(r.gw.ny_now().strftime("%H:%M"))

    r.b.on_place.append(at_the_send)
    r.fill_sells_when_sleeping(OCC)
    due(r)
    polls(r, 30, every=2.0, until=lambda: not t.active)
    polls(r, 60, every=2.0)
    assert known == [("sell limit 1", None, None)]  # one sell, and no price was known when it went out
    assert t.state == "closed" and t.exit_reason == reason and t.held == r.b.held_qty(OCC) == 0
    assert r.b.working(OCC) == [] and t.avg_entry is None
    assert not [p for p in r.pages if p.startswith(("CANNOT_CLOSE", "NO_STOP", "EXIT_", "FLATTEN_NOT"))]
    return at[0]


def _to_before_close(r: Rig, before: dt.timedelta) -> None:
    """The clock goes to 10 s before the time that is `before` ahead of the calendar's own close."""
    close = r.gw._close_at()
    assert close is not None
    r.clock.t = close - before - dt.timedelta(seconds=10)


@NO_PRICE
def test_fp2_the_sessions_end_closes_a_trade_whose_entry_price_nobody_tells(tmp_path: Path, row: Rows) -> None:
    def due(r: Rig) -> None:
        r.gw._is_expiry = lambda contract: False  # type: ignore[method-assign]
        _to_before_close(r, r.gw.lim.flat_before_close)
        polls(r, 6, every=2.0)
        assert r.oms.active()  # not before its time

    assert _closes_without_a_price(tmp_path, row, "SESSION_END", due) == "15:50"


@NO_PRICE
def test_fp2_the_expiry_closes_a_trade_whose_entry_price_nobody_tells(tmp_path: Path, row: Rows) -> None:
    def due(r: Rig) -> None:
        r.gw._is_expiry = lambda contract: True  # type: ignore[method-assign]
        _to_before_close(r, r.gw.lim.option_flat_before_close)
        polls(r, 6, every=2.0)
        assert r.oms.active()  # not before its time

    assert _closes_without_a_price(tmp_path, row, "EXPIRY_FLAT", due) == "14:45"


@NO_PRICE
def test_fp2_kill_3_closes_a_trade_whose_entry_price_nobody_tells(tmp_path: Path, row: Rows) -> None:
    _closes_without_a_price(tmp_path, row, "KILL_3", lambda r: r.kill(3))
