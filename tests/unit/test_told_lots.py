"""FP-1: the broker says an order is filled and gives no price for a while.

A filled quantity is a fact about lots, the price is only for the books. The lots are sold from that moment: no second sell
and no new stop for them, whatever the positions still show. Those are late, and no proof that the lots are held."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.fake_broker import Rec
from doubles.night import PatientRig, option_trade, run, slow_broker
from doubles.rig import OCC, Rig
from quantdesk_execution import jobs
from quantdesk_execution.auto_arm import clean, first_night, marker
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.protect.orders import stop_request
from quantdesk_execution.reconcile import deliveries
from quantdesk_execution.reconcile.eod import journal_fills
from quantdesk_execution.types import Fill
from unit.test_auto_arm_eod import automatic_night, journal_a_trade
from unit.test_auto_arm_eod import rig as eod_rig
from unit.test_mutants_pure import trade as closed_trade
from unit.test_review_fixes import _delivered, _goes_on, _lags

EARLY = dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET)
ENGINE = "options_clone"
OTHER = "DEF261222C00021000"


class Scene:
    """One option trade of `qty` lots whose stop rests. `unpriced` fills an order as the market does, and the broker
    tells it without its price for `price_s` seconds (None: for ever), by every way there is. For `pos_s` seconds its
    positions still show the lots of before, all of them as free."""

    def __init__(self, tmp: Path, *, qty: int = 1, lax: bool = True, at: dt.datetime = EARLY) -> None:
        self.r = r = PatientRig(tmp, now=at)
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
        r.b.holds_lots_back = not lax
        r.clock.sleep(1)
        r.quotes.set(OCC, "1.95", "2.05")
        doc = r.intent(engine=ENGINE, option=True, occ=OCC, qty=qty, limit=2.0, stop=1.5, max_loss=1000)
        assert r.submit(doc).status == "accepted"
        self.id = doc["intent_id"]
        r.b.fill(self.t.entry_cid, "2.00")
        r.gw.poll()
        assert self.t.state == "open" and self.t.held == qty and len(r.b.resting_stops(OCC)) == 1
        self.late: dt.datetime | None = None
        self.shown: list[Any] = []
        self.before: set[str] = set()
        self.lowest = qty
        one = r.b.position
        self._every = every = r.b.positions

        def stale() -> bool:
            return self.late is not None and r.clock() < self.late

        def position(symbol: str, *a: Any, **k: Any) -> Any:
            real = one(symbol, *a, **k)
            return self.shown[0] if stale() else real

        def positions(*a: Any, **k: Any) -> Any:
            real = every(*a, **k)
            return list(self.shown) if stale() else real

        r.b.position, r.b.positions = position, positions  # type: ignore[method-assign]
        r.clock.on_sleep.append(self._watch)

    @property
    def t(self) -> Trade:
        return self.r.oms.trades[self.id]

    def _watch(self) -> None:
        self.lowest = min(self.lowest, self.r.b.held_qty(OCC))

    def unpriced(
        self, x: Rec, price_s: float | None, pos_s: float, *, price: str = "1.45", qty: int | None = None
    ) -> None:
        r = self.r
        self.shown = [dataclasses.replace(p, qty_available=p.qty) for p in self._every()]
        r.b.fill(x.id, price, qty)
        self.before, now = set(r.b.orders), r.clock()
        self.late = now + dt.timedelta(seconds=pos_s)
        told = [x.avg]
        x.avg = None

        def comes() -> None:
            if told and price_s is not None and r.clock() >= now + dt.timedelta(seconds=price_s):
                x.avg = told.pop()

        r.clock.on_sleep.append(comes)

    def stop(self) -> Rec:
        return self.r.b.orders[self.t.stop_broker_id]

    def ask(self, how: str) -> None:
        """What closes the trade: kill 3, or the engine's own exit. `polls`: nothing does."""
        if how == "kill":
            self.r.kill(3, ENGINE)
        elif how == "exit":
            self.r.submit(
                self.r.intent(
                    "exit", engine=ENGINE, option=True, occ=OCC, qty=self.t.held, limit=1.0, stop=None, reason="TARGET"
                )
            )

    def sent(self) -> list[tuple[str, int]]:
        """What went out after the fill."""
        return [(x.type, x.qty) for i, x in self.r.b.orders.items() if i not in self.before]


