"""One lot, nothing foreign, and a second stop sent beside a first one nobody can tell about: then the price goes through
every stop that rests. A broker that refuses a sell for lots that are not free (strict; the paper broker did so on 22
December 2026, docs/alpaca-facts.md) never sells more than was held, in any order of events. One that takes it (lax) can
sell one lot too many: `LIMITS` says when, and docs/state-machine.md in words. Through the real adapter's reads."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_gone_by_the_views import _bought
from unit.test_refused_second_stop import UNCOVERED
from unit.test_t1_t2_exit_and_restart import is_stop, opened, polls
from unit.test_two_stops import Watched

SCENES = ["hidden", "filled unseen", "late beside", "late after"]


def _broker(r: Rig, lax: bool) -> Watched:
    """`Watched`, whose refusal of a sell beyond the free lots is the paper broker's own answer."""
    w = Watched(r, lax)
    plain = w.plain

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.qty > w.free():
            raise BrokerRejected(403, UNCOVERED)
        return plain(req)

    w.plain = place
    return w


def _dark(
    r: Rig, own: Callable[[], str], old: bool, on: Callable[[], bool] = lambda: True, history: bool = False
) -> None:
    """No lookup answers, nor does the order list (`history`: it does, without the stop), and the open orders leave the
    stop out. `old`: the positions are those of before: the lot held, and free."""
    plain, last = r.b.positions, list[Any]()

    def positions() -> Any:
        now = plain()
        if not last and now and on():
            last.extend(replace(p, qty_available=p.qty) for p in now)
        return list(last) if old and last and on() else now

    r.b.positions = positions  # type: ignore[method-assign]
    net = RealReads(r)
    net.dead = lambda kind, key: on() and kind in (("id", "cid") if history else ("id", "cid", "list"))
    net.change = lambda kind, key, body: (
        [x for x in body if x["id"] != own()] if on() and kind in ("open", "list") else body
    )


def _price_goes_through(r: Rig) -> None:
    for x in list(r.b.working(OCC)):
        r.b.fill(x.id, "1.40")


def _sold(r: Rig) -> int:
    return sum(x.filled for x in r.b.orders.values() if x.side == "sell")


