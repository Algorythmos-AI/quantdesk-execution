"""FX-3 and FX-4: the broker's order list is late, or cannot be read for a long time.

FX-3. An order an earlier process sent and could write down nowhere is looked for once, in the broker's own list
(`test_orders_given_back.py`). A list that does not show it yet leaves it unknown: its lots get a stop beside it, and
with other free lots of the symbol, or a broker that does not hold the lots of a working sell back, they can be sold
twice. So every poll's open orders are looked at too: a sell or a stop there that carries an active trade's own client
order id, for its contract, and that the outbox lacks is given back to the trade. The stop that rests stays; what was
found late beside it is cancelled. An order of this process whose answer is still out is in the outbox before it is
sent, so it is never taken for a lost one.

FX-4. While the list cannot be read the trades of the process before are held, and lots without a stop get none. That
hold is bounded: after the window an order the broker never showed has (120 s), two fresh views in a row that show
every lot held and free and no sell working on it end it. Without that evidence the hold goes on, and a trade with no
stop resting is paged.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.fake_broker import Rec
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.oms.manager import OMS, OmsConfig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import BrokerOrder, OrderRequest
from unit.test_budget_floor import _metered
from unit.test_exit_saves_unwritten import LOTS, SYM, exit_doc, opened, polls, sells
from unit.test_exits_under_faults import Disk
from unit.test_orders_given_back import (
    LEASE_RUNS_OUT_S,
    UNREAD,
    _full_disk_exit,
    _list_fails,
    _more_lots,
    _no_space,
    _restarted,
)

FOUND = "ORDER_FOUND_AT_BROKER"


def _notes(t: Trade, code: str) -> list[list[Any]]:
    return [n[1:] for n in t.notes if n[1] == code]


def _trade_sold(r: Rig) -> int:
    """What the trade's own orders sold (not the other lots)."""
    return sum(o.filled for o in r.b.orders.values() if o.side == "sell")


def _on_sale(r: Rig) -> list[Rec]:
    return [o for o in r.b.working(SYM) if o.status != "held"]


def _hidden_sell(
    tmp: Path, mp: pytest.MonkeyPatch, *, lax: bool, others: int, qty: int = LOTS
) -> tuple[Rig, Trade, Rec]:
    """A sell of `qty` of the ten lots that no record has works at the broker, and no list shows it. The next process has read
    the list and put a stop beside it, where the broker takes one."""
    r, _, disk = opened(tmp, mp)
    r.b.holds_lots_back = not lax
    _full_disk_exit(r, disk, qty)
    (sell,) = [x for x in r.b.working(SYM) if x.type == "limit"]
    sell.hidden, sell.lag = True, 10**6
    if others:
        _more_lots(r, others)
    t = _restarted(r, disk)
    polls(r, 3)
    assert t.exit_cids == [] and not r.oms.unread
    return r, t, sell


def _shown(o: Rec) -> None:
    o.hidden, o.lag = False, 0


def _restarted_again(r: Rig) -> Trade:
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.3"
    r.restart()
    (t,) = r.oms.trades.values()
    return t


def _restart_production(r: Rig) -> None:
    """A new process with the waits and the reads of production."""
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.2"
    r.restart()
    r.oms.s.confirm_polls, r.oms.cfg = 20, OmsConfig()


STUCK = "stuck cancel of a stop, close-in-turn part 3"  # both: tests/unit/test_joined_lost.py, CLOSED_LATE

BROKERS = pytest.mark.parametrize(
    ("lax", "others"), [(True, 0), (False, LOTS), (True, LOTS)], ids=["lax", "other_lots", "lax-other_lots"]
)


@BROKERS
@pytest.mark.parametrize("filled", [0, 4], ids=["unfilled", "part_filled"])
def test_fx3_a_sell_the_open_orders_show_later_is_the_trade_s_and_no_lot_is_sold_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filled: int, lax: bool, others: int
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=lax, others=others)
    (stop,) = r.b.resting_stops(SYM)  # beside the sell: the limit that stays while nothing shows it
    if filled:
        r.b.fill(sell.id, "19.98", qty=filled)
    _shown(sell)
    polls(r, 1)
    assert _notes(t, FOUND) == [[FOUND, "exit", sell.cid]] and t.exit_cids == [sell.cid]
    assert r.b.orders[sell.id].status == "canceled" and t.held == LOTS - filled
    polls(r, 2)
    assert [(x.type, x.qty) for x in _on_sale(r)] == [("stop", LOTS - filled)]
    assert filled or r.b.resting_stops(SYM)[0].id == stop.id  # the stop that rests is not touched for it
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 10)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