CELLS = [(0.0, 10.0), (0.0, 30.0), (10.0, 0.0), (10.0, 10.0), (30.0, 0.0), (30.0, 30.0), (None, 0.0), (None, 30.0)]


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize(("price_s", "pos_s"), CELLS)
@pytest.mark.parametrize("how", ["polls", "exit", "kill"])
def test_fp1_a_lot_told_as_filled_without_its_price_is_sold_and_stopped_once(
    tmp_path: Path, how: str, price_s: float | None, pos_s: float, lax: bool
) -> None:
    s = Scene(tmp_path, lax=lax)
    s.r.fill_sells_when_sleeping(OCC)
    s.unpriced(s.stop(), price_s, pos_s)
    s.ask(how)
    run(s.r, 90, every=2)
    assert s.sent() == [] and s.lowest == 0
    assert s.t.state == "closed" and s.t.held == 0


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("price_s", [10.0, 30.0, None])
@pytest.mark.parametrize("how", ["exit", "kill"])
def test_fp1_a_stop_that_fills_while_its_cancel_is_out_is_not_sold_beside(
    tmp_path: Path, how: str, price_s: float | None, lax: bool
) -> None:
    s = Scene(tmp_path, lax=lax)
    slow_broker(s.r, read=0.2, cancel=60.0)
    stop = s.stop()
    s.ask(how)
    run(s.r, 4, every=2)
    s.r.fill_sells_when_sleeping(OCC)
    s.unpriced(stop, price_s, 30.0)
    run(s.r, 90, every=2)
    assert s.sent() == [] and s.lowest == 0 and s.t.state == "closed"


def _below_the_stop(s: Scene, *, after: float = 0.0, sell: bool = False, of: int = 1) -> None:
    """Kill 3 on a slow broker, the market below the stop price: a stop that comes to rest fills at once. The first fill
    is told without its price for 30 s, and for 20 s the positions still show its lot, as free: one lot of the old stop
    `after` seconds after its cancel was asked, or (`sell`) one of the gateway's own sell."""
    r, first = s.r, s.stop()
    asked = slow_broker(r, read=1.0, cancel=2.0 if sell else 20.0)

    def market() -> None:
        if not s.before:
            if sell:
                for x in r.b.working(OCC):
                    if x.type == "limit":
                        s.unpriced(x, 30.0, 20.0, price="1.90", qty=1)
            elif asked and (r.clock() - asked[0][0]).total_seconds() >= after:
                s.unpriced(first, 30.0, 20.0, qty=of)
        for x in r.b.working(OCC) if s.before else ():
            if x.id not in s.before:  # a stop by its trigger, a sell by its limit: both are under the market's way down
                r.b.fill(x.id, "1.40")
        s.lowest = min(s.lowest, r.b.held_qty(OCC) - sum(x.qty - x.filled for x in r.b.working(OCC)))

    r.clock.on_sleep.append(market)
    s.ask("kill")


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("after", [6.0, 8.3, 9.0, 10.0, 13.0, 15.0])
@pytest.mark.parametrize("qty", [1, 2])
def test_fp1_with_the_market_below_the_stop_no_second_stop_sells_the_lot_again(
    tmp_path: Path, qty: int, after: float, lax: bool
) -> None:
    """Of two lots the other one is sold as ever, once."""
    s = Scene(tmp_path, qty=qty, lax=lax)
    _below_the_stop(s, after=after)
    run(s.r, 90, every=2)
    assert s.before and s.r.b.held_qty(OCC) == 0 and s.lowest == 0 and s.t.state == "closed"
    assert sum(q for _, q in s.sent()) == qty - 1


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("restart", [20, 24, 28, 32, 40])
@pytest.mark.parametrize("qty", [1, 2])
def test_fp1_a_restart_meets_the_market_below_the_stop(tmp_path: Path, qty: int, restart: int, lax: bool) -> None:
    s = Scene(tmp_path, qty=qty, lax=lax)
    _below_the_stop(s, after=10.0)
    run(s.r, restart, every=2)
    s.r.restart()
    run(s.r, 120, every=2)
    assert s.before and s.r.b.held_qty(OCC) == 0 and s.lowest == 0 and s.t.state == "closed"


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("qty", [1, 2])
def test_fp1_the_gateways_own_sell_fills_with_the_market_below_the_stop(tmp_path: Path, qty: int, lax: bool) -> None:
    s = Scene(tmp_path, qty=qty, lax=lax)
    _below_the_stop(s, sell=True)
    run(s.r, 120, every=2)
    assert s.before and s.r.b.held_qty(OCC) == 0 and s.lowest == 0 and s.t.state == "closed"


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("price_s", [10.0, None])
@pytest.mark.parametrize("how", ["kill", "session_end", "expiry"])
def test_fp1_of_two_lots_only_the_one_still_held_is_sold(
    tmp_path: Path, how: str, price_s: float | None, lax: bool
) -> None:
    """The stop sold one of two. The gateway's own close sells the other, and that one alone."""
    late = how == "session_end"
    s = Scene(tmp_path, qty=2, lax=lax, at=dt.datetime(2026, 12, 22, 15, 40, tzinfo=ET) if late else EARLY)
    s.r.fill_sells_when_sleeping(OCC)
    s.unpriced(s.stop(), price_s, 30.0, qty=1)
    if how == "kill":
        s.ask("kill")
    elif how == "expiry":
        s.r.oms.flatten_isolated(s.t, "EXPIRY_FLAT", s.r.gw.positions, s.r.gw.open_orders)
    run(s.r, 1500 if late else 90, every=5 if late else 2)
    assert [q for kind, q in s.sent() if kind == "limit"] == [1]
    assert s.lowest == 0 and s.r.b.held_qty(OCC) == 0 and s.t.state == "closed"


