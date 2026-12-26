"""FX-1 and FX-2: the stop the broker made with a stock entry (its OTO leg), over a restart that lost what it did.

That stop has no leg in the outbox: its client order id is the broker's. What it filled is known from the trade's file
alone, and from the broker, by its own id or nested in the entry. Two ways a full disk and a crash lost it:

  * FX-1: it filled in part, a later stop or a sell took the rest, and the file of before says neither. The new process
    has the later order from the journal or the broker's list, and never asks for the first: the lots it sold are sold
    again, or stay in the books for ever.
  * FX-2: the file is still at `entering`. The new process finds the later stop, ties it to the trade, then reads the
    entry as filled and puts the entry's own stop, long cancelled, over it: nobody follows the one that rests.

Required: before anything of such a trade is sized or sent, what the entry's own stop filled is booked, by value and
once, whatever stop the trade has now; while the broker does not answer for it the trade is held, as for an unread
order list; and a later stop that is tied and has not ended stays the trade's stop.

The sweep at the end ends the process at every write and every call to the broker of such a trade, with a broker that
holds the lots of a working sell back and one that does not, with and without other lots of the symbol in the account.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import os
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger
from quantdesk_core.clock import ET

from doubles.fake_broker import FakeBroker, Rec
from doubles.rig import OCC, Rig
from quantdesk_execution import jobs
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import AssetClass, OrderRequest
from unit.test_budget_floor import _metered
from unit.test_exit_saves_unwritten import LOTS, SYM, ProcessDied, polls

UNREAD = "ORDER_LIST_UNREADABLE"
LEASE_RUNS_OUT_S = 120.0
FILLED = 3  # what the entry's own stop fills before it is cancelled


class World:
    """A rig whose disk can be full (the trade files, the journal) and whose process can end at any write or any
    write to the broker; and what the trade's own orders did there."""

    def __init__(self, tmp: Path, mp: pytest.MonkeyPatch, *, lax: bool = False, others: int = 0) -> None:
        self.full: set[str] = set()  # of "file", "journal": what the disk takes nothing of now
        self.fills_up = {"file", "journal"}  # and from the moment `trouble` says so
        self.counting = True
        self.steps, self.dies_at = 0, 0
        self.others = others
        self.wrong: list[str] = []
        self._holder = itertools.count(2)
        mp.setattr(os, "fsync", lambda fd: None)  # the process ends here, never the power
        self.r = Rig(tmp)
        self.r.b.holds_lots_back = not lax
        save, append, place, cancel = TradeStore.save, ledger.append, self.r.b.place, self.r.b.cancel

        def saves(store: TradeStore, t: Trade) -> None:
            self.step()
            if "file" in self.full:
                raise OSError(28, "No space left on device")
            save(store, t)
            self.step()

        def appends(path: Any, rec: Any, *a: Any, **k: Any) -> Any:
            self.step()
            if "journal" in self.full:
                raise ledger.LedgerWriteError("no space left on device")
            out = append(path, rec, *a, **k)
            self.step()
            return out

        def places(req: OrderRequest) -> Any:
            self.step()
            o = place(req)
            self.look()
            self.step()
            return o

        def cancels(broker_order_id: str, *, protective: bool = True) -> None:
            self.step()
            cancel(broker_order_id, protective=protective)
            self.step()

        mp.setattr(TradeStore, "save", saves)
        mp.setattr(ledger, "append", appends)
        self.r.b.place = places  # type: ignore[method-assign]
        self.r.b.cancel = cancels  # type: ignore[method-assign]
        self.r.clock.on_sleep.append(self.look)

    def trouble(self) -> None:
        """The disk is full from here on (or part of it, or nothing of it), and the steps are counted from here."""
        self.full, self.counting, self.steps = set(self.fills_up), True, 0

    def step(self) -> None:
        self.steps += self.counting
        if self.steps == self.dies_at:
            raise ProcessDied

    # ---- the trade's own orders at the broker
    def orders(self) -> list[Rec]:
        b: FakeBroker = self.r.b
        mine = [o for o in b.orders.values() if (b.orders[o.parent] if o.parent else o).cid.startswith("qd-")]
        return [o for o in mine if o.symbol in (SYM, OCC)]

    def bought(self) -> int:
        return sum(o.filled for o in self.orders() if o.side == "buy")

    def sold(self) -> int:
        return sum(o.filled for o in self.orders() if o.side == "sell")

    def resting(self) -> list[Rec]:
        return [
            o for o in self.orders() if o.side == "sell" and statuses.can_fill(o.status) and o.status not in ("held",)
        ]

    def look(self) -> None:
        """Never more sold than bought, and never more on sale than is held."""
        held = self.bought() - self.sold()
        on_sale = sum(o.qty - o.filled for o in self.resting())
        if held < 0 or on_sale > max(held, 0):
            self.wrong.append(f"held {held}, on sale {on_sale}")

    # ---- the process
    def polls(self, n: int) -> None:
        polls(self.r, n, self.look)

    def restart(self) -> Trade:
        """A new process under a new holder, the disk with room again, once the lease of the one before ran out."""
        self.full, self.dies_at = set(), 0
        if self.others:
            row = self.r.b.pos.setdefault(SYM, [0, 0, None])
            row[0] += self.others
            self.others = 0
        self.r.clock.sleep(LEASE_RUNS_OUT_S)
        self.r.holder = f"execution.serve.{next(self._holder)}"
        self.r.restart()
        self.r.beat()
        return self.trade()

    def trade(self) -> Trade:
        (t,) = self.r.oms.trades.values()
        return t

    def raises_the_stop(self, level: float = 19.5) -> Any:
        return self.r.submit(self.r.intent("protect", stop=level, reason="TRAIL"))

    def exits(self, qty: int) -> Any:
        return self.r.submit(self.r.intent("exit", qty=qty, limit=19.98, stop=None))

    def market_takes_every_sell(self) -> None:
        self.r.fill_sells_when_sleeping(SYM)
        self.r.fill_sells_when_sleeping(SYM, "market", "19.90")