def test_fx3_with_no_other_lots_the_sell_shown_later_is_followed_and_the_stop_goes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The broker refuses every stop beside it. Once it is shown it ends in its time and the lots are the trade's."""
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=0)
    assert r.b.resting_stops(SYM) == []
    _shown(sell)
    polls(r, 1)
    assert t.exit_cids == [sell.cid] and r.b.orders[sell.id].status == "canceled"
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 40)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


def test_fx3_stops_refused_for_the_lots_of_a_sell_shown_later_use_up_no_try(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The broker refused every stop because that sell held the lots, and protection was given up. Once the sell is
    known and has ended the lots are free: a stop rests again, and they are not left to one try a minute."""
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=0)
    polls(r, 3)
    assert t.protect_given_up and r.b.resting_stops(SYM) == []
    _shown(sell)
    polls(r, 3)
    assert sell.status == "canceled" and [x.qty for x in r.b.resting_stops(SYM)] == [LOTS] and not t.protect_given_up
    for x in r.b.resting_stops(SYM):  # and from here on the tries count as ever
        x.status = "canceled"
    r.b.refuse_all_sells = True
    polls(r, 6)
    assert t.protect_given_up


def test_fx3_stops_refused_for_another_reason_leave_protection_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sell shown later explains only a refusal for lots that are not free (403), and no other."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (sell,) = [x for x in r.b.working(SYM) if x.type == "limit"]
    sell.hidden, sell.lag = True, 10**6
    t = _restarted(r, disk)

    def refuses(req: OrderRequest) -> None:
        if req.type == "stop":
            raise BrokerRejected(422, "refused")

    r.b.on_place.append(refuses)
    polls(r, 6)
    assert t.protect_given_up
    _shown(sell)
    polls(r, 1)
    assert t.exit_cids == [sell.cid] and t.protect_given_up


def test_fx3_a_sell_that_fills_while_its_cancel_is_out_takes_the_stop_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    r.b.slow_cancel = True
    _shown(sell)
    polls(r, 2)
    assert len(r.b.resting_stops(SYM)) == 1 and r.b.orders[sell.id].status == "new"  # asked, and not landed
    r.b.fill(sell.id, "19.98")
    r.b.slow_cancel = False
    polls(r, 3)
    assert t.state == "closed" and t.held == 0 and _trade_sold(r) == LOTS and _on_sale(r) == []


@pytest.mark.parametrize("found_by", ["open_orders", "next_start"])
def test_fx3_a_sell_whose_id_the_next_exit_was_refused_for_is_found_all_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, found_by: str
) -> None:
    """An exit asked before the hidden sell is shown takes its number: the broker refuses the id. The refused leg is in
    the outbox under that id, and is not the order the broker has."""
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    r.submit(exit_doc(r, 19.97))
    assert r.outbox.legs[sell.cid].state is S.REFUSED and "DUPLICATE_TERMS_DIFFER" in r.pages
    _shown(sell)
    if found_by == "next_start":
        t = _restarted_again(r)
    polls(r, 2)
    assert len(_notes(t, FOUND)) == 1 and t.exit_cids == [sell.cid]
    assert sell.cid in t.relinked  # followed as the order there is, not as the one that was refused
    assert r.b.orders[sell.id].status == "canceled" and [x.type for x in _on_sale(r)] == ["stop"]
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 10)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


def _settles(r: Rig, mp: pytest.MonkeyPatch, old: Rec) -> list[tuple[list[str], bool]]:
    """Right after each `adopt_shown`: which stops rest, and whether the end of `old` is on record. A later step of the
    same poll ends a stop too many as well (`_part_stops`): it is not what these tests rest on."""
    settle = OMS.adopt_shown
    seen: list[tuple[list[str], bool]] = []

    def settles(self: OMS, open_orders: list[BrokerOrder]) -> None:
        settle(self, open_orders)
        seen.append(([x.id for x in r.b.resting_stops(SYM)], self.s.ob.legs[old.cid].terminal))

    mp.setattr(OMS, "adopt_shown", settles)
    return seen


def _hidden_stop(tmp: Path, mp: pytest.MonkeyPatch) -> tuple[Rig, Trade, Rec, Rec]:
    """The exit's sell was refused and the stop went back, all on a full disk; no list shows that stop, and with other
    lots free the next process rests one of its own."""
    r, _, disk = opened(tmp, mp)
    _full_disk_exit(r, disk, dies_at="")
    (old,) = r.b.resting_stops(SYM)
    old.hidden, old.lag = True, 10**6
    _more_lots(r)
    t = _restarted(r, disk)
    polls(r, 3)
    # the id of the hidden one is taken: the broker refuses it, and the next is used
    (new,) = [x for x in r.b.resting_stops(SYM) if x.id != old.id]
    assert t.stop_broker_id == new.id
    return r, t, old, new


def test_fx3_an_older_stop_shown_later_never_takes_the_place_of_the_one_that_rests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    _shown(old)
    seen = _settles(r, monkeypatch, old)
    polls(r, 1)
    assert seen == [([new.id], True)]
    assert t.stop_broker_id == new.id and [x.id for x in r.b.resting_stops(SYM)] == [new.id]
    assert "PROTECT_MISSING_T1" not in r.pages[-3:]
    assert r.outbox.legs[old.cid].terminal  # confirmed in the same poll, and what it had filled is booked
    r.fill_sells_when_sleeping(SYM)
    assert r.submit(exit_doc(r)).status == "accepted"
    polls(r, 2)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


@pytest.mark.parametrize("newer", ["rests", "ended"])
def test_fx3_an_older_stop_the_next_start_finds_never_rests_on_beside_the_trade_s_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newer: str
) -> None:
    """With other lots in the account nothing else sees a stop too many."""
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    if newer == "ended":
        new.status = "canceled"  # not by us, while no process ran
    _shown(old)
    seen = _settles(r, monkeypatch, old)
    t = _restarted_again(r)
    polls(r, 3)
    assert seen[0] == (([new.id], True) if newer == "rests" else ([old.id], False))
    (stop,) = r.b.resting_stops(SYM)
    assert t.stop_broker_id == stop.id and stop.qty == t.held == LOTS and _on_sale(r) == [stop]


@BROKERS
@pytest.mark.parametrize("then", ["unfilled", "fills"])
def test_fx3_a_sell_the_next_start_finds_beside_a_stop_never_sells_its_lots_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lax: bool, others: int, then: str
) -> None:
    r, _, sell = _hidden_sell(tmp_path, monkeypatch, lax=lax, others=others)
    assert "stop" in [x.type for x in _on_sale(r)]
    _shown(sell)
    t = _restarted_again(r)
    if then == "fills":
        r.b.fill(sell.id, "19.98")
    polls(r, 3)
    assert _trade_sold(r) == (LOTS if then == "fills" else 0)
    assert sum(x.qty - x.filled for x in _on_sale(r)) == t.held == LOTS - _trade_sold(r)


def test_fx3_a_partial_sell_and_the_stop_of_the_other_lots_are_both_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four are on sale and the stop is for the six that stay: nothing to cancel for the stop's sake."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, 4)
    _restarted(r, disk)
    settle, cancel, cancelled, after = r.oms.adopt_shown, r.b.cancel, [], []

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        cancelled.append(broker_order_id)
        cancel(broker_order_id, protective=protective)

    def settles(open_orders: list[BrokerOrder]) -> None:
        settle(open_orders)
        after.append((list(cancelled), sorted((x.type, x.qty) for x in _on_sale(r))))

    r.b.cancel = cancels  # type: ignore[method-assign]
    r.oms.adopt_shown = settles  # type: ignore[method-assign]
    polls(r, 1)
    (t,) = r.oms.trades.values()
    assert after == [([], [("limit", 4), ("stop", LOTS - 4)])] and len(t.exit_cids) == 1


def test_fx3_a_partial_sell_shown_when_the_stop_has_just_filled_does_not_work_on_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop is for all ten and four of them are sold, which nobody has booked: six are left, under the stop."""
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=True, others=LOTS, qty=4)
    (stop,) = r.b.resting_stops(SYM)
    assert stop.qty == t.held == LOTS
    r.b.fill(stop.id, "19.50", qty=4)
    _shown(sell)
    settle, after = r.oms.adopt_shown, []

    def settles(open_orders: list[BrokerOrder]) -> None:
        settle(open_orders)
        after.append(sum(x.qty - x.filled for x in _on_sale(r)))

    r.oms.adopt_shown = settles  # type: ignore[method-assign]
    polls(r, 1)
    assert after == [LOTS - _trade_sold(r)] == [6]