@pytest.mark.parametrize("price_s", [20.0, None])
def test_fp1_a_restart_in_the_middle_sells_nothing(tmp_path: Path, price_s: float | None) -> None:
    s = Scene(tmp_path)
    s.r.fill_sells_when_sleeping(OCC)
    s.unpriced(s.stop(), price_s, 40.0)
    run(s.r, 6, every=2)
    s.r.restart()
    s.ask("kill")
    run(s.r, 90, every=2)
    assert s.sent() == [] and s.lowest == 0
    assert s.t.state == "closed" and s.t.held == 0


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("price_s", [10.0, None])
def test_fp1_a_sell_that_fills_without_its_price_is_followed_by_no_sell_and_no_stop(
    tmp_path: Path, price_s: float | None, lax: bool
) -> None:
    s = Scene(tmp_path, lax=lax)
    s.ask("exit")
    (sell,) = [x for x in s.r.b.working(OCC) if x.type == "limit"]
    s.unpriced(sell, price_s, 30.0, price="1.90")
    run(s.r, 90, every=2)
    assert s.sent() == [] and s.lowest == 0 and s.t.state == "closed"


@pytest.mark.parametrize("then", [0, 2])
def test_fp1_a_fill_the_broker_corrects_later(tmp_path: Path, then: int) -> None:
    """Told as one of two. Corrected to two: both are sold. Corrected to none: what was told stays told, as it does for
    a fill with its price, so the lot is not sold and the position of an unknown lot is found."""
    s = Scene(tmp_path, qty=2)
    stop = s.stop()
    s.unpriced(stop, None, 0.0, qty=1)
    run(s.r, 4, every=2)
    assert s.t.held == 1
    if then:
        s.r.b.fill(stop.id, "1.40")
    else:
        stop.filled, s.r.b.pos[OCC][0] = 0, 2
    s.r.fill_sells_when_sleeping(OCC)
    s.ask("kill")
    run(s.r, 90, every=2)
    left = s.r.b.held_qty(OCC)
    assert s.t.state == "closed" and s.lowest >= 0
    assert (left, "UNKNOWN_POSITION" in s.r.pages, "RECONCILE_MISMATCH" in s.r.gw.disarmed) == (
        (0, False, False) if then else (1, True, True)
    )


@pytest.mark.parametrize("which", ["stop", "sell"])
def test_fp1_a_fill_the_stream_told_before_a_crash_is_known_to_the_next_process(tmp_path: Path, which: str) -> None:
    """The process ends right after the stream told it: the journal has the fill, the trade's file does not. The next one
    knows it from its first look at the order list, before any trade is closed or gets a stop."""
    s = Scene(tmp_path)
    s.r.gw.on_stream_state(True)
    if which == "sell":
        s.ask("exit")
    (x,) = [x for x in s.r.b.working(OCC) if x.type == ("limit" if which == "sell" else "stop")]
    s.unpriced(x, 30.0, 20.0)
    s.r.gw.on_trade_update(TradeUpdate("fill", s.r.b.view(x), None, 1, 0, "x", ""))
    s.ask("kill")
    s.r.fill_sells_when_sleeping(OCC)
    s.r.restart()
    held, sync = [s.t.held], s.r.oms.sync

    def synced(t: Trade, *a: Any) -> None:
        held.append(t.held)
        sync(t, *a)

    s.r.oms.sync = synced  # type: ignore[method-assign,assignment]
    run(s.r, 60, every=2)
    assert held[0] == 1 and set(held[1:]) <= {0}
    assert s.sent() == [] and s.lowest == 0 and s.t.state == "closed"