def part_sold(w: World) -> Trade:
    """Ten lots; the disk is full from here on; the entry's own stop sells three of them."""
    w.r.arm()
    _, t = w.r.entered()
    w.trouble()
    w.r.b.fill(w.r.b.resting_stops(SYM)[0].id, "18.99", qty=FILLED)
    w.polls(1)
    return t


def still_entering(w: World) -> None:
    """The entry is sent; the disk is full from here on; it fills and its own stop is live: the file says `entering`."""
    w.r.arm()
    w.r.quotes.set(SYM, "19.99", "20.01")
    doc = w.r.intent(qty=LOTS)
    assert w.r.submit(doc).status == "accepted"
    w.trouble()
    w.r.b.fill(w.r.trade(doc).entry_cid, "20.00")
    w.polls(2)


STRICT_AND_LAX = pytest.mark.parametrize("lax", [False, True], ids=["strict", "lax"])
OTHER_LOTS = pytest.mark.parametrize("others", [0, LOTS], ids=["no_other_lots", "other_lots"])


# ---- FX-2: a later stop that is tied stays the trade's stop ------------------------------------------------------------
@STRICT_AND_LAX
@pytest.mark.parametrize("journal_too", [False, True], ids=["file", "file_and_journal"])
def test_fx2_a_raised_stop_stays_the_trade_s_when_the_file_is_still_at_entering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lax: bool, journal_too: bool
) -> None:
    w = World(tmp_path, monkeypatch, lax=lax, others=LOTS)
    w.fills_up = {"file", "journal"} if journal_too else {"file"}
    still_entering(w)
    assert w.raises_the_stop().status == "accepted"
    (raised,) = w.r.b.resting_stops(SYM)
    t = w.restart()
    assert t.state == "entering"
    w.polls(5)
    assert [x.id for x in w.resting()] == [raised.id] and t.stop_broker_id == raised.id and t.held == LOTS
    assert not t.stop_is_leg and "PROTECT_MISSING" not in w.r.pages
    assert "PART_STOP_IS_THE_STOP" not in [n[1] for n in t.notes]  # nor was it lost and found again (LO-1's repair)
    w.market_takes_every_sell()
    w.r.kill(3)
    w.polls(10)
    assert t.state == "closed" and w.sold() == LOTS and w.wrong == []


@STRICT_AND_LAX
@pytest.mark.parametrize("option", [False, True], ids=["stock", "option"])
def test_fx3_stops_found_for_a_trade_still_at_entering_never_close_it_before_its_entry_is_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lax: bool, option: bool
) -> None:
    """Two raises, so the list shows two stops no record has. Until the entry is read the trade holds nothing in its
    own books: that is not a trade whose lots are all sold."""
    w = World(tmp_path, monkeypatch, lax=lax)
    w.fills_up, r = {"file", "journal"}, w.r
    sym, lots, levels = (OCC, 1, (1.6, 1.7)) if option else (SYM, LOTS, (19.5, 19.6))
    kw: dict[str, Any] = {"engine": "options_clone", "option": True, "qty": 2} if option else {}
    if option:
        r.arm()
        r.quotes.set(OCC, "1.99", "2.01")
        doc = r.intent(limit=2.0, stop=1.5, **kw)
        assert r.submit(doc).status == "accepted"
        w.trouble()
        r.b.fill(r.trade(doc).entry_cid, "2.00")
        w.polls(2)
    else:
        still_entering(w)
    for level in levels:
        assert r.submit(r.intent("protect", stop=level, reason="TRAIL", **kw)).status == "accepted"
        w.polls(2)
    (stop,) = r.b.resting_stops(sym)
    t = w.restart()
    assert t.state == "entering"
    w.polls(5)
    assert t.state == "open" and t.held == lots == w.bought() and t.stop_broker_id == stop.id
    assert [x.id for x in w.resting()] == [stop.id] and w.wrong == []


def test_fx2_the_entry_s_own_stop_is_the_trade_s_when_nothing_took_its_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path, monkeypatch)
    still_entering(w)
    (own,) = w.r.b.resting_stops(SYM)
    t = w.restart()
    w.polls(3)
    assert (
        t.state == "open" and t.stop_broker_id == own.id and t.stop_is_leg and [x.id for x in w.resting()] == [own.id]
    )


def test_fx2_the_entry_s_own_stop_that_ended_is_not_taken_after_a_sell_and_the_lots_get_a_new_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exit cancelled it, its sell filled in part and ended: what is left gets a stop, and nothing is missing."""
    w = World(tmp_path, monkeypatch)
    still_entering(w)

    def dies(req: OrderRequest) -> None:
        if req.type == "limit" and req.side == "sell":
            w.dies_at = w.steps + 1  # once the broker has taken it

    w.r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        w.exits(LOTS)
    (sell,) = w.resting()
    w.r.b.fill(sell.id, "19.98", qty=4)
    t = w.restart()
    w.polls(5)
    assert [(x.type, x.qty) for x in w.resting()] == [("stop", LOTS - 4)] and t.held == LOTS - 4 and w.sold() == 4
    assert "PROTECT_MISSING" not in w.r.pages and w.wrong == []


def test_fx2_a_part_filled_entry_keeps_the_stop_that_rests_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H1: four of ten filled, the rest cancelled, a stop of ours rests for the four. The file is still at `entering`."""
    w = World(tmp_path, monkeypatch, others=LOTS)
    w.r.arm()
    w.r.quotes.set(SYM, "19.99", "20.01")
    doc = w.r.intent(qty=LOTS)
    w.r.submit(doc)
    w.full = {"file", "journal"}
    w.r.b.fill(w.r.trade(doc).entry_cid, "20.00", qty=4)
    w.polls(3)
    (stop,) = w.r.b.resting_stops(SYM)
    t = w.restart()
    assert t.state == "entering"
    w.polls(5)
    assert (
        t.state == "open" and t.held == 4 and t.stop_broker_id == stop.id and [x.id for x in w.resting()] == [stop.id]
    )
    assert "PART_STOP_IS_THE_STOP" not in [n[1] for n in t.notes]  # nor was it lost and found again (LO-1's repair)
    assert w.wrong == []


