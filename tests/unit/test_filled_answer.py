"""DB-7: the store is lost and the broker's answer to a sell already says how much of it filled. That answer was booked by
the next poll only, and the end of this one saw lots held under no order: a stop went out beside a sale that was over. On
a broker that takes any sell it rested with nothing held, and could have sold short."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.rig import OCC
from quantdesk_execution.types import BrokerOrder, OrderRequest
from unit.test_database_lost import Sim

LAX = pytest.mark.parametrize("lax", [False, True])


class Answers(Sim):
    """A sell fills as it arrives and the answer to its send says so: `lots` of it (all: None), without a price at first
    when `priced` is False. `over`: the most that was ever asked beyond what is held."""

    def __init__(self, tmp: Path, *, lax: bool, held: int = 1, lots: int | None = None, priced: bool = True) -> None:
        self.over = 0
        super().__init__(tmp, lots=held)
        b = self.r.b
        b.holds_lots_back = not lax
        real = b.place

        def place(req: OrderRequest) -> Any:
            out = real(req)
            if req.side != "sell" or req.type != "limit" or len(self.sent("place", "limit")) > 1:
                return out
            b.fill(out.id, str(req.limit_price), lots)
            rec = b.orders[out.id]
            price, rec.avg = rec.avg, rec.avg if priced else None
            answer = b.view(rec)
            if not priced:
                self.at.append((self.age + 20, lambda: setattr(rec, "avg", price)))
            return answer

        b.place = place  # type: ignore[method-assign]
        self.lose()

    def close(self, who: str) -> None:
        self.run(10)
        if who == "kill":
            self.r.kill(3)
        elif who == "end":
            self.r.gw._close_at = lambda: self.r.clock() + dt.timedelta(minutes=1)  # type: ignore[method-assign]
        elif who == "exit":
            self.ask()

    def ask(self) -> None:
        lots = self.t.held
        doc = self.r.intent(
            "exit", engine="options_clone", option=True, qty=lots, limit=1.9, stop=None, reason="TARGET"
        )
        assert self.r.submit(doc).status == "accepted"

    def land(self) -> None:
        super().land()
        out = sum(x.qty - x.filled for x in self.r.b.working(OCC) if x.side == "sell")
        self.over = max(self.over, out - self.r.b.held_qty(OCC))


@LAX
@pytest.mark.parametrize("priced", [True, False])
@pytest.mark.parametrize("who", ["rule", "kill", "end", "exit"])
def test_db7_no_stop_goes_out_after_a_sell_whose_answer_says_it_filled(
    tmp_path: Path, who: str, priced: bool, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax, priced=priced)
    s.close(who)
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    s.poll()  # an engine's exit is sent between two polls, and the next one books it
    assert s.t.state == "closed" and s.t.held == s.r.b.held_qty(OCC) == 0
    s.run(100)
    s.store.down = False
    s.run_for(30)
    assert s.over == 0 and not s.sent("place", "stop") and len(s.sent("place", "limit")) == 1
    assert s.t.state == "closed" and s.t.sells and not s.t.unpriced  # its price is booked, at once or when it came
    # the rule tells its own sale once, and the outage has its latch and its disarm whoever sold
    assert s.paged("DATABASE_LOST_SOLD_T1") == (who == "rule") and s.latched and not s.r.gw.armed()
    assert not [p for p in s.r.pages if "NO_STOP" in p or "CHECK_FAILED" in p or "SHORTFALL" in p]


@LAX
@pytest.mark.parametrize("priced", [True, False])
@pytest.mark.parametrize("who", ["rule", "kill", "end", "exit"])
def test_db7_what_a_sell_filled_in_part_by_its_answer_leaves_is_under_a_stop_or_sold(
    tmp_path: Path, who: str, priced: bool, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax, held=2, lots=1, priced=priced)
    s.close(who)
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    s.run(100)
    assert s.over == 0 and s.t.held == s.r.b.held_qty(OCC) <= 1
    assert s.t.held == 0 or s.stop_rests(1)
    assert {how for _, what, how in s.log if what == "place"} <= {"limit 2", "stop 1", "limit 1"}  # never for both


@LAX
@pytest.mark.parametrize("priced", [True, False])
def test_db7_a_sell_that_its_answer_says_ended_with_a_part_filled_leaves_the_rest_under_a_stop(
    tmp_path: Path, priced: bool, lax: bool
) -> None:
    """The broker takes what the market has and ends the order: the stop goes out in the same poll, for the rest alone."""
    s = Answers(tmp_path, lax=lax, held=2, lots=1, priced=priced)
    view = s.r.b.view

    def ended(r: Rec, nested: bool = False) -> BrokerOrder:
        if r.type == "limit" and r.side == "sell" and r.filled == 1 and r.status == "partially_filled":
            r.status = "canceled"
        return view(r, nested)

    s.r.b.view = ended  # type: ignore[method-assign]
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    assert s.over == 0 and s.stop_rests(1) and s.t.held == s.r.b.held_qty(OCC) == 1
    assert [how for _, what, how in s.log if what == "place"] == ["limit 2", "stop 1"]


@LAX
def test_db7_the_store_back_with_the_sale_in_the_answer_to_the_next_sell(tmp_path: Path, lax: bool) -> None:
    """The stop's cancel lands once the store is back: the trade is still followed (`_rest_bare`, `_go_on`, `_say_alone`)
    when a kill sells it, and the closed trade is left alone by each of them."""
    s = Answers(tmp_path, lax=lax)
    s.poll_until(lambda: bool(s.sent("cancel", "stop")) or s.age >= 46)
    s.land_s = 6.0
    s.store.down = False
    s.r.kill(3)
    s.run_for(130)
    assert s.t.state == "closed" and s.over == 0 and s.r.b.held_qty(OCC) == 0
    assert not [p for p in s.r.pages if "LOST_NO_STOP" in p or "CHECK_FAILED" in p or "SHORTFALL" in p]