def test_fp1_a_stop_shown_late_beside_one_that_filled_in_part_stays_for_its_own_lot(tmp_path: Path) -> None:
    """Three lots under two stops, of two and of one; the larger has sold one without a price. No lot is under two."""
    s = Scene(tmp_path, qty=3)
    r, t = s.r, s.t
    r.b._cancel_now(s.stop())
    legs = []
    for n in (2, 1):
        req = stop_request(r.oms._cid(t, "protect"), OCC, n, t.asset_class, t.stop_price, None)
        legs.append(r.sender.send("protect", t.trade_id, t.engine, req, entry=False, requested_by=None))
        t.protect_cids.append(legs[-1].cid)
    t.stop_cid, t.stop_broker_id = legs[0].cid, legs[0].broker_id or ""
    s.unpriced(s.stop(), None, 0.0, qty=1)
    r.sender.snapshot(r.b.open_orders())
    r.oms._book_known(t)
    r.oms._shown_late.add(legs[1].cid)
    r.oms._settle_shown(legs[1])
    assert t.held == 2 and sorted(x.qty - x.filled for x in r.b.resting_stops(OCC)) == [1, 1]


def test_fp1_no_entry_while_a_result_is_unknown_and_a_close_still_goes(tmp_path: Path) -> None:
    """The loss limits count what the trades realised: a fill without a price is in none of them. From the first poll
    that knows of it, also after a restart, and until the price is there or the day is over."""
    s = Scene(tmp_path)
    r = s.r
    other = option_trade(r, occ=OTHER)
    r.quotes.set("ABC", "19.99", "20.01")
    s.unpriced(s.stop(), None, 0.0)
    r.gw.poll()
    for _ in range(2):
        res = r.submit(r.intent(qty=10))
        assert res.status == "refused" and "RESULT_UNKNOWN" in res.codes
        r.restart()
        r.gw.poll()
        r.clock.sleep(1)
    assert not [x for x in r.b.orders.values() if x.symbol == "ABC"]
    r.fill_sells_when_sleeping(OTHER)
    r.kill(3, ENGINE)
    run(r, 30, every=2)
    assert r.oms.trades[other.trade_id].state == "closed" and r.b.held_qty(OTHER) == 0


class Stock:
    """Ten shares under the stop leg of their own entry: an order of ours that no leg of the outbox is. Kill 3 asks it
    away on a slow broker and it fills `after` seconds later, `n` of the ten. The market takes limit and market sells,
    and any stop that comes to rest."""

    def __init__(self, tmp: Path, *, after: float, shown_s: float, price_s: float | None, n: int, lax: bool) -> None:
        self.r = r = PatientRig(tmp, now=EARLY)
        r.arm()
        _, self.t = r.entered(qty=10)
        r.b.holds_lots_back = not lax
        self.stop = r.b.orders[self.t.stop_broker_id]
        self.lowest, self.before = 10, set[str]()
        asked, real = slow_broker(r, read=1.0, cancel=20.0), r.b.positions
        shown = [dataclasses.replace(p, qty_available=p.qty) for p in real()]
        at, price = list[dt.datetime](), list[Decimal]()

        def since() -> float:
            return (r.clock() - at[0]).total_seconds()

        def market() -> None:
            if not at and asked and (r.clock() - asked[0][0]).total_seconds() >= after:
                r.b.fill(self.stop.id, "18.90", n)
                at.append(r.clock())
                price.append(self.stop.avg or Decimal(0))
                self.stop.avg, self.before = None, set(r.b.orders)
            if price and price_s is not None and since() >= price_s:
                self.stop.avg = price.pop()
            for x in r.b.working("ABC") if at else ():
                if x.id not in self.before:
                    r.b.fill(x.id, "18.80")
            self.lowest = min(self.lowest, r.b.held_qty("ABC"))

        r.clock.on_sleep.append(market)
        r.b.positions = lambda: list(shown) if at and since() < shown_s else real()  # type: ignore[method-assign]
        r.kill(3)


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("after", [6.0, 8.3, 9.0])
@pytest.mark.parametrize("shown_s", [20.0, 45.0, 60.0])
@pytest.mark.parametrize("n", [10, 4])
def test_fp1_the_stop_the_broker_made_with_a_stocks_entry(
    tmp_path: Path, n: int, shown_s: float, after: float, lax: bool
) -> None:
    """Filled whole, or in part and then ended by its cancel: what it did not sell is sold once."""
    s = Stock(tmp_path, after=after, shown_s=shown_s, price_s=30.0, n=n, lax=lax)
    run(s.r, 150, every=2)
    assert s.stop.filled == n and s.r.b.held_qty("ABC") == 0 and s.lowest == 0 and s.t.state == "closed"
    assert sum(x.filled for i, x in s.r.b.orders.items() if i not in s.before) == 10 - n