def _loses_a_cancel(r: Rig, o: Rec) -> None:
    """The broker answers the first cancel of `o` and never carries it out."""
    cancel, lost = r.b.cancel, [o.id]

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id in lost:
            lost.remove(broker_order_id)
            return
        cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels  # type: ignore[method-assign]


def _loses_cancels(r: Rig, o: Rec) -> list[str]:
    """The broker answers every cancel of `o` and carries none out, until the returned list is cleared."""
    cancel, lost = r.b.cancel, [o.id]

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id not in lost:
            cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels  # type: ignore[method-assign]
    return lost


def test_fx3_a_cancel_of_a_stop_shown_late_that_never_landed_is_asked_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With other lots in the account no other rule sees a stop too many."""
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    lost = _loses_cancels(r, old)
    _shown(old)
    polls(r, 5)
    assert old.status == "new"
    lost.clear()
    polls(r, 100)  # past the time after which a cancel of a stop counts as lost
    assert old.status == "canceled" and t.stop_broker_id == new.id
    assert [x.id for x in r.b.resting_stops(SYM)] == [new.id]


def _reads_of(r: Rig, o: Rec) -> list[str]:
    """From here on, the single reads of the order `o`."""
    get, reads = r.b.get, []

    def gets(broker_order_id: str, **kw: Any) -> BrokerOrder | None:
        if broker_order_id == o.id:
            reads.append(broker_order_id)
        return get(broker_order_id, **kw)

    r.b.get = gets  # type: ignore[method-assign]
    return reads


def test_fx8_a_stuck_cancel_of_a_stop_shown_late_is_confirmed_once_and_then_followed_by_the_open_orders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    r.b.slow_cancel = True
    reads = _reads_of(r, old)
    _shown(old)
    polls(r, 1)
    assert 1 <= len(reads) <= r.oms.s.confirm_polls and not r.outbox.legs[old.cid].terminal
    reads.clear()
    polls(r, 30)
    assert reads == []  # the open orders of every poll show it
    r.b.slow_cancel = False
    r.b.settle()
    polls(r, 2)
    assert len(reads) == 1 and r.outbox.legs[old.cid].terminal  # it has left them: read once, and it has ended
    assert t.stop_broker_id == new.id and _on_sale(r) == [new]


def test_fx8_a_late_stop_that_left_the_open_orders_is_read_with_a_protective_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """How it ended, and what it sold, is not left to the routine calls of a minute that may be used up."""
    r, _, old, _ = _hidden_stop(tmp_path, monkeypatch)
    r.b.slow_cancel = True
    _shown(old)
    polls(r, 2)
    get, reads = r.b.get, []

    def gets(broker_order_id: str, *, priority: bool = False) -> BrokerOrder | None:
        if broker_order_id == old.id:
            reads.append("priority" if priority else "routine")
        return get(broker_order_id, priority=priority)

    r.b.get = gets  # type: ignore[method-assign]
    r.b.slow_cancel = False
    r.b.settle()
    polls(r, 2)
    assert reads == ["priority"] and r.outbox.legs[old.cid].terminal


def test_fx8_a_sell_shown_late_whose_cancel_is_stuck_is_waited_for_once_a_poll_and_its_fills_are_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=True, others=LOTS)
    r.b.slow_cancel = True
    _shown(sell)
    polls(r, 2)
    reads = _reads_of(r, sell)
    r.b.fill(sell.id, "19.98", qty=4)
    polls(r, 1)
    # the trade's working sell is followed as any other (`_resume_exit`), and nothing is read on top of that
    assert t.held == 6 and len(reads) <= 1 + r.oms.s.confirm_polls
    r.b.fill(sell.id, "19.98")
    r.b.slow_cancel = False
    polls(r, 3)
    assert t.state == "closed" and _on_sale(r) == [] and _trade_sold(r) == LOTS


def test_fx8_a_late_order_whose_cancel_the_broker_refuses_is_not_read_over_and_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No cancel is on its way, so there is nothing to wait for: it is asked again by the next poll."""
    r, _, old, new = _hidden_stop(tmp_path, monkeypatch)
    cancel = r.b.cancel
    refused: list[str] = []

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id == old.id and len(refused) < 10:
            refused.append(broker_order_id)
            raise BrokerRejected(429, "too many requests")
        cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels  # type: ignore[method-assign]
    reads = _reads_of(r, old)
    _shown(old)
    polls(r, 10)
    assert len(refused) == 10 and reads == []
    polls(r, 2)
    assert _on_sale(r) == [new] and r.outbox.legs[old.cid].terminal