# ---- FX-7: a stop that waits for the rest of the buy is no stop yet ----------------------------------------------------
RESTARTS = pytest.mark.parametrize("restart", ["before_the_timer", "after_the_timer"])
WASH = pytest.mark.parametrize("wash", [False, True], ids=["sells_taken", "wash_trade_rule"])


def _part_filled_and_restarted(tmp: Path, mp: pytest.MonkeyPatch, *, restart: str, wash: bool) -> tuple[World, Trade]:
    """H1: four of ten filled, and the cancel of the rest stays pending: the entry's own stop is `held`. The process
    ends before its H1 timer runs out (the file says `entering`) or after it, its sells refused."""
    w = World(tmp, mp)
    r = w.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=LOTS)
    assert r.submit(doc).status == "accepted"
    r.b.slow_cancel, r.b.refuse_all_sells = True, True
    r.b.fill(r.trade(doc).entry_cid, "20.00", qty=4)
    if restart == "after_the_timer":
        w.polls(12)
        assert r.trade(doc).state == "open" and r.trade(doc).protect_given_up
    r.b.refuse_all_sells, r.b.wash_trade = False, wash
    t = w.restart()
    assert (t.state == "entering") is (restart == "before_the_timer") and t.active
    return w, t


@RESTARTS
@WASH
@pytest.mark.parametrize("then", ["nothing", "exit", "kill3"])
def test_fx7_lots_whose_buy_waits_for_its_cancel_are_sold_after_a_restart_as_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restart: str, wash: bool, then: str
) -> None:
    """Not under a stop, so it is said and they are sold, by an exit and kill 3 too. Where the broker refuses a sell
    beside the buy (its wash-trade rule), the sells are sent all the same, and one is taken once the cancel has landed."""
    w, t = _part_filled_and_restarted(tmp_path, monkeypatch, restart=restart, wash=wash)
    pages = len(w.r.pages)
    w.market_takes_every_sell()
    w.polls(1)
    if then == "kill3":
        w.r.kill(3)
    if then == "exit":
        w.exits(4)
    w.polls(40)
    if wash:
        assert t.held == 4 and len(t.exit_cids) >= 2  # refused, and tried again a minute later, as without a restart
        w.r.b.slow_cancel = False
        w.r.b.settle()
        w.polls(40)
    assert t.state == "closed" and w.sold() == w.bought() == 4 and w.resting() == [] and w.wrong == []
    if then == "nothing":
        assert "PROTECT_FAILED_CLOSING" in w.r.pages[pages:]


@RESTARTS
def test_fx7_a_buy_that_completes_after_the_restart_still_has_its_own_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restart: str
) -> None:
    w, t = _part_filled_and_restarted(tmp_path, monkeypatch, restart=restart, wash=True)
    w.polls(3)
    own = _own(w)
    assert own.status == "held" and t.held == 4
    w.r.b.fill(t.entry_cid, "20.00", qty=LOTS - 4)
    w.polls(3)
    assert t.held == LOTS and t.stop_broker_id == own.id and t.stop_is_leg and [x.id for x in w.resting()] == [own.id]
    w.r.b.fill(own.id, "18.99")
    w.polls(3)
    assert t.state == "closed" and t.sold_qty == w.sold() == LOTS and w.wrong == []


# ---- FX-10: a buy that ends while the service is down, after its H1 timer ----------------------------------------------
def _open_after_the_timer(w: World) -> str:
    """Four of ten filled, the cancel of the rest hangs, and the H1 timer opened the trade with the four, its sells
    refused. From here on both are taken. The buy's own id."""
    r = w.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=LOTS)
    assert r.submit(doc).status == "accepted"
    r.b.slow_cancel, r.b.refuse_all_sells = True, True
    cid = r.trade(doc).entry_cid
    r.b.fill(cid, "20.00", qty=4)
    w.polls(12)
    assert r.trade(doc).state == "open" and r.trade(doc).held == 4 and r.trade(doc).protect_given_up
    r.b.refuse_all_sells = r.b.slow_cancel = False
    return cid


@OTHER_LOTS
@pytest.mark.parametrize("ends", ["complete", "its_stop_sold_some", "its_stop_sold_all", "part_filled_and_cancelled"])
def test_fx10_what_a_buy_filled_while_the_service_was_down_is_booked_and_covered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, others: int, ends: str
) -> None:
    """The trade is open with the four lots the timer found. The read of the entry for its own stop is the one that
    sees the buy ended: nobody reads it again, so its late lots are booked there, and before what the stop sold."""
    w = World(tmp_path, monkeypatch, others=others)
    r, cid = w.r, _open_after_the_timer(w)
    if ends == "part_filled_and_cancelled":
        r.b.fill(cid, "20.00", qty=3)
        r.b.settle()
    else:
        r.b.fill(cid, "20.00")
    if ends.startswith("its_stop_sold"):
        r.b.fill(_own(w).id, "18.99", qty=FILLED if ends == "its_stop_sold_some" else LOTS)
    t = w.restart()
    w.polls(3)
    left = w.bought() - w.sold()
    assert t.filled_qty == w.bought() and t.held == left and w.wrong == []
    if ends in ("complete", "its_stop_sold_some"):
        assert [x.id for x in w.resting()] == [t.stop_broker_id] == [_own(w).id] and t.stop_is_leg
    w.market_takes_every_sell()
    if left:
        w.r.kill(3)
    w.polls(40)
    assert t.state == "closed" and t.sold_qty == w.sold() == w.bought() and w.resting() == [] and w.wrong == []