@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
@pytest.mark.parametrize("price_s", [5.0, 10.0, 30.0])
def test_fp1_a_bad_fill_whose_price_comes_later_is_counted_once_as_a_slip(
    tmp_path: Path, price_s: float, restart: bool
) -> None:
    """The trade closes before its price is there: its stop is judged when it is, not passed over for good."""
    s = Scene(tmp_path)
    s.unpriced(s.stop(), price_s, 0.0, price="0.90")
    run(s.r, 4, every=2)
    assert s.r.oms.trades[s.id].state == "closed" and s.r.gw.latches.stop_slips() == []
    if restart:
        s.r.restart()
    run(s.r, 80, every=2)
    assert s.r.oms.trades[s.id].slip_checked and s.r.gw.latches.stop_slips() == [s.id]
    s.r.restart()
    run(s.r, 10, every=2)
    assert s.r.gw.latches.stop_slips() == [s.id]


@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
def test_fp1_a_bad_fill_of_a_stocks_own_stop_whose_price_comes_later_is_a_slip(tmp_path: Path, restart: bool) -> None:
    r = PatientRig(tmp_path, now=EARLY)
    r.arm()
    _, t = r.entered(qty=10)
    run(r, 4, every=2)
    assert t.stop_is_leg and t.stop_broker_id not in r.oms.s.ob.by_broker_id  # the broker made it: no order of ours
    stop = r.b.orders[t.stop_broker_id]
    r.b.fill(stop.id, "15.00")
    price, stop.avg = stop.avg, None
    run(r, 8, every=2)
    assert t.state == "closed" and t.result_unknown and r.gw.latches.stop_slips() == []
    if restart:
        r.restart()
    stop.avg = price
    run(r, 60, every=2)
    now = r.oms.trades[t.trade_id]
    assert now.sold_qty == 10 and Decimal(now.sells[stop.id][1]) == 15 and not now.result_unknown
    assert r.gw.latches.stop_slips() == [t.trade_id]


def test_fp1_a_stop_whose_price_never_comes_is_not_judged(tmp_path: Path) -> None:
    s = Scene(tmp_path)
    s.unpriced(s.stop(), None, 0.0, price="0.90")
    run(s.r, 90, every=2)
    assert s.t.state == "closed" and not s.t.slip_checked and s.r.gw.latches.stop_slips() == []


def test_fp1_the_lots_of_an_order_are_counted_once_priced_or_not(tmp_path: Path) -> None:
    t = Scene(tmp_path, qty=2).t
    assert t.book_sell("b", 1, None) == 0
    assert (t.held, t.told("b"), t.sells) == (1, 1, {})
    assert t.book_sell("b", 1, Decimal("1.45")) == 1
    assert (t.held, t.told("b"), t.unpriced) == (1, 1, {})
    assert t.book_sell("b", 2, None) == 0  # one more, again without a price: the first keeps its own
    assert (t.held, t.told("b"), t.sold_qty) == (0, 2, 1)
    assert t.book_sell("b", 2, Decimal("1.40")) == 1
    assert (t.held, t.sold_qty, t.unpriced) == (0, 2, {})


def test_fp1_lots_once_told_as_sold_stay_sold_whatever_is_told_later(tmp_path: Path) -> None:
    """A lower quantity may be a late answer, and lots that come back are sold twice. If the broker did take the fill back,
    its lots stay bare and are paged: the accepted gap."""
    t = Scene(tmp_path, qty=2).t
    t.book_sell("b", 2, None)
    t.book_sell("b", 1, None)
    assert (t.held, t.told("b"), t.unpriced) == (0, 2, {"b": 2})
    t.book_sell(
        "b", 1, Decimal("1.45")
    )  # the price of one of the two: the other is sold all the same, its price unknown
    assert (t.held, t.told("b"), t.sold_qty, t.result_unknown) == (0, 2, 1, True)
    t.book_sell("b", 2, Decimal("1.40"))
    assert (t.held, t.sold_qty, t.result_unknown) == (0, 2, False)


def test_fp1_a_sale_with_its_price_and_an_entry_without_is_a_result_unknown_too(tmp_path: Path) -> None:
    s = Scene(tmp_path)
    r, leg = s.r, s.r.oms.s.ob.legs[s.t.entry_cid]
    assert not s.t.result_unknown
    s.t.avg_entry = leg.avg_price = r.b.orders[leg.broker_id or ""].avg = None
    assert not s.t.result_unknown  # nothing is sold yet
    r.b.fill(s.stop().id, "1.45")
    run(r, 6, every=2)
    r.quotes.set("ABC", "19.99", "20.01")
    assert s.t.state == "closed" and s.t.unpriced == {} and s.t.result_unknown
    assert "RESULT_UNKNOWN" in r.submit(r.intent(qty=10)).codes


