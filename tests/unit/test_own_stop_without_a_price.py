"""FX-11: a restart after the stop the broker made with a stock's entry has sold lots, told without their price. The trade is
held until it is known how many that stop sold (FX-1), never until it is known for how much: that may never be told, and the
rest would then have neither a stop nor a sell."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.night import PatientRig, run
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_told_lots import EARLY


class Shares:
    """Ten shares under their entry's own stop, which sells `n` of them, told without a price for `price_s`
    seconds (0: told with it, None: for ever), and has then ended (`ended`) or goes on working. The process starts again without having seen
    any of it. The market takes every sell that is no stop. `most`: by how much what was asked to be sold, the stop's own
    rest included, ever went over what was held."""

    def __init__(
        self, tmp: Path, *, n: int, price_s: float | None, lax: bool, ended: bool = True, price: str = "18.90"
    ) -> None:
        self.r = r = PatientRig(tmp, now=EARLY)
        r.arm()
        r.b.holds_lots_back = not lax
        _, t = r.entered(qty=10)
        self.id, self.most, self.lowest = t.trade_id, 0, 10
        self.stop: Rec = r.b.orders[t.stop_broker_id]
        self.price, self.priced = price, price_s != 0
        self.sells(n)
        if ended and n < 10:
            r.b._cancel_now(self.stop)
        self.known = None if price_s is None else r.clock() + dt.timedelta(seconds=price_s)
        r.clock.on_sleep.append(self._market)
        r.b.on_place.append(self._asked)
        r.restart()

    @property
    def t(self) -> Trade:
        return self.r.oms.trades[self.id]

    def sells(self, n: int) -> None:
        self.r.b.fill(self.stop.id, self.price, n)
        if self.priced:
            self.stop.avg = None

    def _asked(self, req: OrderRequest) -> None:
        if req.side == "sell":
            out = sum(x.qty - x.filled for x in self.r.b.working("ABC"))
            self.most = max(self.most, out + req.qty - self.r.b.held_qty("ABC"))

    def _market(self) -> None:
        b = self.r.b
        if self.known is not None and self.r.clock() >= self.known and self.stop.avg is None:
            self.stop.avg = Decimal(self.price)
        for x in b.working("ABC"):
            if x.type in ("limit", "market"):
                b.fill(x.id, "18.80")
        self.lowest = min(self.lowest, b.held_qty("ABC"))


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
@pytest.mark.parametrize("price_s", [0.0, 30.0, None], ids=["price told", "price late", "price never"])
@pytest.mark.parametrize("closer", ["kill 3", "nobody"])
@pytest.mark.parametrize("n", [4, 10])
def test_fx11_after_a_restart_the_rest_is_closed_or_stopped_without_the_price(
    tmp_path: Path, n: int, closer: str, price_s: float | None, lax: bool
) -> None:
    s = Shares(tmp_path, n=n, price_s=price_s, lax=lax)
    if closer == "kill 3":
        s.r.kill(3)
    run(s.r, 20, every=2)
    if n == 10 or closer == "kill 3":
        assert s.t.state == "closed" and s.r.b.held_qty("ABC") == 0
    else:
        assert s.t.held == 6 and [x.qty - x.filled for x in s.r.b.resting_stops("ABC")] == [6]
    run(s.r, 60, every=2)
    assert s.most <= 0 and s.lowest == (6 if n == 4 and closer == "nobody" else 0)
    assert s.t.sold_qty + sum(s.t.unpriced.values()) == 10 - s.r.b.held_qty("ABC")
    if price_s is not None and s.t.state == "closed":
        assert s.t.sells[s.stop.id] == [str(n), "18.90"] and not s.t.result_unknown


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
def test_fx11_the_price_that_comes_later_is_booked_once_and_its_slip_is_judged(tmp_path: Path, lax: bool) -> None:
    """The stop stood at 19.00 and sold at 17.00."""
    s = Shares(tmp_path, n=10, price_s=30.0, lax=lax, price="17.00")
    run(s.r, 10, every=2)
    assert s.t.state == "closed" and s.t.result_unknown and not s.t.slip_checked
    run(s.r, 80, every=2)
    assert s.t.sells == {s.stop.id: ["10", "17.00"]} and s.t.realised() == Decimal(-30)
    assert s.t.slip_checked and s.r.gw.latches.stop_slips() == [s.id]
    s.r.restart()
    run(s.r, 10, every=2)
    assert s.t.sold_qty == 10 and s.r.gw.latches.stop_slips() == [s.id]


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
def test_fx11_a_count_that_grows_without_a_price_is_never_sold_twice(tmp_path: Path, lax: bool) -> None:
    """4 sold and told, the stop goes on; its cancel for kill 3 takes a while, and 3 more go meanwhile."""
    s = Shares(tmp_path, n=4, price_s=None, lax=lax, ended=False)
    r, asked = s.r, list[dt.datetime]()

    def cancel(order: str, *a: Any, **kw: Any) -> None:
        if order == s.stop.id and not asked:
            asked.append(r.clock())

    def lands() -> None:
        if asked and s.stop.filled == 4 and (r.clock() - asked[0]).total_seconds() >= 3:
            s.sells(3)
        if asked and s.stop.status != "canceled" and (r.clock() - asked[0]).total_seconds() >= 6:
            r.b._cancel_now(s.stop)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    r.clock.on_sleep.append(lands)
    run(r, 4, every=2)
    assert s.t.held == 6 and s.t.unpriced == {s.stop.id: 4}
    r.kill(3)
    run(r, 60, every=2)
    assert s.t.state == "closed" and s.t.unpriced == {s.stop.id: 7} and s.t.sold_qty == 3
    assert s.lowest == 0 and s.most <= 0


@pytest.mark.parametrize("lax", [True, False], ids=["lax", "strict"])
def test_fx11_while_the_count_itself_is_not_known_the_trade_is_held(tmp_path: Path, lax: bool) -> None:
    s = Shares(tmp_path, n=4, price_s=None, lax=lax)
    r, real, before = s.r, s.r.b.get, len(s.r.b.placed)

    def get(order: str, *a: Any, **kw: Any) -> Any:
        raise TransportError("timeout")

    r.b.get = get  # type: ignore[method-assign,assignment]
    r.kill(3)
    run(r, 40, every=2)
    assert s.t.trade_id in r.oms.unread and len(r.b.placed) == before and r.b.held_qty("ABC") == 6
    r.b.get = real  # type: ignore[method-assign]
    run(r, 40, every=2)
    assert s.t.state == "closed" and s.lowest == 0 and s.most <= 0