@OTHER_LOTS
def test_fx10_the_stop_of_a_filled_buy_is_the_trade_s_though_still_shown_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, others: int
) -> None:
    """`held` says it waits for the rest of the buy. The buy is filled, so it waits for nothing: the broker's list is
    late, and nobody else asks for this stop again."""
    w = World(tmp_path, monkeypatch, others=others)
    w.r.b.fill(_open_after_the_timer(w), "20.00")
    own = _own(w)
    own.status = "held"
    t = w.restart()
    w.polls(1)
    own.status = "new"
    w.polls(3)
    assert t.held == LOTS and t.stop_broker_id == own.id and t.stop_is_leg and [x.id for x in w.resting()] == [own.id]
    w.r.b.fill(own.id, "18.99")
    w.polls(3)
    assert t.state == "closed" and t.sold_qty == w.sold() == LOTS and w.wrong == []


# ---- FX-1: what the entry's own stop filled is booked before anything is sized ---------------------------------------
def _own(w: World) -> Rec:
    return next(o for o in w.orders() if o.parent)


def _own_stop_unanswered(w: World) -> Callable[[], None]:
    """The broker does not answer for the entry nor for the stop made with it, until the returned function is called.
    Everything else answers."""
    real, ids = w.r.b.get, {_own(w).id, _own(w).parent}

    def get(broker_id: str, *, priority: bool = False) -> Any:
        if broker_id in ids:
            raise TransportError("ReadTimeout")
        return real(broker_id, priority=priority)

    w.r.b.get = get  # type: ignore[method-assign,assignment]

    def answers() -> None:
        w.r.b.get = real  # type: ignore[method-assign]

    return answers


def _rest_goes(w: World, how: str) -> None:
    """What takes the place of the entry's own stop: a raised stop, or a sell of the seven lots left."""
    res = w.raises_the_stop() if how == "raise" else w.exits(LOTS - FILLED)
    assert res.status == "accepted"
    assert _own(w).filled == FILLED and _own(w).status == "canceled"


@STRICT_AND_LAX
@OTHER_LOTS
@pytest.mark.parametrize("entering", [False, True], ids=["open", "entering"])
@pytest.mark.parametrize("how", ["raise", "exit"])
def test_fx1_lots_the_entry_s_own_stop_sold_are_not_sold_again_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, entering: bool, others: int, lax: bool
) -> None:
    w = World(tmp_path, monkeypatch, lax=lax, others=others)
    if entering:
        still_entering(w)
        w.r.b.fill(_own(w).id, "18.99", qty=FILLED)
        w.polls(1)
    else:
        part_sold(w)
    _rest_goes(w, how)
    t = w.restart()
    assert t.state == ("entering" if entering else "open") and t.sells == {}
    w.polls(1)
    assert t.sells[_own(w).id] == [str(FILLED), "18.99"] and t.held == LOTS - FILLED
    w.polls(3)
    assert sum(o.qty - o.filled for o in w.resting()) == LOTS - FILLED
    w.market_takes_every_sell()
    w.r.kill(3)
    w.polls(20)
    assert t.state == "closed" and w.sold() == w.bought() == LOTS and w.wrong == []


@OTHER_LOTS
def test_fx1_an_exit_asked_before_the_first_poll_sells_what_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, others: int
) -> None:
    w = World(tmp_path, monkeypatch, others=others)
    part_sold(w)
    _rest_goes(w, "raise")
    t = w.restart()
    w.market_takes_every_sell()
    assert w.r.lease.acquire() and w.r.gw.last_view is None  # held, and no poll yet
    assert w.exits(LOTS).status == "accepted"
    w.polls(3)
    assert t.state == "closed" and w.sold() == LOTS and w.wrong == []


@OTHER_LOTS
def test_fx1_while_the_broker_does_not_answer_for_it_the_trade_is_held_and_its_stop_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, others: int
) -> None:
    w = World(tmp_path, monkeypatch, others=others)
    part_sold(w)
    _rest_goes(w, "raise")
    (raised,) = w.resting()
    t = w.restart()
    answers, placed = _own_stop_unanswered(w), len(w.r.b.placed)
    w.exits(LOTS)
    w.r.kill(3)
    w.polls(30)
    assert [x.id for x in w.resting()] == [raised.id] and len(w.r.b.placed) == placed and w.sold() == FILLED
    assert w.r.pages.count(UNREAD) == 1 and t.trade_id in w.r.oms.unread
    answers()
    w.market_takes_every_sell()
    w.polls(10)
    assert t.state == "closed" and w.sold() == LOTS and w.wrong == [] and not w.r.oms.unread


@pytest.mark.parametrize(
    "answer", [BrokerRejected(403, "read refused"), ValueError("no JSON")], ids=["refused", "unusable"]
)
@pytest.mark.parametrize("need", ["stop", "kill3"])
def test_fx1_a_refused_read_of_the_entry_holds_its_own_trade_and_ends_no_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, need: str, answer: Exception
) -> None:
    """A read the broker refuses (a 403: `BrokerRejected`, not a lost answer) is no answer either. Every poll goes on
    to its end: another trade gets its stop and is closed by kill 3, and the owner is paged. Joined: the sender calls a
    refused read unanswered already (`read_id`); an answer that cannot be used is caught nowhere before."""
    monkeypatch.setattr(os, "fsync", lambda fd: None)
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    r.entered()
    r.entered(symbol="DEF", qty=LOTS)
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"
    (raised,) = r.b.resting_stops(SYM)
    entry = next(o.parent for o in r.b.orders.values() if o.symbol == SYM and o.parent)
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.2"
    r.restart()
    real = r.b.get

    def get(broker_id: str, *, priority: bool = False) -> Any:
        if broker_id == entry:
            raise answer
        return real(broker_id, priority=priority)

    r.b.get = get  # type: ignore[method-assign,assignment]
    (held,) = [t for t in r.oms.trades.values() if t.symbol == SYM]
    (other,) = [t for t in r.oms.trades.values() if t.symbol == "DEF"]
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.fill_sells_when_sleeping(SYM)
        r.fill_sells_when_sleeping("DEF")
        r.kill(3)
    polls(r, 10)
    assert r.gw.last_view == r.clock()
    assert len(r.b.resting_stops("DEF")) == 1 if need == "stop" else other.state == "closed"
    assert held.trade_id in r.oms.unread and r.b.resting_stops(SYM) == [raised] and r.pages.count(UNREAD) == 1
    r.b.get = real  # type: ignore[method-assign]
    polls(r, 10)
    assert not r.oms.unread and (held.state == "closed") is (need == "kill3")