# ---- the price: asked for, booked once, and what an unknown result does --------------------------------------------
def _missing(r: Rig) -> list[str]:
    return [p for p in r.pages if p.startswith("FILL_PRICE_MISSING_T")]


@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
@pytest.mark.parametrize("price_s", [10.0, 50.0])
@pytest.mark.parametrize("which", ["stop", "sell"])
def test_fp1_a_price_that_comes_later_is_booked_once(tmp_path: Path, which: str, price_s: float, restart: bool) -> None:
    s = Scene(tmp_path)
    if which == "sell":
        s.ask("exit")
    (x,) = [x for x in s.r.b.working(OCC) if x.type == ("limit" if which == "sell" else "stop")]
    s.unpriced(x, price_s, 30.0)
    run(s.r, 6, every=2)
    assert s.t.state == "closed" and s.t.result_unknown and s.t.realised() == 0
    if restart:
        s.r.restart()
    run(s.r, 90, every=2)
    for _ in range(2):
        assert s.t.sells == {x.id: ["1", "1.45"]} and s.t.realised() == Decimal("-55") and not s.t.result_unknown
        s.r.restart()
        run(s.r, 40, every=2)
    leg = s.r.oms.s.ob.legs[s.r.oms.s.ob.by_broker_id[x.id]]
    assert leg.history.count("fill") == 1 and _missing(s.r) == [] and s.r.gw.latches.active(s.r.gw.ny_date()) == []


@pytest.mark.parametrize("restart", ["never", "before", "right after", "later"])
@pytest.mark.parametrize("which", ["stop", "sell"])
def test_fp1_a_price_the_stream_tells_after_the_trade_closed_is_booked(
    tmp_path: Path, which: str, restart: str
) -> None:
    """The outbox has the price then, and no lookup is left to ask for it: the trade gets it all the same."""
    s = Scene(tmp_path)
    r = s.r
    if which == "sell":
        s.ask("exit")
    (x,) = [x for x in r.b.working(OCC) if x.type == ("limit" if which == "sell" else "stop")]
    s.unpriced(x, None, 0.0, price="0.80")
    run(r, 4, every=2)
    assert s.t.state == "closed" and s.t.result_unknown
    if restart == "before":
        r.restart()
    x.avg = Decimal("0.80")
    r.gw.on_stream_state(True)
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(x), x.avg, 1, 0, "x", ""))
    if restart == "right after":
        r.restart()
    run(r, 20, every=2)
    if restart == "later":
        r.restart()
        run(r, 10, every=2)
    t = r.oms.trades[s.id]
    assert list(t.sells) == [x.id] and t.sold_qty == 1 and t.realised() == Decimal("-120") and not t.result_unknown
    assert r.gw.latches.stop_slips() == ([s.id] if which == "stop" else []) and _missing(r) == []


@pytest.mark.parametrize("by", ["poll", "stream"])
def test_fp1_a_part_told_with_its_price_and_the_rest_without(tmp_path: Path, by: str) -> None:
    """Both lots are sold at once. The rest is booked with the price known then, the first part's (a named limit)."""
    s = Scene(tmp_path, qty=2)
    r, x = s.r, s.stop()
    r.gw.on_stream_state(True)

    def told() -> None:
        if by == "stream":
            r.gw.on_trade_update(TradeUpdate("fill", r.b.view(x), x.avg, x.filled, 0, "x", ""))

    r.b.fill(x.id, "1.45", 1)
    told()
    run(r, 4, every=2)
    assert s.t.sells == {x.id: ["1", "1.45"]} and s.t.held == 1
    s.unpriced(x, 20.0, 0.0, price="1.35")
    told()
    run(r, 60, every=2)
    assert s.t.state == "closed" and s.t.sold_qty == 2 and not s.t.result_unknown
    assert s.t.sells == {x.id: ["2", "1.45"]} and x.avg == Decimal("1.40") and _missing(r) == []


