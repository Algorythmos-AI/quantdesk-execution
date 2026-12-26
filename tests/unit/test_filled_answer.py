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
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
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


# ---- the stream tells the sale, and no view can be read ------------------------------------------------------------
@LAX
@pytest.mark.parametrize("priced", [True, False])
@pytest.mark.parametrize("held", [1, 2])
def test_db7_a_sale_the_stream_told_while_no_view_can_be_read_is_booked_before_a_stop_goes_out(
    tmp_path: Path, held: int, priced: bool, lax: bool
) -> None:
    """The sell was answered "new". By the time the stream tells what it sold (one lot, and that it ended) the last view
    is too old to work any trade on, and only the end of the poll looks at it."""
    s = Sim(tmp_path, lots=held)
    b = s.r.b
    b.holds_lots_back = not lax
    s.lose()
    s.run(6)
    real = type(b).positions

    def dead(*_a: Any, **_k: Any) -> Any:
        raise TransportError("HTTP 503")

    for name in ("account", "positions", "open_orders"):
        setattr(b, name, dead)
    b.position = lambda symbol: next((p for p in real(b) if p.symbol == symbol), None)  # type: ignore[method-assign]
    s.run_for(18)
    s.r.kill(3)
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    (sell,) = s.working("limit")
    b.fill(sell.id, "1.90", 1)
    if held == 2:
        sell.status = "canceled"
    if not priced:
        sell.avg = None
    b.get = dead  # type: ignore[method-assign]
    s.r.gw.on_trade_update(TradeUpdate("fill", b.view(sell), None, 1, held - 1, "x", ""))
    s.run_for(10)
    assert not s.r.gw._may_close() and s.t.held == b.held_qty(OCC) == held - 1
    assert [how for _, what, how in s.log if what == "place"] == [f"limit {held}", *["stop 1"] * (held - 1)]
    assert bool(s.t.unpriced) == (not priced)


# ---- two closers in one poll ---------------------------------------------------------------------------------------
PAIRS = pytest.mark.parametrize("pair", ["kill+end", "end+expiry", "kill+silent", "exit+kill"])
LOST = pytest.mark.parametrize("lost", [True, False])
REASON = {"kill": "KILL_3", "end": "SESSION_END", "exit": "TARGET"}


def both(s: Answers, pair: str, *, lost: bool, engine: str | None = None) -> None:
    """Two closers are due at the next poll (an engine's exit goes out right before it)."""
    s.store.down = lost
    s.run_for(10)
    gw = s.r.gw
    if "end" in pair:
        gw._close_at = lambda: s.r.clock() + dt.timedelta(minutes=1)  # type: ignore[method-assign]
    if "expiry" in pair:
        gw._is_expiry = lambda contract: True  # type: ignore[method-assign]
    if "silent" in pair:
        gw.standing._silent = lambda engine: engine == "options_clone"  # type: ignore[method-assign]
    if "exit" in pair:
        s.ask()
    if "kill" in pair:
        s.r.kill(3, engine)


def sale_rows(s: Answers) -> list[str]:
    """The journal's rows of what the trade's own sells filled."""
    cids = set(s.t.exit_cids)
    return [
        str(x["event"])
        for x in s.r.journal.records()
        if x.get("client_order_id") in cids and "fill" in str(x.get("event", ""))
    ]


@LAX
@LOST
@pytest.mark.parametrize("priced", [True, False])
@PAIRS
def test_db7_a_second_closer_in_the_poll_of_a_sale_finds_nothing_left_to_close(
    tmp_path: Path, pair: str, priced: bool, lost: bool, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax, priced=priced)
    both(s, pair, lost=lost)
    s.poll()
    assert s.sent("place", "limit") and s.t.held == s.r.b.held_qty(OCC) == 0
    assert bool(s.t.unpriced) == s.t.result_unknown == s.r.gw._result_unknown() == (not priced)
    prices, s.at = [f for _, f in s.at], []  # by the clock: with the store well the outage's age does not run
    s.run_for(20)
    for tell in prices:
        tell()
    s.run_for(40)
    assert s.over == 0 and not s.sent("place", "stop") and len(s.sent("place", "limit")) == 1
    assert s.t.state == "closed" and s.t.exit_reason == REASON[pair.split("+", maxsplit=1)[0]]  # of the one that sold
    assert s.t.sells and not s.t.unpriced and not s.t.result_unknown and sale_rows(s) == ["fill"]
    assert not [p for p in s.r.pages if "SHORTFALL" in p or "NO_STOP" in p or "CHECK_FAILED" in p]


@LAX
@LOST
@pytest.mark.parametrize("priced", [True, False])
@PAIRS
def test_db7_a_second_closer_after_a_sell_that_ended_in_part_asks_for_the_rest_alone(
    tmp_path: Path, pair: str, priced: bool, lost: bool, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax, held=2, lots=1, priced=priced)
    ends_in_part(s)
    both(s, pair, lost=lost)
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    s.run_for(30)
    assert s.over == 0 and s.t.held == s.r.b.held_qty(OCC) <= 1
    assert s.t.held == 0 or s.stop_rests(1) or len(s.working("limit")) == 1
    asked = [how for _, what, how in s.log if what == "place"]
    assert asked[0] == "limit 2" and set(asked[1:]) <= {"limit 1", "stop 1"}
    assert not [p for p in s.r.pages if "SHORTFALL" in p or "CHECK_FAILED" in p]