# ---- a read the broker refuses, asked again and again ---------------------------------------------------------------------
EVERY_POLL_S, FAR_APART_S = 10.0, 30.0


def _held_by_a_refused_read(
    tmp: Path, mp: pytest.MonkeyPatch, symbols: list[str], error: Exception | None = None
) -> tuple[Rig, set[str], list[tuple[str, Any]]]:
    """Each of `symbols` has a raised stop, so the next process reads its entry, and that read is refused; DEF keeps the
    stop made with its entry. The refused orders (emptied: the reads answer), and every read of one with its time."""
    mp.setattr(os, "fsync", lambda fd: None)
    r = Rig(tmp)
    r.arm(max_positions=4)
    for symbol in [*symbols, "DEF"]:
        r.entered(symbol=symbol, qty=LOTS)
    for symbol in symbols:
        assert r.submit(r.intent("protect", symbol=symbol, stop=19.5, reason="TRAIL")).status == "accepted"
    refused = {o.parent for o in r.b.orders.values() if o.symbol in symbols and o.parent}
    assert len(refused) == len(symbols)
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.2"
    r.restart()
    r.oms.s.confirm_polls = 20  # as in production
    return r, refused, _refuses(r, refused, error)


def _refuses(r: Rig, ids: set[str], error: Exception | None = None) -> list[tuple[str, Any]]:
    real, asked = r.b.get, []

    def get(broker_id: str, *, priority: bool = False) -> Any:
        if broker_id in ids:
            asked.append((broker_id, r.clock()))
            raise error or BrokerRejected(403, "read refused")
        return real(broker_id, priority=priority)

    r.b.get = get  # type: ignore[method-assign,assignment]
    return asked


def _by(r: Rig, symbol: str) -> Trade:
    (t,) = [t for t in r.oms.trades.values() if t.symbol == symbol]
    return t


@pytest.mark.parametrize("need", ["stop", "kill3"])
@pytest.mark.parametrize("held", [1, 2, 3])
def test_fx1_refused_reads_of_held_trades_leave_the_calls_another_trade_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: int, need: str
) -> None:
    """Behind the real call budget: two trades whose read was refused at every poll took every call there is, and the
    third got no stop and was never closed. It is done as fast as with one."""
    r, _, _ = _held_by_a_refused_read(tmp_path, monkeypatch, ["ABC", "GHI", "JKL"][:held])
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    polls(r, 60)
    other = _by(r, "DEF")
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.fill_sells_when_sleeping("DEF")
        r.kill(3)
    start, done = r.clock(), False
    while not done and (r.clock() - start).total_seconds() < 60:
        polls(r, 1)
        done = bool(r.b.resting_stops("DEF")) if need == "stop" else other.state == "closed"
    assert done and (r.clock() - start).total_seconds() <= {"stop": 2.0, "kill3": 2.5}[need]
    assert len(r.oms.unread) == held and r.pages.count(UNREAD) == 1


def test_fx1_a_refused_read_is_asked_at_every_poll_for_10_s_then_once_in_30_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """And once the broker answers, the trade is held no more within those 30 s."""
    r, refused, asked = _held_by_a_refused_read(tmp_path, monkeypatch, [SYM])
    t = _by(r, SYM)
    for ask in range(
        24
    ):  # an exit, and from then on kill 3 too, ask for the read themselves: it is not made more often
        r.submit(r.intent("exit", qty=LOTS, limit=19.98 - ask / 100, stop=None))
        if ask == 4:
            r.kill(3)
        polls(r, 5)
    times = [at for _, at in asked]
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(times)]
    early = [g for at, g in zip(times[1:], gaps, strict=True) if (at - times[0]).total_seconds() < EVERY_POLL_S]
    late = gaps[len(early) :]
    assert len(early) >= 4 and max(early) <= 2.0
    assert len(late) >= 5 and min(late[1:]) >= FAR_APART_S and max(late) <= FAR_APART_S + 2.0
    assert t.trade_id in r.oms.unread and r.pages.count(UNREAD) == 1
    refused.clear()
    start = r.clock()
    while r.oms.unread and (r.clock() - start).total_seconds() < 60:
        polls(r, 1)
    assert (r.clock() - start).total_seconds() <= FAR_APART_S
    refused.add(asked[0][0])  # refused again after an answer: a new refusal, asked at every poll again
    r.oms._no_own_stop.add(t.trade_id)
    n = len(asked)
    polls(r, 3)  # one unanswered lookup a poll (C3-P5): in the second of them it is the turn of the trade kill 3 closes
    assert len(asked) == n + 2


def test_fx1_a_read_without_an_answer_is_asked_once_at_every_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait is for a refusal only: a lost answer says nothing of the next one. An exit asks for the read once more,
    and kill 3, which goes to the sell at every poll, not at all: every read of the entry is counted. While kill 3
    closes the other trade, that one's lookups have every second poll (one unanswered lookup a poll, C3-P5)."""
    r, _, asked = _held_by_a_refused_read(tmp_path, monkeypatch, [SYM], TransportError("TIMEOUT"))
    polls(r, 10)
    assert len(asked) == 10
    r.submit(r.intent("exit", qty=LOTS, limit=19.98, stop=None))
    assert len(asked) == 11
    r.kill(3)
    polls(r, 40)
    assert len(asked) == 11 + 20 and _by(r, SYM).held == LOTS


