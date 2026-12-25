"""One lot, its stop resting, and nothing answers for that stop: not its lookups, not the lists. A second stop or a sell
goes out in the end, and the broker refuses it because the first stop holds the lot (LO-16). That refusal is no failed
protection: the trade is not given up, and the first stop is its stop again. Through the real adapter's reads."""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_gone_by_the_views import _bought
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, is_stop, opened, polls
from unit.test_two_stops import resting

# what the paper broker answered on 22 December 2026 to a second sell stop beside one that rested, and the other text
UNCOVERED = '{"code":40310000,"message":"account not eligible to trade uncovered option contracts"}'
TOO_MANY = "insufficient qty available for order (requested: 1, available: 0)"


def _refuses(r: Rig, text: str, status: int = 403, always: bool = False) -> list[OrderRequest]:
    """The broker refuses every sell for more than is free (`always`: every sell) with this text. Returned: those."""
    plain, refused = r.b.place, list[OrderRequest]()

    def place(req: OrderRequest) -> Any:
        free = r.b.held_qty(OCC) - sum(x.qty - x.filled for x in r.b.working(OCC) if x.side == "sell")
        if req.side == "sell" and (always or req.qty > free):
            refused.append(req)
            raise BrokerRejected(status, text)
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    return refused


def _hidden(r: Rig, own: str, says_404: bool = False) -> Callable[[], None]:
    """No lookup and no order list answers, the open orders leave the stop out, and the positions call its lot free.
    Returned: what ends all of that."""
    plain, on = r.b.positions, [True]
    r.b.positions = lambda: [replace(p, qty_available=p.qty) if on[0] else p for p in plain()]  # type: ignore[method-assign]
    net = RealReads(r)  # on top of it: the read of one position before a sell is wrong too
    net.dead = lambda kind, key: on[0] and not says_404 and kind in ("id", "cid", "list")

    def change(kind: str, key: str, body: Any) -> Any:
        if not on[0] or kind in ("id", "cid"):
            return None if on[0] and body is not None and body["id"] == own else body
        return [x for x in body if x["id"] != own]

    net.change = change
    return lambda: on.__setitem__(0, False)


def _codes(t: Trade) -> list[str]:
    return [n[1] for n in t.notes]


TEXTS = [UNCOVERED, TOO_MANY, "not eligible to trade uncovered option contracts"]
FUNDS = '{"code":40310000,"message":"insufficient buying power"}'  # the same code, about something else


@pytest.mark.parametrize("text", TEXTS, ids=["both", "too many", "uncovered"])
def test_lo16_a_second_stop_refused_beside_the_first_is_no_failed_protection(tmp_path: Path, text: str) -> None:
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    own = t.stop_broker_id
    refused, shown = _refuses(r, text), _hidden(r, own)
    polls(r, 400, every=2.0, until=lambda: len(refused) >= 6)
    assert len(refused) == 6 and {x.type for x in refused} == {"stop"}
    assert not t.protect_given_up and t.rerests == 0 and t.state == "open" and t.exit_cids == []
    assert "NO_STOP_ORDER_UNKNOWN" in r.pages and "PROTECT_FAILED_CLOSING" not in r.pages
    shown()
    polls(r, 10, every=2.0)
    assert t.stop_broker_id == own and resting(r) == [1] and len(refused) == 6 and r.gw.armed()