@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
@pytest.mark.parametrize("n", [10, 4])
def test_fp1_the_price_of_the_stop_the_broker_made_is_asked_for_too(tmp_path: Path, n: int, restart: bool) -> None:
    """No leg of ours is that order."""
    s = Stock(tmp_path, after=6.0, shown_s=45.0, price_s=30.0, n=n, lax=True)
    run(s.r, 24, every=2)
    if restart:
        s.r.restart()
    run(s.r, 90, every=2)
    t = s.r.oms.trades[s.t.trade_id]
    assert t.state == "closed" and t.sells[s.stop.id] == [str(n), "18.90"] and not t.result_unknown
    assert t.sold_qty == 10 and s.r.b.held_qty("ABC") == 0 and _missing(s.r) == []


def test_fp1_the_late_price_of_the_stop_the_broker_made_has_its_row_in_the_journal(tmp_path: Path) -> None:
    s = Stock(tmp_path, after=6.0, shown_s=45.0, price_s=30.0, n=10, lax=True)
    run(s.r, 90, every=2)
    rows = [x for x in s.r.journal.records() if x.get("broker_order_id") == s.stop.id and x.get("event") == "fill"]
    assert len(rows) == 1 and rows[0]["qty_filled"] == 10 and rows[0]["avg_price"] == 18.9


def test_fp1_a_result_unknown_for_a_minute_is_paged_once_and_known_again_when_its_price_comes(tmp_path: Path) -> None:
    s = Scene(tmp_path)
    r = s.r
    stop = s.stop()
    s.unpriced(stop, 200.0, 0.0)
    run(r, 50, every=2)
    assert _missing(r) == [] and "RESULT_UNKNOWN" in r.gw.engine_state(ENGINE)["entries_off_codes"]
    run(r, 40, every=2)
    assert len(_missing(r)) == 1
    r.restart()
    run(r, 80, every=2)
    assert len(_missing(r)) == 1 and "RESULT_UNKNOWN" in r.gw.engine_state(ENGINE)["entries_off_codes"]
    run(r, 60, every=2)
    assert "RESULT_UNKNOWN" not in r.gw.engine_state(ENGINE)["entries_off_codes"] and r.gw.armed()
    assert r.oms.trades[s.id].sells == {stop.id: ["1", "1.45"]}


@pytest.mark.parametrize("known", [False, True], ids=["unknown", "known"])
def test_fp1_a_first_automatic_night_whose_result_is_unknown_is_held_and_no_fault(tmp_path: Path, known: bool) -> None:
    r = eod_rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r)
    t = closed_trade(filled_qty=1, avg_entry=Decimal(20), state="closed")
    t.book_sell("b-9", 1, Decimal(19) if known else None)
    r.oms.trades[t.trade_id] = t
    r.b.fill_log.append(Fill("b-9", "ABC", "sell", 1, Decimal(19), r.clock(), "x"))
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    got = next(f for e, f in r.logs if e == "auto_night")
    assert got["clean"] is True and got.get("held", []) == ([] if known else ["RESULT_UNKNOWN"])
    assert (first_night.state(r.data) == "passed") is known
    assert not marker.read(r.data).present and "AUTO_NIGHT_NOT_CLEAN" not in r.pages


def test_fp1_a_fault_outranks_a_result_that_is_unknown(tmp_path: Path) -> None:
    """Both in one first automatic night: no stop rested before the exit, and its price is not known. The night is not
    clean, so the marker is written and paged. A night that is only held writes nothing and pages nothing."""
    r = eod_rig(tmp_path)
    automatic_night(r)
    journal_a_trade(r, stop=False)
    t = closed_trade(filled_qty=1, avg_entry=Decimal(20), state="closed")
    t.book_sell("b-9", 1, None)
    r.oms.trades[t.trade_id] = t
    r.b.fill_log.append(Fill("b-9", "ABC", "sell", 1, Decimal(19), r.clock(), "x"))
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    got = next(f for e, f in r.logs if e == "auto_night")
    assert got["clean"] is False and got["reasons"] == ["STOP_NOT_BEFORE_EXIT"] and got["held"] == ["RESULT_UNKNOWN"]
    assert marker.read(r.data).code == clean.NOT_CLEAN and r.pages.count(clean.NOT_CLEAN) == 1
    assert first_night.pending(r.data)


def test_fp1_the_end_of_day_counts_a_sale_without_its_price(tmp_path: Path) -> None:
    s = Stock(tmp_path, after=6.0, shown_s=0.0, price_s=None, n=10, lax=True)
    run(s.r, 40, every=2)
    assert journal_fills(s.r.outbox, list(s.r.oms.trades.values()), s.r.gw.ny_date())[s.stop.id] == 10