def test_fx1_the_entry_s_own_stop_read_by_its_id_waits_after_a_refusal_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The trade's stop is the one made with its entry, it sold everything while the service was down, and the read of
    it is refused."""
    w = World(tmp_path, monkeypatch)
    w.r.arm()
    _, t = w.r.entered()
    own = _own(w)
    r = w.r
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.b.fill(own.id, "18.99")
    r.holder = "execution.serve.2"
    r.restart()
    t = _by(r, SYM)
    refused = {own.id}
    asked = _refuses(r, refused)
    polls(r, 120)
    assert t.stop_broker_id == own.id and t.trade_id in r.oms.unread
    assert 6 <= len(asked) <= 14  # 10 s at every poll of 2 s, then 230 s once in 30 s
    refused.clear()
    polls(r, 16)
    assert t.state == "closed" and w.sold() == LOTS and not r.oms.unread


def test_fx1_the_log_names_the_error_that_holds_a_trade_and_never_its_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A defect of our own holds the trade as a refusal does: the class of the error is what tells them apart."""
    defect: list[Exception] = [KeyError("https://broker.example/v2/orders/1")]
    r, _, _ = _held_by_a_refused_read(tmp_path, monkeypatch, [SYM], defect[0])
    lines: list[tuple[str, dict[str, Any]]] = []
    r.oms.log = lambda event, **fields: lines.append((event, fields))
    polls(r, 5)
    assert [x for x in lines if x[0] == "own_stop_unread"] == [("own_stop_unread", {"error": "KeyError"})]
    assert "broker.example" not in repr(lines) and "/v2/orders" not in repr(lines)
    r2, _, _ = _held_by_a_refused_read(tmp_path / "2", monkeypatch, [SYM])
    r2.oms.log = lambda event, **fields: lines.append((event, fields))
    polls(r2, 5)
    assert [x for x in lines if x[0] == "own_stop_unread"][1:] == [("own_stop_unread", {"error": "BrokerRejected"})]


REFUSED = "BROKER_REJECTED"


def test_fx1_a_refused_read_of_a_filled_entry_is_paged_once_and_taken_up_by_the_next_poll_that_is_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_sync_entry`: a routine read, so it is asked at every poll. Lots just bought are not left waiting for it."""
    w = World(tmp_path, monkeypatch)
    w.r.arm()
    _, t = w.r.entered(fill=False)
    refused = {w.r.b.by_cid[t.entry_cid]}
    asked = _refuses(w.r, refused)
    w.r.b.fill(t.entry_cid, "20.00")  # it has left the open orders: only a read says how it ended
    w.polls(40)
    assert t.state == "entering" and len(asked) == 40 and w.r.pages.count(REFUSED) == 1
    refused.clear()
    w.polls(1)
    assert t.state == "open" and t.held == LOTS and [x.id for x in w.resting()] == [t.stop_broker_id]


def test_fx1_a_refused_read_of_a_buy_that_has_not_ended_keeps_nothing_of_its_trade_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_late_entry_fills`: the H1 timer opened the trade, and the buy's cancel hangs. The lots it has are sold, and
    that sale is booked, though the read of the buy is refused."""
    w = World(tmp_path, monkeypatch)
    w.r.b.wash_trade = False
    cid = _open_after_the_timer(w)
    w.r.b.slow_cancel = True
    t = _by(w.r, SYM)
    asked = _refuses(w.r, {w.r.b.by_cid[cid]})
    w.market_takes_every_sell()
    w.polls(40)
    assert asked and not w.r.outbox.legs[cid].terminal
    assert t.held == 0 and w.sold() == 4 and w.wrong == [] and w.r.pages.count(REFUSED) == 1


def test_fx1_a_refused_read_of_one_sell_leaves_the_others_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_book_sell_legs`: an old stop whose end cannot be read does not hide what the next one sold."""
    w = World(tmp_path, monkeypatch)
    r = w.r
    r.arm()
    _, t = r.entered()
    for stop in (19.4, 19.5):
        assert r.submit(r.intent("protect", stop=stop, reason="TRAIL")).status == "accepted"
    first, second = (r.outbox.legs[c] for c in t.protect_cids)
    first.state, first.status = S.WORKING, "new"  # its end was never seen
    r.oms.s._done.clear()
    asked = _refuses(r, {first.broker_id or ""})
    r.b.fill(second.broker_id or "", "19.49")
    w.polls(2)  # nothing more is looked up in the poll of the refused read (C3-P5): the next one asks for the second
    assert len(asked) == 1 and t.state == "closed" and t.sold_qty == w.sold() == LOTS and r.pages.count(REFUSED) == 1


