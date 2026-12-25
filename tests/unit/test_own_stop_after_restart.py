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

import itertools
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.fake_broker import FakeBroker, Rec
from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.trades import Trade, TradeStore
from quantdesk_execution.types import OrderRequest
from unit.test_exit_saves_unwritten import LOTS, SYM, ProcessDied, polls

UNREAD = "ORDER_LIST_UNREADABLE"
LEASE_RUNS_OUT_S = 120.0
FILLED = 3  # what the entry's own stop fills before it is cancelled


class World:
    """A rig whose disk can be full (the trade files, the journal) and whose process can end at any write or any
    write to the broker; and what the trade's own orders did there."""

    def __init__(self, tmp: Path, mp: pytest.MonkeyPatch, *, lax: bool = False, others: int = 0) -> None:
        self.full: set[str] = set()  # of "file", "journal"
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

        def cancels(broker_id: str, *, protective: bool = True) -> None:
            self.step()
            cancel(broker_id, protective=protective)
            self.step()

        mp.setattr(TradeStore, "save", saves)
        mp.setattr(ledger, "append", appends)
        self.r.b.place = places  # type: ignore[method-assign]
        self.r.b.cancel = cancels  # type: ignore[method-assign]
        self.r.clock.on_sleep.append(self.look)

    def step(self) -> None:
        self.steps += 1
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
    w.full = {"file", "journal"}
    w.r.b.fill(w.r.b.resting_stops(SYM)[0].id, "18.99", qty=FILLED)
    w.polls(1)
    return t


def still_entering(w: World, *, journal_too: bool = True) -> None:
    """The entry is sent; the disk is full from here on; it fills and its own stop is live: the file says `entering`."""
    w.r.arm()
    w.r.quotes.set(SYM, "19.99", "20.01")
    doc = w.r.intent(qty=LOTS)
    assert w.r.submit(doc).status == "accepted"
    w.full = {"file", "journal"} if journal_too else {"file"}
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
    still_entering(w, journal_too=journal_too)
    assert w.raises_the_stop().status == "accepted"
    (raised,) = w.r.b.resting_stops(SYM)
    t = w.restart()
    assert t.state == "entering"
    w.polls(5)
    assert [x.id for x in w.resting()] == [raised.id] and t.stop_broker_id == raised.id and t.held == LOTS
    assert not t.stop_is_leg and "PROTECT_MISSING" not in w.r.pages
    w.market_takes_every_sell()
    w.r.kill(3)
    w.polls(10)
    assert t.state == "closed" and w.sold() == LOTS and w.wrong == []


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
    assert w.wrong == []