@pytest.mark.parametrize(("every", "most"), [(2.0, 4), (5.0, 6)])
def test_lo16_the_second_stop_is_not_asked_for_again_at_every_poll(tmp_path: Path, every: float, most: int) -> None:
    """Every 35 s; about every 60 s with a poll every 2 s, which leaves no routine call for a whole view at the end of
    each minute, so the views count anew."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    refused = _refuses(r, UNCOVERED)
    _hidden(r, t.stop_broker_id)
    polls(r, 200, every=every)
    assert 3 <= len(refused) <= most


def _cancel_does_not_land(r: Rig, own: str) -> tuple[list[str], list[Callable[[], None]]]:
    """The broker takes the cancel of the stop and does not carry it out. From then on nothing shows the stop."""
    plain, asked, ends = r.b.cancel, list[str](), list[Callable[[], None]]()

    def cancel(oid: str, **kw: Any) -> None:
        if oid != own:
            return plain(oid, **kw)
        asked.append(oid)
        if not ends:
            ends.append(_hidden(r, own))

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    return asked, ends


@pytest.mark.parametrize("how", ["exit", "kill3"])
def test_lo16_a_close_refused_beside_the_first_stop_blocks_nothing_and_goes_out_later(tmp_path: Path, how: str) -> None:
    """Once the views show the lot free the sell goes out and is refused; from then on the poll may ask for the second
    stop first, and that is refused too."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    own, plain = t.stop_broker_id, r.b.cancel
    refused = _refuses(r, UNCOVERED)
    _, ends = _cancel_does_not_land(r, own)

    def step() -> None:
        if how == "exit" and t.active:
            r.submit(exit_intent(r))
        polls(r, 5, every=5.0)

    if how == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    for _ in range(50):
        step()
    assert len(refused) >= 4 and r.gw.armed()  # 250 s: the refusals alone disarm nothing
    for _ in range(10):
        step()
    assert len(refused) >= 4 and refused[0].type == "limit"
    assert t.sell_refusals == 0 and t.rerests == 0
    assert not t.sell_blocked and not t.protect_given_up and t.held == 1 and resting(r) == [1]
    # an engine's exit of a whole trade that is not flat after 300 s disarms, whatever held it (risk/standing.py)
    late = ["exit_not_flat"] if how == "exit" else []
    assert r.gw.latches.active(r.gw.ny_date()) == late and r.gw.armed() == (not late)
    assert "SELL_REFUSED_REPEATEDLY" not in r.pages and "PROTECT_FAILED_CLOSING" not in r.pages
    ends[0]()
    r.b.cancel = plain  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(OCC)
    for _ in range(30):
        step()
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


@pytest.mark.parametrize(
    ("status", "text"), [(403, "forbidden"), (403, FUNDS), (422, UNCOVERED)], ids=["no code", "funds", "422"]
)
def test_lo16_another_refusal_beside_the_first_stop_counts_as_ever(tmp_path: Path, status: int, text: str) -> None:
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    _refuses(r, text, status)
    _hidden(r, t.stop_broker_id)
    polls(r, 400, every=2.0, until=lambda: t.protect_given_up)
    assert t.protect_given_up


def test_lo16_without_an_earlier_stop_four_refusals_give_the_protection_up(tmp_path: Path) -> None:
    """The stop ended by its own order's answer: whatever holds the lot is not ours."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    refused = _refuses(r, UNCOVERED, always=True)
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    polls(r, 60, every=2.0, until=lambda: t.protect_given_up)
    assert t.protect_given_up and 3 <= len([x for x in refused if x.type == "stop"]) <= 4


def test_lo16_a_remembered_stop_move_refused_beside_the_first_stop_is_kept(tmp_path: Path) -> None:
    """Its cancel was answered and never lands, and two views show the lot free. What spoke for its end counts anew."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    own, old, cid = t.stop_broker_id, t.stop_price, t.stop_cid
    refused = _refuses(r, UNCOVERED)
    _cancel_does_not_land(r, own)
    r.quotes.set(OCC, "1.98", "2.00")
    r.submit(r.intent("protect", engine=ENGINE, option=True, stop=1.7, reason="TRAIL"))
    polls(r, 60, every=2.0, until=lambda: bool(refused))
    assert refused and t.stop_broker_id == own and t.stop_price == old and t.stop_deferred == Decimal("1.7")
    assert t.rerests == 0 and not t.protect_given_up and resting(r) == [1]
    assert cid not in r.oms._gone_views and own not in r.oms.s.cancel_answered