def test_fx1_a_refused_read_of_the_trade_s_stop_rests_no_second_one_and_leaves_the_calls_to_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_book_sell_legs`, then `_protect`: the stop filled, and the read that says so is refused. One read a poll, then
    one in 30 s, never one for each of the two; nothing is sent for lots that may be sold.
    The order history, which would tell the fill (V3-6), has no row of the stop here."""
    w = World(tmp_path, monkeypatch)
    r = w.r
    refused: set[str] = set()
    past = r.b.orders_since
    r.b.orders_since = lambda *a, **k: [o for o in past(*a, **k) if o.id not in refused]  # type: ignore[method-assign]
    r.arm()
    _, t = r.entered()
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"
    stop = t.stop_broker_id
    refused.add(stop)
    asked = _refuses(r, refused)
    r.b.fill(stop, "19.49")
    placed = len(r.b.placed)
    w.polls(60)
    assert t.state == "open" and t.stop_broker_id == stop and len(r.b.placed) == placed
    assert 6 <= len(asked) <= 10 and r.pages.count(REFUSED) == 1  # 10 s at every poll of 2 s, then 110 s once in 30 s
    refused.clear()
    w.polls(16)
    assert t.state == "closed" and t.sold_qty == w.sold() == LOTS and w.wrong == []


@pytest.mark.parametrize("says", ["still_working", "no_leg"])
def test_fx1_an_answer_that_does_not_say_what_it_sold_ends_no_hold_and_takes_no_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, says: str
) -> None:
    """A read of the entry that lags: its own stop still works, or the entry is shown without it."""
    w = World(tmp_path, monkeypatch, others=LOTS)
    part_sold(w)
    _rest_goes(w, "raise")
    (raised,) = w.resting()
    t = w.restart()
    real, own = w.r.b.get, _own(w)
    lags: dict[str, Any] = {"status": "pending_cancel", "filled_qty": 0, "filled_avg_price": None}

    def get(broker_id: str, *, priority: bool = False) -> Any:
        o = real(broker_id, priority=priority)
        if o is None or broker_id != own.parent:
            return o
        if says == "no_leg":
            return replace(o, legs=())
        return replace(o, legs=tuple(replace(x, **lags) for x in o.legs))

    w.r.b.get = get  # type: ignore[method-assign,assignment]
    placed = len(w.r.b.placed)
    w.r.kill(3)
    w.polls(10)
    assert t.trade_id in w.r.oms.unread and t.stop_broker_id == raised.id and not t.stop_is_leg
    assert len(w.r.b.placed) == placed and [x.id for x in w.resting()] == [raised.id]
    w.r.b.get = real  # type: ignore[method-assign]
    w.market_takes_every_sell()
    w.polls(10)
    assert t.state == "closed" and w.sold() == LOTS and w.wrong == []


def test_fx11_a_part_its_own_stop_sold_without_a_price_does_not_keep_the_rest_from_its_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lots are told as sold, and that is all the hold after a restart waits for: its price may never come."""
    w = World(tmp_path, monkeypatch, others=LOTS)
    part_sold(w)
    _rest_goes(w, "raise")
    t = w.restart()
    real, own = w.r.b.get, _own(w)

    def get(broker_id: str, *, priority: bool = False) -> Any:
        o = real(broker_id, priority=priority)
        if o is None or broker_id != own.parent:
            return o
        return replace(o, legs=tuple(replace(x, filled_avg_price=None) for x in o.legs))

    w.r.b.get = get  # type: ignore[method-assign,assignment]
    w.r.kill(3)
    w.market_takes_every_sell()
    w.polls(10)
    assert t.state == "closed" and w.sold() == LOTS and w.wrong == []


def test_fx1_no_order_shown_late_is_cancelled_while_the_trade_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path, monkeypatch, others=LOTS)
    part_sold(w)
    _rest_goes(w, "raise")
    (raised,) = w.resting()
    t = w.restart()
    answers = _own_stop_unanswered(w)
    w.polls(2)
    req = w.r.outbox.legs[t.protect_cids[-1]].request
    cid = f"{t.trade_id}-x7"
    req = replace(req, client_order_id=cid, type="limit", stop_price=None, limit_price=Decimal("25.00"))
    shown = w.r.b.place(req)  # sent by the process before, and in no list until now
    w.wrong.clear()
    w.polls(5)
    assert {x.id for x in w.resting()} == {raised.id, shown.id} and t.trade_id in w.r.oms.unread
    answers()
    w.polls(3)
    assert [x.id for x in w.resting()] == [raised.id] and t.held == LOTS - FILLED and t.state == "open"


def test_fx1_it_is_booked_by_value_and_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = World(tmp_path, monkeypatch)
    part_sold(w)
    _rest_goes(w, "raise")
    for _ in range(3):
        t = w.restart()
        w.polls(3)
        assert t.sells == {_own(w).id: [str(FILLED), "18.99"]} and t.held == LOTS - FILLED
    text = (w.r.data / "journal" / "execution.jsonl").read_text(encoding="utf-8")
    rows = [x for x in map(json.loads, text.splitlines()) if x.get("broker_order_id") == _own(w).id]
    rows = [x for x in rows if "fill" in x["event"]]
    assert [(x["event"], x["qty_filled"]) for x in rows] == [("partial_fill", FILLED)]


def test_fx1_a_healthy_restart_asks_for_it_only_when_a_later_stop_took_its_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path, monkeypatch)
    w.r.arm()
    w.r.entered()

    def reads_of_a_restart() -> int:
        w.restart()
        before = w.r.b.calls.get("get", 0)
        w.polls(10)
        return w.r.b.calls.get("get", 0) - before

    orders = len(w.r.b.orders)
    assert reads_of_a_restart() == 0 and len(w.r.b.orders) == orders  # it is in the open orders that are read anyway
    assert w.raises_the_stop().status == "accepted"
    orders = len(w.r.b.orders)
    assert reads_of_a_restart() == 1 and len(w.r.b.orders) == orders and UNREAD not in w.r.pages


@pytest.mark.parametrize("restart", ["before_the_fill", "after_the_fill"])
def test_fx1_a_healthy_restart_around_a_partial_fill_pages_no_missing_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restart: str
) -> None:
    """H1: the rest of the entry is cancelled, and the stop made with it ends unfilled. It was never the trade's stop:
    the lots get one of their own, and nothing is missing."""
    w = World(tmp_path, monkeypatch)
    r = w.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent()
    assert r.submit(doc).status == "accepted"
    if restart == "before_the_fill":
        w.restart()
    r.b.fill(r.trade(doc).entry_cid, "20.00", qty=4)
    if restart == "after_the_fill":
        w.restart()
    w.polls(5)
    t = w.trade()
    assert t.state == "open" and t.held == 4 and not r.oms.unread and w.wrong == []
    assert [(x.qty, x.cid) for x in w.resting()] == [(4, t.stop_cid)] and not t.stop_is_leg
    assert "PROTECT_MISSING" not in r.pages and "PROTECT_MISSING" not in [n[1] for n in t.notes]


def test_fx1_a_healthy_restart_books_the_fills_of_the_stop_it_follows_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path, monkeypatch)
    w.r.arm()
    w.r.entered()
    (own,) = w.resting()
    w.r.b.fill(own.id, "18.99", qty=FILLED)
    t = w.restart()
    w.polls(3)
    assert t.held == LOTS - FILLED and t.stop_broker_id == own.id
    assert [n[1] for n in t.notes] == ["ENTRY_FILLED"]


def test_fx1_a_delivery_has_no_entry_of_ours_and_is_not_held_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stock of an exercised option was bought by no order of ours, so there is no stop made with one to ask for: a
    hold for it would never end, with no stop and no owner's close. (Kill 3 does not sell a delivery, restart or not;
    the owner, the session's end and a stop that cannot be rested do.)"""
    monkeypatch.setattr(os, "fsync", lambda fd: None)
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 16, 45, tzinfo=ET))
    r.b.nta = [{"type": "OPEXC", "symbol": OCC, "qty": "-1"}, {"type": "OPTRD", "symbol": SYM, "qty": "100"}]
    r.b.pos[SYM] = [100, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    (did,) = json.loads((r.data / "deliveries.json").read_text())
    r.clock.t = dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET)
    r.arm()
    r.quotes.set(SYM, "19.00", "19.02")
    polls(r, 1)
    (stop,) = r.b.resting_stops(SYM)
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.2"
    r.restart()
    reads: list[str] = []
    by_client_id = r.b.get_by_client_id

    def reads_of(client_order_id: str, *, priority: bool = False) -> Any:
        reads.append(client_order_id)
        return by_client_id(client_order_id, priority=priority)

    r.b.get_by_client_id = reads_of  # type: ignore[method-assign]
    polls(r, 1)
    t = _by(r, SYM)
    assert t.entry_cid == "" and t.held == 100 and not r.oms.unread and UNREAD not in r.pages
    assert r.b.resting_stops(SYM) == [stop]
    r.b._cancel_now(stop)
    polls(r, 2)
    assert [x.qty for x in r.b.resting_stops(SYM)] == [100] and r.b.resting_stops(SYM) != [stop]
    r.fill_sells_when_sleeping(SYM)
    r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": 100, "ts": "x"}]
    polls(r, 15)
    assert r.b.held_qty(SYM) == 0 and t.state == "closed" and "" not in reads


def test_fx1_an_option_trade_has_no_such_stop_and_nothing_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path, monkeypatch)
    r = w.r
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    w.polls(2)
    t = w.restart()
    read, asked = r.b.get, []

    def get(broker_order_id: str, **k: Any) -> Any:
        asked.append(broker_order_id)
        return read(broker_order_id, **k)

    r.b.get = get  # type: ignore[method-assign]
    w.polls(5)
    entry = r.outbox.legs[t.entry_cid].broker_id
    assert asked == [entry]  # once, for the time it filled: the first stop's minute counts from there
    assert t.state == "open" and t.held == t.qty and not r.oms.unread


# ---- the process ends at every write and every call ----------------------------------------------------------------------
def _story(w: World, story: str) -> None:
    """What happens to the trade. The process can end at every step from the first trouble on."""
    if story == "part_sold_then_raise":
        part_sold(w)
        w.raises_the_stop()
    elif story == "part_sold_then_exit":
        part_sold(w)
        w.exits(LOTS - FILLED)
    else:
        still_entering(w)
        w.raises_the_stop()
        w.polls(2)
        w.r.b.fill(w.resting()[0].id, "19.49", qty=2)
        w.polls(1)
        w.raises_the_stop(19.6)
    w.polls(2)


STORIES = ["part_sold_then_raise", "part_sold_then_exit", "entering_then_raises"]


@STRICT_AND_LAX
@pytest.mark.parametrize(
    ("full", "others"),
    [({"file", "journal"}, 0), ({"file", "journal"}, LOTS), ({"file"}, LOTS), (set(), LOTS)],
    ids=["both_full-no_other_lots", "both_full-other_lots", "file_full-other_lots", "healthy-other_lots"],
)
@pytest.mark.parametrize("story", STORIES)
def test_fx_a_process_that_ends_at_any_step_sells_no_lot_twice_and_leaves_none_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, story: str, full: set[str], others: int, lax: bool
) -> None:
    """After each crash the disk has room and a new process starts. Then the price falls through every stop that rests
    (every other time), and kill 3 closes what is left: ten bought, ten sold, whatever the step, and never more on sale
    than is held."""
    bad: list[tuple[int, str]] = []
    for at in itertools.count(1):
        with pytest.MonkeyPatch.context() as mp:
            w = World(tmp_path / str(at), mp, lax=lax, others=others)
            w.fills_up, w.counting, w.dies_at = full, False, at
            died = False
            try:
                _story(w, story)
            except ProcessDied:
                died = True
            t = w.restart()
            w.polls(4)
            on_sale = sum(o.qty - o.filled for o in w.resting())
            if t.held != w.bought() - w.sold() or on_sale != t.held:
                bad.append((at, f"held {t.held} of {w.bought() - w.sold()}, on sale {on_sale}"))
            if at % 2:
                for o in w.resting():
                    w.r.b.fill(o.id, "18.00")
            w.market_takes_every_sell()
            w.r.kill(3)
            for _ in range(12):
                if t.state != "closed":
                    w.polls(1)
            if (t.state, w.bought(), w.sold(), w.wrong) != ("closed", LOTS, LOTS, []):
                bad.append((at, f"{t.state}, bought {w.bought()}, sold {w.sold()}, {w.wrong[:2]}"))
        if not died:
            break
    assert at > 10 and bad == []