def test_fx8_a_cancel_the_broker_refused_for_longer_than_30_s_is_still_asked_and_ends_the_late_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    cancel, start = r.b.cancel, r.clock()
    refused: list[dt.datetime] = []

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id == old.id and (r.clock() - start).total_seconds() <= 80:
            refused.append(r.clock())
            raise BrokerRejected(429, "too many requests")
        cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels  # type: ignore[method-assign]
    _shown(old)
    polls(r, 40)
    assert (refused[-1] - refused[0]).total_seconds() > 30 and {x.id for x in _on_sale(r)} == {old.id, new.id}
    polls(r, 16)
    assert _on_sale(r) == [new] and r.outbox.legs[old.cid].terminal and t.stop_broker_id == new.id


def test_fx8_a_cancel_asked_again_and_refused_then_is_not_read_over_and_over_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first cancel was taken and never landed; from the time it counts as lost on the broker refuses another."""
    r, _, old, _ = _hidden_stop(tmp_path, monkeypatch)
    _loses_a_cancel(r, old)
    _shown(old)
    polls(r, 1)
    cancel = r.b.cancel
    refused: list[str] = []

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id == old.id:
            refused.append(broker_order_id)
            raise BrokerRejected(429, "too many requests")
        cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels  # type: ignore[method-assign]
    reads = _reads_of(r, old)
    polls(r, 110)
    assert refused and reads == []


@pytest.mark.parametrize("need", ["stop", "kill3"])
def test_fx8_a_stuck_cancel_of_a_late_stop_leaves_the_calls_another_trade_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, need: str
) -> None:
    """The budget and the twenty reads of production. The other trade has its stop again, or is closed, in seconds."""
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    r.entered()
    r.entered(symbol="DEF", qty=LOTS)
    disk = Disk(monkeypatch, r)
    _full_disk_exit(r, disk, dies_at="")
    (old,) = r.b.resting_stops(SYM)
    old.hidden, old.lag = True, 10**6
    _more_lots(r)
    disk.full = None
    _restart_production(r)
    polls(r, 5)
    cancel = r.b.cancel

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        r.b.slow_cancel = broker_order_id == old.id
        cancel(broker_order_id, protective=protective)
        r.b.slow_cancel = False

    r.b.cancel = cancels  # type: ignore[method-assign]
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    _shown(old)
    polls(r, 45)
    assert old.id in r.b.pending_cancel
    (other,) = [x for x in r.oms.trades.values() if x.symbol == "DEF"]
    r.fill_sells_when_sleeping("DEF")
    asked = r.clock()
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.kill(3)
    while not (r.b.resting_stops("DEF") if need == "stop" else other.state == "closed"):
        polls(r, 1)
        # 2 s and 12 s when no cancel is stuck: a stop of the next poll, and two trades closed one after the other
        assert (r.clock() - asked).total_seconds() <= {"stop": 4, "kill3": 15}[need]


@pytest.mark.parametrize(
    ("case", "need"),
    [(x, "stop") for x in ("being_cancelled", "refused_the_second_time", "refused_every_time")]
    + [
        pytest.param(x, "kill3", marks=pytest.mark.xfail(strict=True, raises=AssertionError, reason=STUCK))
        for x in ("being_cancelled", "refused_the_second_time")
    ]
    + [("refused_every_time", "kill3")],
)
def test_fx8_a_cancel_of_a_late_stop_that_is_refused_for_minutes_leaves_the_calls_another_trade_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, need: str
) -> None:
    """As the adapter answers: a cancel of an order whose cancel is on its way already (422) returns like one that was
    taken, and one the broker refuses (429) raises, and may do so for as long. Asked at every poll it takes the calls
    the other trade's stop and close need."""
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    r.entered()
    r.entered(symbol="DEF", qty=LOTS)
    disk = Disk(monkeypatch, r)
    _full_disk_exit(r, disk, dies_at="")
    (old,) = r.b.resting_stops(SYM)
    old.hidden, old.lag = True, 10**6
    _more_lots(r)
    disk.full = None
    _restart_production(r)
    polls(r, 5)
    cancel, asked = r.b.cancel, list[dt.datetime]()

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id != old.id:
            cancel(broker_order_id, protective=protective)
            return
        asked.append(r.clock())
        if case == "being_cancelled":
            old.status = "pending_cancel"
        elif case == "refused_every_time" or len(asked) > 1:
            raise RateLimited("cancel")

    r.b.cancel = cancels  # type: ignore[method-assign]
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    _shown(old)
    polls(r, 200)
    (other,) = [x for x in r.oms.trades.values() if x.symbol == "DEF"]
    r.fill_sells_when_sleeping("DEF")
    start = r.clock()
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.kill(3)
    while not (r.b.resting_stops("DEF") if need == "stop" else other.state == "closed"):
        polls(r, 1)
        assert (r.clock() - start).total_seconds() <= {"stop": 4, "kill3": 15}[need]
    # Joined: kill 3 closes the first trade too, and that close ends every stop of it (LO-1), so it asks for the late
    # one's cancel itself: one ask more. In this part alone it knows only the trade's own stop.
    own_close = need == "kill3" and case == "refused_every_time"
    assert len([x for x in asked if (start - x).total_seconds() < 60]) <= 2 + own_close
    assert len(asked) > 1 or case == "being_cancelled"


