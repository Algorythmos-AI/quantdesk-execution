"""A trade with two stops (a sell of a part was lost in a crash): nothing is sold, and no stop is rested anew, over a stop
nobody confirmed to have ended (LO-1). Through the real adapter's reads, with a broker that refuses a sell beyond the
lots it counts as free (strict) and with one that takes it (lax)."""

from __future__ import annotations

import datetime as dt
import itertools
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.fake_broker import Rec
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import RESIZE_CALLS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import OrderRequest
from unit.test_t1_t2_exit_and_restart import (
    ENGINE,
    ProcessDied,
    exit_intent,
    is_sell,
    next_process,
    option_entry,
    polls,
)


class Watched:
    """Every sell sent for more lots than are held and not on sale yet, and the most lots ever on sale beyond those held."""

    def __init__(self, r: Rig, lax: bool) -> None:
        self.r, self.lax = r, lax
        self.tries: list[tuple[str, int, int]] = []
        self.over = 0
        self.plain = r.b.place
        r.b.place = self.place  # type: ignore[method-assign]
        r.clock.on_sleep.append(self.look)

    def free(self) -> int:
        return self.r.b.held_qty(OCC) - sum(x.qty - x.filled for x in self.r.b.working(OCC) if x.side == "sell")

    def look(self) -> None:
        self.over = max(self.over, -self.free())

    def place(self, req: OrderRequest) -> Any:
        b = self.r.b
        if req.side == "sell" and req.qty > (free := self.free()):
            self.tries.append((req.type, req.qty, free))
            if self.lax:
                x = Rec(
                    b._id(),
                    req.client_order_id,
                    req.symbol,
                    req.side,
                    req.qty,
                    req.type,
                    req.tif,
                    req.limit_price,
                    req.stop_price,
                    req.asset_class,
                    submitted_at=self.r.clock(),
                )
                b.orders[x.id], b.by_cid[x.cid] = x, x.id
                self.look()
                return b.view(x)
        o = self.plain(req)
        self.look()
        return o