@LAX
@pytest.mark.parametrize("priced", [True, False])
def test_db7_an_engines_exit_that_ended_in_part_leaves_the_rest_under_a_stop_at_the_next_poll(
    tmp_path: Path, priced: bool, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax, held=2, lots=1, priced=priced)
    ends_in_part(s)
    s.store.down = False
    s.run_for(10)
    s.ask()
    s.poll()
    assert s.over == 0 and s.stop_rests(1) and s.t.active and s.t.held == s.r.b.held_qty(OCC) == 1
    s.run_for(40)
    assert [how for _, what, how in s.log if what == "place"] == ["limit 2", "stop 1"]


def with_another(s: Answers) -> Trade:
    """A second engine's trade of one lot of the same contract, under a stop of its own."""
    s.store.down = False
    s.poll()
    doc = s.r.intent(engine="gap_hunter", option=True, qty=1, limit=2.0, stop=1.5, max_loss=500)
    seen = s.r.b.pos.pop(OCC)  # both entries were taken before the fill of either was seen
    res = s.r.submit(doc)
    s.r.b.pos[OCC] = seen
    assert res.status == "accepted", res.codes
    other = s.r.trade(doc)
    s.r.b.fill(other.entry_cid, "2.00")
    s.poll()
    assert s.stop_rests(2) and other.held == s.t.held == 1
    s.over = 0
    s.log.clear()
    return other


@LAX
@LOST
def test_db7_a_second_closer_leaves_another_trade_on_the_contract_its_lot_and_its_stop(
    tmp_path: Path, lost: bool, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax)
    other = with_another(s)
    stop = other.stop_broker_id
    both(s, "kill+silent", lost=lost, engine="options_clone")
    s.poll_until(lambda: bool(s.sent("place", "limit")))
    s.run_for(15)
    assert s.t.state == "closed" and s.t.held == 0 and other.state == "open" and other.held == 1
    assert [how for _, what, how in s.log if what == "place"] == ["limit 1"] and s.over == 0
    assert other.stop_broker_id == stop and s.stop_rests(1) and s.r.b.held_qty(OCC) == 1


@LAX
@LOST
def test_db7_a_second_closer_never_sells_the_lot_of_another_trade_as_its_own(
    tmp_path: Path, lost: bool, lax: bool
) -> None:
    """The kill sells the first trade, and the session's end then closes both: each sells its own lot, once."""
    s = Answers(tmp_path, lax=lax)
    other = with_another(s)
    both(s, "kill+end", lost=lost, engine="options_clone")
    s.poll()
    assert s.t.state == "closed" and len(s.t.exit_cids) == 1 and s.over == 0
    s.run_for(4)
    for x in s.working("limit"):
        s.r.b.fill(x.id, "1.90")
    s.run_for(30)
    assert other.state == "closed" and s.over == 0 and s.r.b.held_qty(OCC) == 0
    assert len(s.t.exit_cids) == 1 and not s.sent("place", "stop")


@LAX
def test_db7_an_engines_exit_posted_again_after_a_filled_answer_is_a_duplicate_and_sells_nothing(
    tmp_path: Path, lax: bool
) -> None:
    s = Answers(tmp_path, lax=lax)
    s.store.down = False
    s.run_for(10)
    doc = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    first, again = s.r.submit(doc), s.r.submit(doc)
    s.poll()
    later = s.r.submit(doc)
    assert (first.status, first.codes) == ("accepted", []) and "held" not in first.detail
    assert again.status == later.status == "duplicate" and again.codes == later.codes == []
    assert len(s.sent("place", "limit")) == 1 and not s.sent("place", "stop") and sale_rows(s) == ["fill"]
    assert s.t.state == "closed" and s.t.exit_reason == "TARGET" and not s.t.held_exits


@LAX
@LOST
@pytest.mark.parametrize("priced", [True, False])
@pytest.mark.parametrize("held, another", [(1, False), (2, False), (1, True)], ids=["1", "2", "1 beside another"])
def test_db7_the_answer_to_an_exit_that_sold_every_lot_at_once_says_flat_and_closed(
    tmp_path: Path, held: int, another: bool, priced: bool, lost: bool, lax: bool
) -> None:
    """The engine is told in the answer itself (docs/engine-api.md), not after the next poll."""
    s = Answers(tmp_path, lax=lax, held=held, priced=priced)
    other = with_another(s) if another else None
    s.store.down = lost
    s.run_for(10)
    doc = s.r.intent("exit", engine="options_clone", option=True, qty=held, limit=1.9, stop=None, reason="TARGET")
    res = s.r.submit(doc)
    assert (res.status, res.codes) == ("accepted", [])
    assert (res.detail["flat"], res.detail["state"]) == (True, "closed") and s.t.state == "closed"
    assert s.sent("place", "limit") and s.r.b.held_qty(OCC) == (1 if other else 0)
    assert other is None or (other.state, other.held) == ("open", 1)


def ends_in_part(s: Answers) -> None:
    """The broker takes what the market has and ends the order, and its answer says both."""
    view = s.r.b.view

    def ended(r: Rec, nested: bool = False) -> BrokerOrder:
        if r.type == "limit" and r.side == "sell" and 0 < r.filled < r.qty and r.status == "partially_filled":
            r.status = "canceled"
        return view(r, nested)

    s.r.b.view = ended  # type: ignore[method-assign]