def _run(
    tmp_path: Path, scene: str, lax: bool, old: bool, after: float, history: bool = True, back: bool = False
) -> tuple[Rig, Trade, Watched]:
    """`after`: how long the service goes on between the last event and the price. `back`: every read is true again
    from the last event on."""
    dark = [True]
    if not scene.startswith("late"):
        r, t = opened(tmp_path)
        polls(r, 4, every=2.0)
        own, w = t.stop_broker_id, _broker(r, lax)
        if scene == "filled unseen":
            _dark(r, lambda: own, old, on=lambda: dark[0])
            r.b.positions()  # read once before the fill
            r.b.fill(own, "1.40")
        else:
            _dark(r, lambda: own, old, on=lambda: dark[0])
        polls(r, 90, every=2.0)
        dark[0] = not back
        polls(r, after, every=2.0)
        _price_goes_through(r)
        return r, t, w
    r, t = _bought(tmp_path)
    w, first, came = _broker(r, lax), list[OrderRequest](), [""]
    _dark(r, lambda: came[0], old, on=lambda: bool(first) and dark[0], history=history)
    plain = r.b.place

    def place(req: OrderRequest) -> Any:
        if is_stop(req) and not first:
            first.append(req)
            raise TransportError("ReadTimeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 200, every=2.0, until=lambda: bool(r.b.working(OCC)))
    assert first and len(r.b.working(OCC)) == (1 if history else 0)  # the second stop rests
    if not history:
        return r, t, w
    if scene == "late after":
        _price_goes_through(r)
    try:
        came[0] = w.place(first[0]).id
    except BrokerRejected:
        assert not lax
    dark[0] = not back
    polls(r, after, every=2.0)
    _price_goes_through(r)
    return r, t, w


@pytest.mark.parametrize("after", [0.0, 30.0])
@pytest.mark.parametrize("old", [False, True], ids=["true positions", "old positions"])
@pytest.mark.parametrize("scene", SCENES)
def test_lo18_a_broker_that_refuses_a_sell_of_held_lots_never_sells_more_than_was_held(
    tmp_path: Path, scene: str, old: bool, after: float
) -> None:
    r, _, w = _run(tmp_path, scene, lax=False, old=old, after=after)
    assert _sold(r) == 1 and r.b.held_qty(OCC) == 0 and w.over == 0


# a broker that takes a second stop: lots sold of the one held, while every read goes on hiding the first stop
LIMITS = {("hidden", False): 1, ("hidden", True): 2, ("filled unseen", False): 1, ("filled unseen", True): 2}
LIMITS |= {("late beside", x): 2 for x in (False, True)} | {("late after", x): 2 for x in (False, True)}


@pytest.mark.parametrize("scene,old", LIMITS)
def test_lo18_the_limit_a_broker_that_takes_a_second_stop_sells_one_lot_too_many(
    tmp_path: Path, scene: str, old: bool
) -> None:
    """A limit, written down and not wished for. With positions that tell the truth a stop that rested or filled unseen
    has no second one beside it. A stop whose send got no answer and that lands after the second one has."""
    r, _, w = _run(tmp_path, scene, lax=True, old=old, after=0.0)
    assert _sold(r) == LIMITS[scene, old] and len(w.tries) == LIMITS[scene, old] - 1


@pytest.mark.parametrize("scene", SCENES)
def test_lo18_the_extra_stop_is_cancelled_in_the_first_poll_that_reads_the_truth(tmp_path: Path, scene: str) -> None:
    r, _, w = _run(tmp_path, scene, lax=True, old=True, after=2.0, back=True)
    assert len(w.tries) == 1 and _sold(r) == 1 and r.b.held_qty(OCC) == 0


def test_lo18_a_stop_whose_send_got_no_answer_has_no_second_one_while_the_order_history_is_dead(tmp_path: Path) -> None:
    r, t, w = _run(tmp_path, "late beside", lax=True, old=False, after=0.0, history=False)
    assert w.tries == [] and r.b.working(OCC) == [] and t.held == 1 and "ORDER_OUTCOME_UNKNOWN" in r.pages


def _said_404(tmp_path: Path, lax: bool, arrives: bool, lag: float) -> tuple[Rig, Trade, Watched, list[bool], str]:
    """A stop's send gets no answer. Its lookups say 404 and no list shows it, for as long as the last-but-one value is
    set. `arrives`: it rests all the same. The positions say the lot is taken: truly, or for `lag` seconds too long."""
    r, t = _bought(tmp_path)
    w, first, on, plain = _broker(r, lax), list[Any](), [True], r.b.positions
    place, late = r.b.place, [r.clock()]

    def positions() -> Any:
        lagging = first and (r.clock() - late[0]).total_seconds() < lag
        return [replace(p, qty_available=0) if lagging else p for p in plain()]

    r.b.positions = positions  # type: ignore[method-assign]
    net = RealReads(r)

    def change(kind: str, key: str, body: Any) -> Any:
        if not on[0] or not arrives or not first:
            return body
        if kind in ("id", "cid"):
            return None if body is not None and body["id"] == first[0] else body
        return [x for x in body if x["id"] != first[0]]

    net.change = change

    def send(req: OrderRequest) -> Any:
        if is_stop(req) and not first:
            first.append(place(req).id if arrives else "")
            late[0] = r.clock()
            raise TransportError("ReadTimeout")
        return place(req)

    r.b.place = send  # type: ignore[method-assign]
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 4, every=2.0)
    assert first
    return r, t, w, on, first[0]


@pytest.mark.parametrize("lax", [False, True], ids=["strict", "lax"])
def test_lo21_no_second_stop_while_the_position_says_the_lot_is_taken(tmp_path: Path, lax: bool) -> None:
    """Three 404s settle the first stop as never arrived, and it rests. The position is asked before the next one."""
    r, t, w, on, own = _said_404(tmp_path, lax, arrives=True, lag=0.0)
    polls(r, 120, every=2.0)
    assert w.tries == [] and len(r.b.working(OCC)) == 1 and t.rerests == 0 and not t.protect_given_up
    assert "NO_STOP_ORDER_UNKNOWN" in r.pages and "PROTECT_FAILED_CLOSING" not in r.pages
    on[0] = False
    polls(r, 40, every=2.0)
    assert t.stop_broker_id == own and len(r.b.working(OCC)) == 1
    _price_goes_through(r)
    assert _sold(r) == 1 and r.b.held_qty(OCC) == 0


@pytest.mark.parametrize(("lag", "most"), [(0.0, 34.0), (60.0, 68.0)])
def test_lo21_a_stop_that_never_arrived_is_back_as_soon_as_the_position_shows_its_lot_free(
    tmp_path: Path, lag: float, most: float
) -> None:
    r, t, w, _, _ = _said_404(tmp_path, lax=False, arrives=False, lag=lag)
    took = 4 + polls(r, 200, every=2.0, until=lambda: bool(r.b.working(OCC)))
    assert took <= most and w.tries == [] and not t.protect_given_up