def two_stops(tmp_path: Path, lax: bool = False) -> tuple[Rig, Trade, RealReads, Watched, str]:
    """Three held, one being sold when the process died; the sell never arrived. Two stops rest, for 2 and for 1."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 3)

    def dies(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, qty=1))
    r.clock.sleep(121)
    next_process(r)
    polls(r, 60, until=lambda: resting(r) == [1, 2])
    assert resting(r) == [1, 2]
    t = r.oms.trades[t.trade_id]
    (extra,) = [x.id for x in r.b.resting_stops(OCC) if x.id != t.stop_broker_id]
    r.pages.clear()
    return r, t, RealReads(r), Watched(r, lax), extra


def resting(r: Rig) -> list[int]:
    return sorted(x.qty - x.filled for x in r.b.resting_stops(OCC))


def covered(r: Rig) -> bool:
    return sum(x.qty - x.filled for x in r.b.working(OCC) if x.side == "sell") == r.b.held_qty(OCC)


def go(r: Rig, how: str, seconds: float) -> tuple[float, float]:
    """Asks the close (an engine's exit posted again at every poll, or kill 3) and polls on; a sell that rests fills.
    Until flat: the seconds it took, and the longest stretch in which a lot had neither a stop nor a sell."""
    start, bare, worst = r.clock(), 0.0, 0.0
    doc = exit_intent(r, "flatten" if how == "flatten" else "exit", qty=1 if how == "part" else 3)
    if how == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    r.fill_sells_when_sleeping(OCC)
    end = 2 if how == "part" else 0
    while (r.clock() - start).total_seconds() < seconds and r.b.held_qty(OCC) > end:
        at = r.clock()
        if how != "kill3":
            r.submit(doc)
        polls(r, 2, every=2.0)
        bare = 0.0 if covered(r) else bare + (r.clock() - at).total_seconds()
        worst = max(worst, bare)
    return (r.clock() - start).total_seconds(), worst


def _fault(net: RealReads, fault: str, extra: str, own: str) -> None:
    if fault == "extra 404":
        net.change = lambda kind, key, body: None if kind == "id" and key == extra else body
    elif fault == "own 404":
        net.change = lambda kind, key, body: None if kind == "id" and key == own else body
    elif fault == "extra not listed":
        net.change = lambda kind, key, body: [x for x in body if x["id"] != extra] if kind == "open" else body
    elif fault == "own not listed":
        net.change = lambda kind, key, body: [x for x in body if x["id"] != own] if kind == "open" else body
    elif fault == "extra unread":
        net.dead = lambda kind, key: kind == "id" and key == extra
    elif fault == "own unread":
        net.dead = lambda kind, key: kind == "id" and key == own
    elif fault == "extra 404 and in no list":
        net.change = lambda kind, key, body: (
            None
            if kind == "id" and key == extra
            else [x for x in body if x["id"] != extra]
            if kind in ("open", "list")
            else body
        )


def _after_cancel(r: Rig, net: RealReads, kinds: tuple[str, ...]) -> None:
    """From the first cancel on, no read of these kinds gets an answer."""
    real = r.b.cancel

    def cancel(oid: str, **kw: Any) -> None:
        real(oid, **kw)
        net.dead = lambda kind, key: kind in kinds

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]


FAULTS = ["none", "extra 404", "own 404", "extra not listed", "own not listed", "extra 404 and in no list"]


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("how", ["exit", "flatten", "kill3"])
@pytest.mark.parametrize("fault", FAULTS)
def test_lo1_a_full_close_of_two_stops_sells_every_lot_once(tmp_path: Path, fault: str, how: str, lax: bool) -> None:
    r, t, net, w, extra = two_stops(tmp_path, lax)
    _fault(net, fault, extra, t.stop_broker_id)
    took, bare = go(r, how, 90)
    assert w.tries == [] and w.over == 0
    assert took <= 45 and bare <= 20
    polls(r, 10)
    assert t.held == 0 and t.state == "closed" and r.b.working(OCC) == []


@pytest.mark.parametrize("lax", [False, True])
def test_lo1_a_full_close_right_after_the_second_stop_was_sent(tmp_path: Path, lax: bool) -> None:
    """No poll in between: no list has shown the second stop yet."""
    r, _, _, w, extra = two_stops(tmp_path, lax)
    r.oms.s._open.pop(extra, None)
    r.submit(exit_intent(r, qty=3))
    w.look()
    assert w.tries == [] and w.over == 0
    go(r, "exit", 60)
    assert r.b.held_qty(OCC) == 0 and w.tries == []


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("fault", FAULTS)
def test_lo1_a_sale_of_a_part_beside_two_stops_leaves_the_rest_under_a_stop(
    tmp_path: Path, fault: str, lax: bool
) -> None:
    r, t, net, w, extra = two_stops(tmp_path, lax)
    _fault(net, fault, extra, t.stop_broker_id)
    took, _ = go(r, "part", 90)
    assert took <= 45 and r.b.held_qty(OCC) == 2
    net.change = lambda kind, key, body: body
    polls(r, 40)
    assert w.tries == [] and w.over == 0 and t.held == 2 and covered(r)


@pytest.mark.parametrize("fault", ["extra unread", "own unread"])
@pytest.mark.parametrize("how", ["exit", "kill3"])
def test_lo1_no_stop_is_cancelled_while_one_of_them_cannot_be_read(tmp_path: Path, how: str, fault: str) -> None:
    r, t, net, w, extra = two_stops(tmp_path)
    _fault(net, fault, extra, t.stop_broker_id)
    _, bare = go(r, how, 60)
    assert resting(r) == [1, 2] and bare == 0 and w.tries == []
    assert "EXIT_STOP_UNCONFIRMED_T1" in r.pages  # the exit waits, and says so
    net.dead = lambda kind, key: False
    took, _ = go(r, how, 60)
    assert took <= 30 and w.tries == [] and r.b.held_qty(OCC) == 0


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("fault", FAULTS)
def test_lo1_a_stop_move_beside_two_stops_ends_with_every_lot_under_the_new_stop(
    tmp_path: Path, fault: str, lax: bool
) -> None:
    r, t, net, w, extra = two_stops(tmp_path, lax)
    _fault(net, fault, extra, t.stop_broker_id)
    r.submit(r.intent("protect", engine=ENGINE, option=True, qty=3, stop=1.7, reason="TRAIL"))
    polls(r, 60, until=lambda: resting(r) == [3], every=2.0)
    assert w.tries == [] and w.over == 0 and resting(r) == [3] and t.held == 3


@pytest.mark.parametrize("lax", [False, True])
def test_lo1_the_own_stop_ends_while_the_other_is_not_listed(tmp_path: Path, lax: bool) -> None:
    """The stop that rests again is for the lots nothing is on sale for, not for every lot of the trade."""
    r, t, net, w, extra = two_stops(tmp_path, lax)
    _fault(net, "extra not listed", extra, t.stop_broker_id)
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    polls(r, 40)
    assert w.tries == [] and w.over == 0 and covered(r)


@pytest.mark.parametrize("how", ["exit", "flatten", "kill3"])
@pytest.mark.parametrize("dead", [("id", "cid"), ("id", "cid", "list")])
def test_lo1_a_stop_whose_cancel_no_lookup_confirms_is_ended_by_its_row_in_the_order_list_or_by_two_fresh_views(
    tmp_path: Path, dead: tuple[str, ...], how: str
) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    option_entry(r, 2)
    net, w = RealReads(r), Watched(r, lax=False)
    _after_cancel(r, net, dead)
    took, bare = go(r, how, 90)
    assert r.b.held_qty(OCC) == 0 and took <= 40 and bare <= 20 and w.tries == []


@pytest.mark.parametrize("how", ["exit", "kill3"])
@pytest.mark.parametrize("dead", [("id", "cid"), ("id", "cid", "list")])
def test_lo1_lookups_that_go_after_the_first_of_two_cancels_leave_no_lot_without_a_stop(
    tmp_path: Path, dead: tuple[str, ...], how: str
) -> None:
    """The other stop cannot be read, so it is not cancelled; the lot of the first one has a stop again."""
    r, _, net, w, _ = two_stops(tmp_path)
    _after_cancel(r, net, dead)
    _, bare = go(r, how, 90)
    assert covered(r) and bare <= 20 and w.tries == [] and r.b.held_qty(OCC) == 3
    assert "EXIT_STOP_UNCONFIRMED_T1" in r.pages
    net.dead = lambda kind, key: False
    r.b.cancel = type(r.b).cancel.__get__(r.b)  # type: ignore[method-assign]
    took, _ = go(r, how, 90)  # the lookups are back; the calls of the minute before are used up still (LO-4)
    assert took <= 60 and r.b.held_qty(OCC) == 0 and w.tries == []


def test_lo1_a_hidden_stop_that_still_holds_its_lot_is_never_taken_for_ended(tmp_path: Path) -> None:
    """404, in no list, its cancel lost, and the account counts its lot as held: nothing is sold; paged."""
    r, t, net, w, extra = two_stops(tmp_path)
    _fault(net, "extra 404 and in no list", extra, t.stop_broker_id)
    real = r.b.cancel

    def lost(oid: str, **kw: Any) -> None:
        if oid != extra:
            real(oid, **kw)

    r.b.cancel = lost  # type: ignore[method-assign,assignment]
    go(r, "exit", 60)
    assert w.tries == [] and not [x for x in r.b.orders.values() if x.type == "limit" and x.side == "sell"]
    assert "EXIT_STOP_UNCONFIRMED_T1" in r.pages and resting(r) == [1, 2]


def test_lo1_an_extra_stop_is_not_cancelled_without_the_calls_held_that_rest_its_lots_again(tmp_path: Path) -> None:
    r, t, net, _, extra = two_stops(tmp_path)
    r.clock.sleep(61)  # the last minute's calls are over
    while net.budget.room(RESIZE_CALLS + 1, protective=True):
        net.budget.take("protect")
    net.budget.take("protect")  # one less than the lookup and the three calls need
    assert r.oms._end_stops(t, [extra]) is False
    assert resting(r) == [1, 2] and r.b.orders[extra].status != "canceled"
    r.clock.sleep(61)
    assert r.oms._end_stops(t, [extra]) is True and resting(r) == [2]


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("how", ["exit", "kill3"])
def test_lo1_a_second_stop_whose_send_nobody_answered_holds_the_sell_until_it_is_known(
    tmp_path: Path, how: str, lax: bool
) -> None:
    """It rests, the gateway has no broker id for it, and no lookup or list tells: its lot may be on sale."""
    r, _, net, w, extra = two_stops(tmp_path, lax)
    leg = r.outbox.legs[r.b.orders[extra].cid]
    r.outbox.by_broker_id.pop(extra)
    r.oms.s._open.pop(extra, None)
    leg.broker_id, leg.state, leg.sent_at = "", S.UNKNOWN, r.clock()
    net.dead = lambda kind, key: kind == "cid"
    net.change = lambda kind, key, body: [x for x in body if x["id"] != extra] if kind in ("open", "list") else body
    _, bare = go(r, how, 40)
    assert w.tries == [] and w.over == 0 and bare == 0 and resting(r) == [1, 2]
    net.dead, net.change = (lambda kind, key: False), (lambda kind, key, body: body)
    go(r, how, 90)
    assert r.b.held_qty(OCC) == 0 and w.tries == [] and w.over == 0


def test_lo1_a_part_is_sold_with_a_stop_for_no_more_than_the_broker_counts_as_free(tmp_path: Path) -> None:
    """Three held, and an order nobody sees holds one: one is sold, and the stop beside it is for one, not for two."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    option_entry(r, 3)
    real = r.b.position

    def one_is_held(symbol: str) -> Any:
        p = real(symbol)
        return p if p is None else replace(p, qty_available=min(p.qty_available, 2))

    r.b.position = one_is_held  # type: ignore[method-assign]
    r.submit(exit_intent(r, qty=1))
    assert [x.qty for x in r.b.orders.values() if x.side == "sell"][:3] == [3, 1, 1]


@pytest.mark.parametrize("lax", [False, True])
def test_lo1_a_404_for_the_trades_own_stop_does_not_rest_another_one_over_it(tmp_path: Path, lax: bool) -> None:
    """It rests, but the open orders do not show it and its lookup answers 404."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 2)
    own, net, w = t.stop_broker_id, RealReads(r), Watched(r, lax)
    net.change = lambda kind, key, body: (
        None if kind == "id" and key == own else [x for x in body if x["id"] != own] if kind == "open" else body
    )
    polls(r, 60)
    assert w.tries == [] and w.over == 0 and resting(r) == [2] and t.stop_broker_id == own and t.rerests == 0


@pytest.mark.parametrize("dead", ["id", "id and list"])
def test_lo1_a_404_for_a_stop_that_did_end_is_followed_by_its_row_in_the_list_or_by_two_fresh_views(
    tmp_path: Path, dead: str
) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 2)
    own, net, w = t.stop_broker_id, RealReads(r), Watched(r, lax=False)
    net.change = lambda kind, key, body: (
        (None if kind == "id" and key == own else [x for x in body if x["id"] != own] if kind == "list" else body)
        if dead == "id and list" or kind == "id"
        else body
    )
    r.b._cancel_now(r.b.orders[own])
    polls(r, 10, until=lambda: resting(r) == [2], every=2.0)
    assert resting(r) == [2] and w.tries == [] and t.stop_broker_id != own


def test_lo1_a_second_stop_that_nothing_shows_while_its_lot_is_held_is_paged(tmp_path: Path) -> None:
    r, t, net, w, extra = two_stops(tmp_path)
    _fault(net, "extra 404 and in no list", extra, t.stop_broker_id)
    polls(r, 30)
    assert "NO_STOP_ORDER_UNKNOWN_T1" in r.pages and w.tries == [] and resting(r) == [1, 2]


def test_lo1_a_second_stop_the_open_orders_never_show_is_paged(tmp_path: Path) -> None:
    """Its own lookup says it rests; the two answers do not agree, and nothing is sent on either."""
    r, t, net, w, extra = two_stops(tmp_path)
    _fault(net, "extra not listed", extra, t.stop_broker_id)
    polls(r, 30)
    assert "NO_STOP_ORDER_UNKNOWN_T1" in r.pages and w.tries == [] and resting(r) == [1, 2]


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("arrived", ["no", "unlisted", "unlisted, not in the history"])
@pytest.mark.parametrize("own", ["rests", "ended", "ended, still listed"])
@pytest.mark.parametrize("then", ["nothing", "exit", "kill3"])
def test_lo1_a_lost_sell_of_a_part_is_settled_beside_its_own_smaller_stop_on_no_false_view(
    tmp_path: Path, lax: bool, arrived: str, own: str, then: str
) -> None:
    """Three held, a stop for two, and a sell of one whose send was cut short; no lookup answers. Its own stop's lots are
    the only ones the views may count as held for an order: with the sell at the broker one lot more is missing, and
    it is not settled as never arrived. Never more on sale than held, whatever is hidden and whatever is asked next."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 3)
    plain, sent = r.b.place, list[str]()

    def dies(req: OrderRequest) -> Any:
        if is_sell(req):
            sent.append(req.client_order_id)
            r.b.place = plain  # type: ignore[method-assign]
            if arrived != "no":
                plain(req)
            raise ProcessDied
        return plain(req)

    r.b.place = dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, qty=1))
    r.clock.sleep(121)
    next_process(r)
    net, w, listed = RealReads(r), Watched(r, lax), r.b.resting_stops(OCC)[0]
    row = r.b.wire(listed)
    net.dead = lambda kind, key: kind in ("id", "cid")

    def change(kind: str, key: str, body: Any) -> Any:
        if kind == "open" or (kind == "list" and arrived.endswith("history")):
            body = [x for x in body if x["client_order_id"] not in sent]
        if kind == "open" and own.endswith("listed") and all(x["id"] != row["id"] for x in body):
            body = [*body, row]
        return body

    net.change = change
    if own != "rests":
        r.b._cancel_now(listed)
    polls(r, 60, every=2.0)
    if then != "nothing":
        go(r, then, 90)
    assert w.over <= 0 and w.tries == [], (w.over, w.tries, [x[1:] for x in r.oms.trades[t.trade_id].notes])


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize(
    ("stale", "dead"), [(4, "id cid list"), (20, "id cid list"), (26, "id cid list"), (70, "id cid")]
)
def test_lo1_views_that_are_wrong_for_a_while_rest_no_second_stop_over_one_that_works(
    tmp_path: Path, stale: float, dead: str, lax: bool
) -> None:
    """The stop rests. For a while the open orders leave it out, the positions are from before it, and neither its own
    lookup nor the order list answers: nothing says it ended, and no second stop goes over it. An order list that
    answers and shows it working speaks against the views for as long as they are wrong."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 1)
    polls(r, 4)
    net, w, own = RealReads(r), Watched(r, lax), t.stop_broker_id
    plain, until = r.b.positions, r.clock() + dt.timedelta(seconds=stale)

    def wrong() -> bool:
        return r.clock() < until

    def before_the_stop() -> Any:
        return [replace(p, qty_available=p.qty) if wrong() else p for p in plain()]

    r.b.positions = before_the_stop  # type: ignore[method-assign]
    net.dead = lambda kind, key: wrong() and kind in dead.split()
    net.change = lambda kind, key, body: [x for x in body if x["id"] != own] if kind == "open" and wrong() else body
    polls(r, 90, every=2.0)
    assert w.tries == [] and w.over <= 0
    assert [x.id for x in r.b.resting_stops(OCC)] == [own] and t.stop_broker_id == own


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("how", ["exit", "flatten", "kill3"])
@pytest.mark.parametrize("fault", ["none", "extra 404", "own 404", "extra not listed", "extra 404 and in no list"])
def test_lo1_two_stops_that_came_without_a_crash_are_closed_as_safely(
    tmp_path: Path, fault: str, how: str, lax: bool
) -> None:
    """Held three, a sell of two is cancelled and only the order list tells its end: stops of one and two rest. Then a
    whole close while the second stop's lookup says 404, or a list leaves it out."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 3)
    net = RealReads(r)

    def dead_from_here(req: OrderRequest) -> None:
        if is_sell(req):
            net.dead = lambda kind, key: kind in ("id", "cid")

    r.b.on_place.append(dead_from_here)
    r.submit(exit_intent(r, qty=2))
    r.b.on_place.clear()
    polls(r, 60, every=2.0)
    net.dead = lambda kind, key: False
    polls(r, 60, every=2.0)
    assert resting(r) == [1, 2]
    (extra,) = [x.id for x in r.b.resting_stops(OCC) if x.id != t.stop_broker_id]
    w = Watched(r, lax)
    _fault(net, fault, extra, t.stop_broker_id)
    took, bare = go(r, how, 90)
    assert w.tries == [] and w.over == 0
    assert r.b.held_qty(OCC) == 0 and took <= 75 and bare <= 20