def test_fp1_with_a_lot_left_both_pages_of_an_exit_stay_as_they_are(tmp_path: Path) -> None:
    s = Scene(tmp_path, qty=2)
    slow_broker(s.r, read=0.2, cancel=9999.0)
    s.unpriced(s.stop(), None, 0.0, qty=1)
    s.ask("kill")
    run(s.r, 400, every=4)
    said = [p for p in s.r.pages if p.startswith(("EXIT_STOP_UNCONFIRMED_T", "FLATTEN_NOT_FLAT_T"))]
    assert sorted(said) == ["EXIT_STOP_UNCONFIRMED_T1", "FLATTEN_NOT_FLAT_T1"] and s.t.held == 1 and s.sent() == []


@pytest.mark.parametrize("shown_s", [45.0, 60.0])
@pytest.mark.parametrize("sold_by", ["its_stop", "the_owner"])
def test_fp1_delivered_shares_are_sold_once(tmp_path: Path, sold_by: str, shown_s: float) -> None:
    r = _delivered(tmp_path, dt.datetime(2026, 12, 7, 10, 0, 50, tzinfo=ET), 100)
    (t,) = r.oms.trades.values()
    (x,) = r.b.resting_stops("ABC")
    if sold_by == "the_owner":
        (did,) = deliveries.load(r.data)
        r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": 100, "ts": "x"}]
    sent = list[int]()

    def sells() -> None:
        for o in r.b.working("ABC"):
            if not sent and (o.id == x.id if sold_by == "its_stop" else o.type == "limit"):
                _lags(r, int(shown_s / 2))
                r.b.fill(o.id, "17.99")
                r.b.orders[o.id].avg = None
                sent.append(len(r.b.placed))

    r.clock.on_sleep.append(sells)
    _goes_on(r, 60)
    assert r.b.held_qty("ABC") == 0 and sent == [len(r.b.placed)] and list(r.oms.trades) == [t.trade_id]
    assert t.state == "closed" and t.result_unknown and len(_missing(r)) == 1


def test_fp1_a_price_told_on_the_next_day_is_booked_too(tmp_path: Path) -> None:
    s = Scene(tmp_path)
    r, stop = s.r, s.stop()
    s.unpriced(stop, 23 * 3600.0, 0.0)
    run(r, 20, every=2)
    assert s.t.state == "closed" and s.t.sells == {}
    r.clock.sleep(24 * 3600)
    r.restart()
    run(r, 6, every=2)
    t = r.oms.trades[s.id]
    assert t.sells == {stop.id: ["1", "1.45"]} and t.realised() == Decimal("-55") and not t.result_unknown


def test_fp1_on_the_next_day_a_price_never_told_is_asked_for_twice_a_minute_and_by_no_protective_call(
    tmp_path: Path,
) -> None:
    r = PatientRig(tmp_path, now=EARLY)
    r.arm()
    _, t = r.entered(qty=10)
    run(r, 4, every=2)
    stop = r.b.orders[t.stop_broker_id]
    r.b.fill(stop.id, "18.90")
    stop.avg = None
    run(r, 90, every=2)
    r.clock.sleep(24 * 3600)
    r.restart()
    run(r, 10, every=2)
    asked, real = list[bool](), r.b.get

    def get(broker_order_id: str, **k: Any) -> Any:
        if broker_order_id == stop.id:
            asked.append(bool(k.get("priority")))
        return real(broker_order_id, **k)

    r.b.get = get  # type: ignore[method-assign]
    run(r, 300, every=2)
    assert 9 <= len(asked) <= 11 and not any(asked)


def test_fp1_a_result_that_never_comes_blocks_its_own_day_only_and_the_week_still_has_the_loss(tmp_path: Path) -> None:
    """Nobody has to clear it. The limits of the day and the week go by the account's own equity, which has the loss; the
    two limits of an engine go by its trades of the day and miss it, that day only."""
    s = Scene(tmp_path)
    r = s.r
    s.unpriced(s.stop(), None, 0.0)
    run(r, 90, every=2)
    r.b.equity = r.b.last_equity - 55
    run(r, 4, every=2)
    r.gw.latches.record_day(r.gw.ny_date(), r.b.equity - r.b.last_equity)  # as the end-of-day job does
    r.clock.sleep(24 * 3600 - 100)
    r.b.last_equity = r.b.equity
    r.restart()
    r.arm()
    run(r, 6, every=2)
    assert s.r.oms.trades[s.id].result_unknown and r.gw.latches.active(r.gw.ny_date()) == [] and r.gw.armed()
    assert r.gw.latches.week_pnl(r.gw.ny_date(), Decimal(0)) == -55
    r.quotes.set("ABC", "19.99", "20.01")
    assert r.submit(r.intent()).status == "accepted"