def test_fx8_a_late_stop_is_asked_to_end_again_when_the_broker_shows_it_resting_after_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the open orders show it as being cancelled its cancel is on its way, and no other is asked. Seen resting
    again it was dropped, and is asked again after the time of any lost cancel."""
    r, _, old, new = _hidden_stop(tmp_path, monkeypatch)
    cancel, asked = r.b.cancel, list[str]()

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id == old.id:
            asked.append(old.status)
            if len(asked) == 1:
                old.status = "pending_cancel"
                return
        cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels  # type: ignore[method-assign]
    _shown(old)
    polls(r, 150)
    assert asked == ["new"] and old.status == "pending_cancel"
    old.status = "new"
    assert _until(r, lambda: old.status == "canceled") <= 190
    assert asked == ["new", "new"] and _on_sale(r) == [new]


def test_fx3_a_stop_shown_late_takes_over_when_the_one_beside_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    _loses_cancels(r, old)
    _shown(old)
    polls(r, 2)
    assert old.status == "new" and t.stop_broker_id == new.id
    new.status = "canceled"  # not by us
    r.b.pos[SYM][0] -= LOTS  # and the other lots are gone: the broker takes no stop beside the one that rests
    polls(r, 10)
    assert t.stop_broker_id == old.id and not t.protect_given_up
    assert [x.id for x in r.b.resting_stops(SYM)] == [old.id]


@pytest.mark.parametrize("journal", ["written", "full"])
def test_fx3_an_order_of_this_process_whose_answer_is_still_out_is_never_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal: str
) -> None:
    """The open orders show the order before its own answer is in. The outbox had it before it was sent, whatever the
    disk took, so there is nothing to give back."""
    r, t, _ = opened(tmp_path, monkeypatch)
    place, seen = r.b.place, []

    def places(req: OrderRequest) -> Any:
        o = place(req)
        view = r.b.open_orders()
        assert req.client_order_id in [x.client_order_id for x in view]
        legs, named = dict(r.outbox.legs), (list(t.exit_cids), list(t.protect_cids), t.stop_cid)
        r.oms.adopt_shown(view)
        assert r.outbox.legs == legs and named == (list(t.exit_cids), list(t.protect_cids), t.stop_cid)
        seen.append(req.type)
        return o

    r.b.place = places  # type: ignore[method-assign]
    if journal == "full":
        monkeypatch.setattr(ledger, "append", _no_space)
    r.submit(r.intent("exit", qty=4, limit=19.98, stop=None))  # the rest's stop, the sell, and the stop that goes back
    polls(r, 3)
    assert seen[:2] == ["stop", "limit"] and _notes(t, FOUND) == []
    assert [(x.type, x.qty) for x in _on_sale(r)] == [("stop", LOTS)] and len(sells(r)) == 1


def test_fx3_a_send_that_timed_out_is_settled_by_its_own_leg_and_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, _ = opened(tmp_path, monkeypatch)
    r.b.lookup_lag = 50  # no lookup by id finds it; the open orders do

    def times_out(req: OrderRequest) -> None:
        if req.type == "limit":
            r.b.fail_next_place = "lost_response"

    r.b.on_place.append(times_out)
    r.submit(exit_doc(r))
    legs = set(r.outbox.legs)
    polls(r, 1)
    assert set(r.outbox.legs) == legs and _notes(t, FOUND) == [] and len(sells(r)) == 1


def test_fx3_an_order_shown_while_another_process_has_the_lease_is_not_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    _shown(sell)
    r.lease_store.rows["live-main"] = ["execution.other", 99, r.clock() + dt.timedelta(seconds=60)]
    polls(r, 5)
    assert _notes(t, FOUND) == [] and r.b.orders[sell.id].status == "new"
    r.clock.sleep(60)
    polls(r, 2)
    assert len(_notes(t, FOUND)) == 1 and r.b.orders[sell.id].status == "canceled"


@pytest.mark.parametrize("wrong", ["contract", "side", "id", "entry"])
def test_fx3_an_order_shown_that_is_not_the_trade_s_by_id_contract_and_side_is_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: str
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    _shown(sell)
    if wrong == "contract":
        sell.symbol = "XYZ"
    elif wrong == "side":
        sell.side = "buy"
    elif wrong == "entry":  # a buy is never given back: it is cancelled as an entry nobody knows
        sell.side, sell.cid = "buy", f"{t.trade_id}-e1"
    else:
        sell.cid = "somebody-else-1"
    polls(r, 2)
    assert _notes(t, FOUND) == [] and t.exit_cids == [] and sell.cid not in r.outbox.legs


def test_fx3_an_order_that_cannot_be_given_back_does_not_stop_the_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    _shown(sell)
    adopt = r.outbox.adopt

    def fails(*a: Any, **k: Any) -> Any:
        raise ValueError("not understood")

    r.outbox.adopt = fails  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(SYM, "market")
    polls(r, 2)
    assert r.gw.last_view == r.clock() and len(r.b.resting_stops(SYM)) == 1 and _notes(t, FOUND) == []
    r.outbox.adopt = adopt  # type: ignore[method-assign]
    polls(r, 1)
    assert len(_notes(t, FOUND)) == 1


# ---- FX-4: a list that cannot be read does not leave lots without a stop for good --------------------------------------
WINDOW_S = 120.0
NO_STOP = "NO_STOP_ORDER_UNKNOWN"


def _bare(tmp: Path, mp: pytest.MonkeyPatch, *, others: int = 0) -> tuple[Rig, Trade, Rec, Callable[[], None]]:
    """The process ended with its exit's sell out and the stop cancelled, and nothing on the disk; the sell has ended
    since, unfilled. The next process cannot read the order list: it knows no order of these lots."""
    r, _, disk = opened(tmp, mp)
    _full_disk_exit(r, disk)
    (sell,) = r.b.working(SYM)
    sell.status = "canceled"
    if others:
        _more_lots(r, others)
    t = _restarted(r, disk)
    return r, t, sell, _list_fails(r)


def _until(r: Rig, done: Callable[[], bool], limit_s: float = 900.0) -> float:
    """Seconds of polls until `done`."""
    start = r.clock()
    while not done() and (r.clock() - start).total_seconds() < limit_s:
        polls(r, 1)
    return (r.clock() - start).total_seconds()


def test_fx4_the_stop_rests_again_once_the_window_has_passed_and_two_views_show_the_lots_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, _, answers = _bare(tmp_path, monkeypatch)
    took = _until(r, lambda: bool(r.b.resting_stops(SYM)))
    assert WINDOW_S <= took <= WINDOW_S + 6
    assert [x.qty for x in r.b.resting_stops(SYM)] == [LOTS] and not r.oms.unread and NO_STOP not in r.pages
    assert len(_notes(t, "ORDER_LIST_UNREAD_SETTLED")) == 1 and r.pages.count(UNREAD) == 1
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 5)  # the list still cannot be read
    assert t.state == "closed" and _trade_sold(r) == LOTS
    answers()


def test_fx4_the_window_alone_is_not_enough_the_list_must_have_been_asked_for_three_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, _, _ = _bare(tmp_path, monkeypatch)
    polls(r, 1)
    r.clock.sleep(WINDOW_S)  # a process that stood still
    r.beat()
    polls(r, 2)
    assert t.trade_id in r.oms.unread and r.b.resting_stops(SYM) == []
    polls(r, 3)
    assert not r.oms.unread and len(r.b.resting_stops(SYM)) == 1


def test_fx4_an_option_s_lots_are_not_left_without_a_stop_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its entry filled while no process ran: there is no stop yet, and nobody knows that."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    assert r.submit(doc).status == "accepted"
    cid = r.trade(doc).entry_cid
    r.b.fill(cid, "2.00")
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.2"
    r.restart()
    _list_fails(r)
    took = _until(r, lambda: bool(r.b.resting_stops(OCC)))
    assert WINDOW_S <= took <= WINDOW_S + 6 and NO_STOP not in r.pages


def test_fx4_a_sell_the_views_show_by_the_lots_it_holds_keeps_the_trade_held_and_is_paged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell, answers = _bare(tmp_path, monkeypatch)
    sell.status, sell.hidden = "new", True  # it works after all, and no list shows it: its lots are not free
    placed = len(r.b.placed)
    r.kill(3)
    polls(r, 300)
    assert len(r.b.placed) == placed and t.trade_id in r.oms.unread and r.pages.count(NO_STOP) == 1
    _shown(sell)
    r.b.fill(sell.id, "19.98")
    answers()
    polls(r, 2)
    assert t.state == "closed" and _trade_sold(r) == LOTS


def test_fx4_a_view_that_fails_between_two_that_agree_starts_the_count_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, _, _ = _bare(tmp_path, monkeypatch)
    for i in range(100):
        r.b.fail_reads = i % 2  # every other view is not read: no two in a row
        polls(r, 1)
    assert r.b.resting_stops(SYM) == [] and t.trade_id in r.oms.unread and r.pages.count(NO_STOP) == 1
    polls(r, 2)
    assert len(r.b.resting_stops(SYM)) == 1


def test_fx4_a_trade_whose_stop_rests_is_neither_released_nor_paged_as_bare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    (stop,) = r.b.resting_stops(SYM)
    t = _restarted(r, disk)
    _list_fails(r)
    polls(r, 300)
    assert [x.id for x in r.b.resting_stops(SYM)] == [stop.id] and t.trade_id in r.oms.unread
    assert NO_STOP not in r.pages and r.pages.count(UNREAD) == 1


def test_fx4_the_list_is_still_asked_for_and_what_it_shows_later_is_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With other lots free the two views cannot tell the trade's lots from them: the sell had filled. The hold ends,
    a stop rests, and the first list that is read closes the trade and takes the stop away."""
    r, t, sell, answers = _bare(tmp_path, monkeypatch, others=LOTS)
    sell.status = "new"
    r.b.fill(sell.id, "19.98")
    _until(r, lambda: bool(r.b.resting_stops(SYM)))
    assert t.held == LOTS and not r.oms.unread
    polls(r, 5)
    answers()
    polls(r, 2)
    assert t.state == "closed" and t.held == 0 and _notes(t, FOUND) == [[FOUND, "exit", sell.cid]]
    assert _on_sale(r) == [] and _trade_sold(r) == LOTS