# ---- what the views alone may not end ----------------------------------------------------------------------------
@pytest.mark.parametrize("ids", ["504", "404"])
@pytest.mark.parametrize("moment", ["at its cancel", "before"])
def test_lo10_a_stop_that_filled_beside_a_lot_no_trade_owns_is_not_taken_for_ended_unsold(
    tmp_path: Path, ids: str, moment: str
) -> None:
    """The account holds one more lot than the trade. The stop fills, and neither its lookups nor the order list tell:
    the account still holds one free lot, which is not the trade's. The exit sells nothing until its fill is known."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 1)
    r.b.pos[OCC][0] += 1
    polls(r, 10, every=2.0)
    net, own, real = RealReads(r), t.stop_broker_id, r.b.cancel

    def fills() -> None:
        r.b.fill(own, "1.50")
        net.dead = lambda kind, key: kind == "list" or (kind in ("id", "cid") and ids == "504")
        net.change = lambda kind, key, body: None if kind in ("id", "cid") else body

    def cancel(oid: str, **kw: Any) -> None:
        if oid == own and r.b.orders[own].filled == 0:
            fills()
        real(oid, **kw)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    if moment == "before":
        fills()
    doc = exit_intent(r, qty=1)
    for _ in range(45):
        r.submit(doc)
        r.clock.sleep(2.0)
        r.beat()
        r.gw.poll()
    assert [x for x in r.b.orders.values() if x.side == "sell" and x.id != own] == []
    net.dead, net.change = (lambda kind, key: False), (lambda kind, key, body: body)
    polls(r, 40, until=lambda: not t.active, every=2.0)
    assert t.state == "closed" and t.sold_qty == 1 and r.b.held_qty(OCC) == 1


def test_lo10_a_stop_that_ended_unsold_beside_a_lot_no_trade_owns_still_rests_again(tmp_path: Path) -> None:
    """The same dark, but the broker ended the stop: no lot is missing, so the views may tell its end as before."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 1)
    r.b.pos[OCC][0] += 1
    polls(r, 10, every=2.0)
    net, own = RealReads(r), t.stop_broker_id
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    r.b._cancel_now(r.b.orders[own])
    polls(r, 40, until=lambda: resting(r) == [1], every=2.0)
    assert resting(r) == [1] and t.stop_broker_id != own


