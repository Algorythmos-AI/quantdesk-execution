"""One lot, its stop resting, and nothing answers for that stop: not its lookups, not the lists. A second stop or a sell
goes out in the end, and the broker refuses it because the first stop holds the lot (LO-16). That refusal is no failed
protection: the trade is not given up, and the first stop is its stop again. Through the real adapter's reads."""

from __future__ import annotations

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
    for _ in range(60):
        step()
    assert len(refused) >= 4 and refused[0].type == "limit"
    assert t.sell_refusals == 0 and t.rerests == 0
    assert not t.sell_blocked and not t.protect_given_up and t.held == 1 and resting(r) == [1] and r.gw.armed()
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

    def place(req: OrderRequest) -> Any:
        if is_stop(req) and not sent:
            sent.append(plain(req).id)
            _hidden(r, sent[0], says_404=True)
            raise TransportError("ReadTimeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 200, every=5.0)
    assert 3 <= len(refused) <= 7 and t.rerests <= 1 and not t.protect_given_up and t.held == 1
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


@pytest.mark.parametrize("sell", ["refused", "taken"])
def test_lo22_a_trade_given_up_gets_a_stop_again_within_a_minute_and_a_bit(tmp_path: Path, sell: str) -> None:
    """The broker refuses every stop for 30 s, for a reason of its own. The close is tried first and does not fill."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    r.b.cancel(t.stop_broker_id)
    plain, start, sent = r.b.place, r.clock(), list[tuple[str, float]]()

    def place(req: OrderRequest) -> Any:
        at = (r.clock() - start).total_seconds()
        if req.side == "sell":
            sent.append((req.type, at))
            if (req.type == "stop" and at < 30) or (req.type == "limit" and sell == "refused"):
                raise BrokerRejected(422, "no")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    took = polls(r, 200, every=2.0, until=lambda: resting(r) == [1])
    assert t.protect_given_up and took <= 75 and t.held == 1 and not t.sell_blocked
    assert "PROTECT_FAILED_CLOSING" in r.pages
    sent.clear()
    seen, bare = list[int](), [0]
    for _ in range(100):  # the close goes on once a minute, and a stop it cancelled is back in the next poll
        before = resting(r)
        r.pages.clear()
        polls(r, 2, every=2.0)
        if before == resting(r) == [1]:
            assert "PROTECT_FAILED_CLOSING" not in r.pages  # not while the stop rests
        seen.append(len(r.b.working(OCC)))
        bare.append(0 if r.b.working(OCC) else bare[-1] + 2)
    closes = [at for k, at in sent if k == "limit"]
    assert len(closes) >= 3 and min(b - a for a, b in itertools.pairwise(closes)) >= 60
    assert max(seen) == 1 and max(bare) <= 4 and resting(r) == [1] and t.held == 1


def test_lo22_the_stops_of_a_trade_given_up_are_tried_once_a_minute_and_the_close_as_often_as_before(
    tmp_path: Path,
) -> None:
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    r.b.cancel(t.stop_broker_id)
    plain, start, sent = r.b.place, r.clock(), list[tuple[str, float]]()

    def place(req: OrderRequest) -> Any:
        if req.side == "sell":
            sent.append((req.type, (r.clock() - start).total_seconds()))
            raise BrokerRejected(422, "no")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    polls(r, 600, every=2.0)
    stops, closes = ([at for k, at in sent if k == kind] for kind in ("stop", "limit"))
    later = [b - a for a, b in itertools.pairwise(stops) if a > 20]
    assert len(later) >= 7 and min(later) >= 60 and max(later) <= 66
    assert len(closes) >= 9 and max(b - a for a, b in itertools.pairwise(closes)) <= 66


def test_lo22_a_stop_an_exit_cancelled_is_back_at_once_for_a_trade_given_up_too(tmp_path: Path) -> None:
    """A stop rests again after the give-up. 20 s later the engine's exit takes it away and does not fill."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    r.b.cancel(t.stop_broker_id)
    t.rerests = r.oms.cfg.max_rerest
    polls(r, 90, every=2.0, until=lambda: resting(r) == [1] and t.protect_given_up)
    assert resting(r) == [1] and t.protect_given_up
    polls(r, 20, every=2.0)
    n = len(t.exit_cids)
    r.submit(exit_intent(r))
    assert len(t.exit_cids) == n + 1
    assert polls(r, 40, every=2.0, until=lambda: resting(r) == [1]) <= 4 and t.held == 1