@pytest.mark.parametrize("list_read", [False, True], ids=["list_unread", "list_read"])
def test_fx4_the_views_never_stand_in_for_what_the_entry_s_own_stop_filled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, list_read: bool
) -> None:
    """Three of the ten were sold by the entry's own stop, and other lots hide it. While the broker does not answer for
    that stop the trade stays held, and is paged; once it does, the hold for the list ends as above, for seven."""
    r, _, disk = opened(tmp_path, monkeypatch)
    own = r.b.resting_stops(SYM)[0]
    disk.full = lambda was, now: True
    r.b.fill(own.id, "18.99", qty=3)
    polls(r, 1)
    _full_disk_exit(r, disk, LOTS - 3)
    (sell,) = r.b.working(SYM)
    sell.status = "canceled"
    _more_lots(r)
    t = _restarted(r, disk)
    if not list_read:
        _list_fails(r)
    get = r.b.get

    def unanswered(broker_id: str, *, priority: bool = False) -> Any:
        if broker_id in (own.id, own.parent):
            raise TransportError("ReadTimeout")
        return get(broker_id, priority=priority)

    r.b.get = unanswered  # type: ignore[method-assign,assignment]
    placed = len(r.b.placed)
    polls(r, 200)
    assert len(r.b.placed) == placed and t.trade_id in r.oms.unread and r.pages.count(NO_STOP) == 1
    r.b.get = get  # type: ignore[method-assign]
    polls(r, 3)
    assert [x.qty for x in r.b.resting_stops(SYM)] == [LOTS - 3] and t.held == LOTS - 3