@pytest.mark.parametrize("foreign", [0, 1])
def test_lo10_after_a_restart_a_stop_nobody_saw_listed_rests_again_unless_the_account_holds_more_than_the_books(
    tmp_path: Path, foreign: int
) -> None:
    """The broker ended the stop while no process ran, and nothing but the views tells. With exactly the lots of the
    books in the account they may tell its end; with more it waits, and is paged. Joined: with the order list unread
    the trade is held for it first (FX-4), so the views count from then on, and the stop is back later."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 1)
    r.b.pos[OCC][0] += foreign
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    next_process(r)
    r.pages.clear()
    RealReads(r).dead = lambda kind, key: kind in ("id", "cid", "list")
    polls(r, 300, every=2.0)
    assert resting(r) == ([] if foreign else [1])
    assert "NO_STOP_ORDER_UNKNOWN" in r.pages


def test_lo10_a_stop_its_own_lookup_shows_working_is_not_ended_by_the_views_before_it(tmp_path: Path) -> None:
    """For 40 s the views leave the stop out and call its lot free, while its own lookup says that it rests. One lookup
    then fails: the wrong views before it count for nothing."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 1)
    polls(r, 4)
    net, w, own, plain = RealReads(r), Watched(r, lax=True), t.stop_broker_id, r.b.positions
    r.b.positions = lambda: [replace(p, qty_available=p.qty) for p in plain()]  # type: ignore[method-assign]
    net.change = lambda kind, key, body: [x for x in body if x["id"] != own] if kind == "open" else body
    polls(r, 40, every=2.0)
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    polls(r, 6, every=2.0)
    assert w.tries == [] and [x.id for x in r.b.resting_stops(OCC)] == [own] and t.stop_broker_id == own


def test_lo10_closing_reads_that_fail_are_not_asked_again_at_every_poll(tmp_path: Path) -> None:
    """No routine call is left and the positions do not answer: the open orders before them cost a protective call each
    time, so the two are asked for at most once in 30 s, answered or not."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    option_entry(r, 1)
    asked: list[dt.datetime] = []

    def no_view() -> Any:
        raise TransportError("RATE_BUDGET")

    def fails() -> Any:
        asked.append(r.clock())
        raise TransportError("http 503")

    r.b.account, r.b.closing_reads = no_view, fails  # type: ignore[method-assign]
    polls(r, 100, every=2.0)
    assert len(asked) == 3 and all((b - a).total_seconds() >= 30 for a, b in itertools.pairwise(asked))