def test_lo16_a_stop_move_refused_beside_the_first_stop_does_not_say_it_moved(tmp_path: Path) -> None:
    """The move itself finds the views agreed and its cancel answered, and sends the new stop."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    own, old, cid = t.stop_broker_id, t.stop_price, t.stop_cid
    refused = _refuses(r, UNCOVERED)
    _cancel_does_not_land(r, own)
    r.b.cancel(own)
    polls(r, 6, every=2.0)
    r.oms.s.cancel_answered.add(own)
    assert r.oms._gone_views[cid][0] >= 2 and refused == []
    held = {p.symbol: p for p in r.b.positions()}
    assert r.oms.move_stop(t, Decimal("1.7"), held, r.b.open_orders()) == "STOP_MOVE_REFUSED"
    assert len(refused) == 1 and t.stop_price == old and t.stop_broker_id == own


def test_lo16_a_stop_settled_as_never_arrived_may_be_what_holds_the_lot(tmp_path: Path) -> None:
    """Its send got no answer and its lookups say 404 for 20 s, but it rests. The second one is refused."""
    r, t = _bought(tmp_path)
    refused, plain, sent = _refuses(r, UNCOVERED), r.b.place, list[str]()
    closes = list[dt.datetime]()

    def place(req: OrderRequest) -> Any:
        if req.type == "limit" and req.side == "sell":
            closes.append(r.clock())
        if is_stop(req) and not sent:
            sent.append(plain(req).id)
            _hidden(r, sent[0], says_404=True)
            raise TransportError("ReadTimeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 200, every=5.0)
    stops = [x for x in refused if is_stop(x)]
    assert 3 <= len(stops) <= 6 and t.rerests <= 1 and not t.protect_given_up and t.held == 1
    # beside them the closer of a trade whose first stop was not seen within 60 s (F7), once a minute
    assert len(refused) == len(stops) + len(closes) and closes
    assert all((b - a).total_seconds() >= 60 for a, b in itertools.pairwise(closes))
    assert "NO_STOP_ORDER_UNKNOWN" in r.pages and resting(r) == [1]


def test_lo16_a_refused_part_of_a_trade_is_counted_and_the_third_blocks_its_sells(tmp_path: Path) -> None:
    """Two lots, one is to be sold. The other's stop rests first, with every read good: it is not what holds the lot."""
    r, t = opened(tmp_path, 2)
    polls(r, 4, every=2.0)
    plain, refused = r.b.place, list[OrderRequest]()

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type == "limit":
            refused.append(req)
            raise BrokerRejected(403, UNCOVERED)
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    for _ in range(8):
        r.submit(exit_intent(r))
        polls(r, 4, every=2.0)
    assert len(refused) == 3 and t.sell_blocked and r.pages.count("SELL_REFUSED_REPEATEDLY") == 1
    assert sum(resting(r)) == 2 and t.held == 2


@pytest.mark.parametrize("ends", ["rests", "filled", "cancelled"])
@pytest.mark.parametrize("asks", ["stop", "exit", "exit, 404"])
@pytest.mark.parametrize("text", [UNCOVERED, TOO_MANY], ids=["uncovered", "too many"])
def test_lo16_refused_four_times_and_then_the_first_stop_shows_up(
    tmp_path: Path, text: str, asks: str, ends: str
) -> None:
    """`exit`: its cancel of the stop is taken and does not land, and nothing shows the stop any more; `404`: its own
    lookup says it is not there. After four refusals and more the truth is seen: one stop or flat, never given up."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    own, plain, most = t.stop_broker_id, r.b.cancel, list[int]()
    refused, on, seen = _refuses(r, text), list[Callable[[], None]](), list[bool]()

    def cancel(oid: str, **kw: Any) -> None:
        if oid == own and not on:
            on.append(_hidden(r, own, says_404="404" in asks))
        elif oid != own or seen:  # a later cancel lands once the truth is seen
            plain(oid, **kw)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    r.b.on_place.append(lambda _q: most.append(len(r.b.working(OCC)) + 1))
    if asks == "stop":
        on.append(_hidden(r, own))

    def step() -> None:
        if asks != "stop" and t.active:
            r.submit(exit_intent(r))
        polls(r, 5, every=5.0)

    def stops() -> int:
        return sum(x.type == "stop" for x in refused)

    for _ in range(120):
        if stops() >= 5:
            break
        step()
    assert stops() >= 5 and not t.protect_given_up and not t.sell_blocked
    if ends == "filled":
        r.b.fill(own, "1.40")
    elif ends == "cancelled":
        r.b._cancel_now(r.b.orders[own])
    on[0]()
    seen.append(True)
    r.pages.clear()
    for _ in range(24):
        step()
    polls(r, 20, every=2.0)
    assert max(most, default=1) == 1 and not t.protect_given_up and not t.sell_blocked
    assert "PROTECT_FAILED_CLOSING" not in r.pages and "SELL_REFUSED_REPEATEDLY" not in r.pages
    if ends == "filled":
        assert t.state == "closed" and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []
    else:
        assert t.held == 1 and r.b.held_qty(OCC) == 1 and len(r.b.working(OCC)) == 1
    if asks == "stop" or ends == "filled":
        assert r.gw.armed()
    else:  # an engine's exit that is not flat after 300 s disarms: the join's own rule, no other latch
        assert r.gw.latches.active(r.gw.ny_date()) == ["exit_not_flat"]
