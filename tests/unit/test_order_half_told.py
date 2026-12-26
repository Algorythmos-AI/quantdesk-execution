"""LO-22, one step further: an answer about one order with the right id that does not say its id, its status, its lots or
what of them it filled. Read as it was, an order without a status was neither working nor over, and one without `filled_qty` had
filled nothing: a close waited for a stop that was gone, and a trade that was sold stayed open. Such an answer is no order:
it says nothing, like one that never came. The order lists and the stream take a row as they did (docs/reconcile.md, "An
answer about an order with a field missing")."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.fake_broker import Rec
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.alpaca import parse_order
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.stream import TradeUpdate, parse_update
from quantdesk_execution.types import AssetClass, OrderRequest
from unit.test_answer_wrong_shape import WHO, Answers, Gap, _ask, _close, _held, _sells, _start
from unit.test_t1_t2_exit_and_restart import ENGINE, polls

Shape = Callable[[dict[str, Any]], dict[str, Any]]


def _without(key: str) -> Shape:
    return lambda body: {k: v for k, v in body.items() if k != key}


def _with(key: str, value: Any) -> Shape:
    return lambda body: {**body, key: value}


HALF: dict[str, Shape] = {
    "id missing": _without("id"),
    "id null": _with("id", None),
    "status missing": _without("status"),
    "status null": _with("status", None),
    "status a number": _with("status", 7),
    "status empty": _with("status", ""),
    "filled missing": _without("filled_qty"),
    "filled null": _with("filled_qty", None),
    "filled a text": _with("filled_qty", "some"),
    "qty missing": _without("qty"),
    "qty null": _with("qty", None),
    "qty a text": _with("qty", "some"),
}
HALVES = pytest.mark.parametrize("half", list(HALF))
# the answer to the send; that answer lost and the lookup by our own id; the read by the broker's id
WHERE = pytest.mark.parametrize(
    "where, bad_s",
    [("place", 0.0), ("cid", 60.0), ("cid", 3600.0), ("id", 60.0), ("id", 3600.0)],
    ids=["answer", "our id 60 s", "our id to the end", "its id 60 s", "its id to the end"],
)


class HalfTold:
    """The answer to the next order of `kind` (`where` "place"), or each read of one order this way for `bad_s` seconds from
    the first moment `begun` holds, tells half. With "cid" the answer to the send is null, so that there is a lookup."""

    def __init__(
        self, r: Rig, net: Answers, where: str, half: str, bad_s: float, kind: str, begun: Callable[[], bool]
    ) -> None:
        self.told = 0
        began: list[float] = []

        def change(read: str, _key: str, body: Any) -> Any:
            if not began and begun():
                began.append(r.clock().timestamp())
            if read != where or not began or r.clock().timestamp() >= began[0] + bad_s or not isinstance(body, dict):
                return body
            self.told += 1
            return HALF[half](body)

        net.change = change
        if where == "cid":
            net.kind, net.shape = kind, "null"
        if where == "place":
            net.kind, net.shape = kind, HALF[half]
        self.net = net

    def seen(self) -> bool:
        return bool(self.told or self.net.spoilt)


def _stream_tells(r: Rig) -> None:
    """Each fill, right after the poll it came in. While no lookup by our own id is an answer nothing else shows what a
    sell without a known id has filled: with the stream silent too the trade stays open until one is."""
    told: list[Rec] = []
    fill, poll = r.b.fill, r.gw.poll

    def filled(ref: str, *a: Any, **k: Any) -> Any:
        out = fill(ref, *a, **k)
        told.append(r.b.rec(ref))
        return out

    def polled() -> None:
        poll()
        while told:
            x = told.pop()
            r.gw.on_trade_update(TradeUpdate("fill", r.b.view(x), x.avg, x.qty, 0, "x", ""))

    r.b.fill = filled  # type: ignore[method-assign]
    r.gw.poll = polled  # type: ignore[method-assign]


@WHERE
@HALVES
@WHO
def test_lo22_a_close_goes_on_when_an_answer_does_not_say_how_its_order_stands(
    tmp_path: Path, who: str, half: str, where: str, bad_s: float
) -> None:
    """From the moment the stop's cancel is asked. One sell, closed, at most 7.9 s with neither stop nor sell."""
    r, net, t = _held(tmp_path, lax=True, end=who == "end")
    gap = Gap(r, net, lands=3.0, bad_s=0.0, late=3.0, buyer=True)
    half_told = HalfTold(r, net, where, half, bad_s, "sell limit", lambda: bool(gap.asked))
    if where == "cid":
        _stream_tells(r)
    took = _close(r, t, who, 200)
    polls(r, 20, every=2.0)
    assert half_told.seen() and t.state == "closed" and t.held == r.b.held_qty(OCC) == 0 and _sells(r) == [1]
    assert gap.longest <= 10.0 and took <= 60 and r.b.working(OCC) == []
    assert "BROKER_ACK_TERMS_DIFFER" not in r.pages  # the answer was not an order of other terms


@WHERE
@HALVES
@pytest.mark.parametrize("which", ["entry", "stop"])
def test_lo22_an_entry_and_a_stop_are_worked_when_an_answer_does_not_say_how_they_stand(
    tmp_path: Path, which: str, half: str, where: str, bad_s: float
) -> None:
    r, net = _start(tmp_path, lax=True)
    kind = "buy limit" if which == "entry" else "sell stop"
    HalfTold(r, net, where, half, bad_s, kind, lambda: True)
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    r.submit(doc)
    t = r.trade(doc)
    polls(r, 4, every=2.0)
    assert t.state == "entering" and r.b.held_qty(OCC) == 0
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 80, every=2.0)
    assert t.state == "open" and t.held == 1
    (stop,) = r.b.working(OCC)
    assert (stop.type, stop.qty) == ("stop", 1) and t.stop_broker_id == stop.id and _sells(r) == []


@pytest.mark.parametrize("half", ["status null", "filled missing"])
@pytest.mark.parametrize("who", ["exit", "kill"])
def test_lo22_the_stop_rests_while_its_read_does_not_say_how_it_stands_and_the_lot_is_sold_once_after(
    tmp_path: Path, who: str, half: str
) -> None:
    """The read is wrong before the close is asked."""
    r, net, t = _held(tmp_path, lax=False)
    half_told = HalfTold(r, net, "id", half, 60.0, "", lambda: True)
    r.fill_sells_when_sleeping(OCC)
    began = r.clock()
    if who == "kill":
        r.kill(3)
    else:
        _ask(r, "exit")
    while (r.clock() - began).total_seconds() < 56:
        polls(r, 2, every=2.0)
        assert t.state == "open" and [x.type for x in r.b.working(OCC)] == ["stop"]
    assert half_told.seen() and _sells(r) == []
    polls(r, 10, every=2.0)
    if who == "exit":
        _ask(r, "exit")
    polls(r, 60, every=2.0)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and _sells(r) == [1] and r.b.working(OCC) == []


@pytest.mark.parametrize("lots", [1, 2])
@pytest.mark.parametrize("half", ["qty missing", "qty null", "qty a text"])
@WHO
def test_lo22_a_read_of_the_resting_stop_that_does_not_say_its_lots_holds_no_close_back(
    tmp_path: Path, who: str, half: str, lots: int
) -> None:
    """The read by the broker's id is without `qty` from before the close and to the end: sold once, as with a whole one."""
    r, net, t = _held(tmp_path, lax=False, end=who == "end", qty=lots)
    half_told = HalfTold(r, net, "id", half, 3600.0, "", lambda: True)
    r.fill_sells_when_sleeping(OCC)
    if who == "kill":
        r.kill(3)
    elif who == "exit":
        _ask(r, "exit", qty=lots)
    polls(r, 40, every=2.0)
    assert half_told.seen() and t.state == "closed" and t.held == r.b.held_qty(OCC) == 0
    assert _sells(r) == [lots] and r.b.working(OCC) == [] and "EXIT_STOP_UNCONFIRMED" not in r.pages


# ---- one answer ------------------------------------------------------------------------------------------------------
def _reads(body: Any, way: str) -> Any:
    real = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.PAPER,
        transport=httpx.MockTransport(lambda _q: httpx.Response(200, content=json.dumps(body))),
    )
    if way == "place":
        return real.place(OrderRequest("ours", "ABC", "sell", 1, "limit", "day", AssetClass.STOCK, Decimal("1.90")))
    return real.get("x") if way == "get" else real.get_by_client_id("ours")


# an order as the broker answers it, every field; the ids and values are made up
LIMIT_BUY: dict[str, Any] = {
    "id": "x",
    "client_order_id": "ours",
    "created_at": "2026-12-22T15:00:00.123456789Z",
    "updated_at": "2026-12-22T15:00:00.223456789Z",
    "submitted_at": "2026-12-22T15:00:00.123456789Z",
    "filled_at": None,
    "expired_at": None,
    "canceled_at": None,
    "failed_at": None,
    "replaced_at": None,
    "replaced_by": None,
    "replaces": None,
    "asset_id": "made-up",
    "symbol": "ABC261231C00020000",
    "asset_class": "us_option",
    "notional": None,
    "qty": "1",
    "filled_qty": "0",
    "filled_avg_price": None,
    "order_class": "simple",
    "order_type": "limit",
    "type": "limit",
    "side": "buy",
    "position_intent": "buy_to_open",
    "time_in_force": "day",
    "limit_price": "2",
    "stop_price": None,
    "status": "pending_new",
    "extended_hours": False,
    "legs": None,
    "trail_percent": None,
    "trail_price": None,
    "hwm": None,
}
FILL = {"filled_at": "2026-12-22T15:00:01.1Z", "filled_avg_price": "2", "filled_qty": "1", "status": "filled"}
SELL = {"side": "sell", "position_intent": "sell_to_close"}
STOP = SELL | {"type": "stop", "order_type": "stop", "limit_price": None, "stop_price": "1.5"}
GOOD: dict[str, dict[str, Any]] = {
    "limit buy pending_new": {},
    "limit buy new": {"status": "new"},
    "limit buy filled": FILL,
    "limit buy filled, no price yet": FILL | {"filled_avg_price": None},
    "limit buy canceled": {"status": "canceled", "canceled_at": "2026-12-22T15:00:09Z"},
    "limit sell part filled": SELL | {"qty": "3", "filled_qty": "1", "status": "partially_filled"},
    "stop pending_new": STOP,
    "stop new": STOP | {"status": "new"},
    "stop held": STOP | {"status": "held", "order_class": "oto"},
    "stop filled": STOP | FILL,
    "stop replaced": STOP | {"status": "replaced", "replaced_by": "y", "replaced_at": "2026-12-22T15:00:09Z"},
    "the answer to a replace": STOP | {"status": "pending_new", "replaces": "y"},
    "a status nobody knows": {"status": "a_new_word"},
    "numbers": {"qty": 1, "filled_qty": 0, "status": "new"},
    "numbers, filled": {"qty": 1, "filled_qty": 1, "status": "filled"},
    "numbers with a point": {"qty": 1.0, "filled_qty": "1.0", "status": "filled"},
}
WAYS = pytest.mark.parametrize("way", ["get", "get_by_client_id", "place"])


@WAYS
@pytest.mark.parametrize("answer", list(GOOD))
def test_lo22_a_good_answer_is_read_as_it_was(answer: str, way: str) -> None:
    body = LIMIT_BUY | GOOD[answer]
    o = _reads(body, way)
    assert o == parse_order(json.loads(json.dumps(body)))
    assert (o.id, o.status) == ("x", body["status"]) and (o.qty, o.filled_qty) == (
        int(float(body["qty"])),
        int(float(body["filled_qty"])),
    )


MORE = {"negative": "-1", "NaN": "NaN", "Infinity": "Infinity", "true": True, "a list": ["1"]}


@WAYS
@pytest.mark.parametrize(
    "half", [*HALF, *(f"filled {m}" for m in MORE), *(f"qty {m}" for m in MORE), "qty 0", "a notional and no qty"]
)
def test_lo22_one_order_that_does_not_say_how_it_stands_and_its_lots_is_no_order(half: str, way: str) -> None:
    """An order for an amount of money has `notional` and no `qty`. This service sends none: asked for, it is no order. The
    read by the broker's id alone does not ask for `qty`."""
    body = {**LIMIT_BUY, "status": "new"}
    key, _, what = half.partition(" ")
    if half in HALF:
        body = HALF[half](body)
    elif half == "a notional and no qty":
        body |= {"notional": "100", "qty": None}
    else:
        body["filled_qty" if key == "filled" else "qty"] = "0" if what == "0" else MORE[what]
    if way == "get" and "qty" in half:
        assert _reads(body, way) == parse_order(json.loads(json.dumps(body)))
        return
    with pytest.raises(TransportError) as e:
        _reads(body, way)
    another = way == "get" and key == "id"  # not the id that was asked for (LO-5)
    assert str(e.value) == ("BAD_JSON" if way == "place" else "ANOTHER_ORDER" if another else "BAD_ORDER")


@pytest.mark.parametrize("by", ["the list", "the stream"])
@pytest.mark.parametrize("half", list(HALF))
def test_lo22_the_order_list_and_the_stream_take_such_a_row_as_they_did(half: str, by: str) -> None:
    """The check is for one order alone: a row of a list is kept, and so are the rows beside it."""
    odd = HALF[half]({**LIMIT_BUY, "status": "new"})
    if by == "the stream":
        u = parse_update({"event": "fill", "order": odd, "price": "2", "qty": "1"})
        assert u is not None and u.order == parse_order(odd)
        return
    good = {**LIMIT_BUY, "id": "y", "client_order_id": "ours-2", "status": "new"}
    real = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.PAPER,
        transport=httpx.MockTransport(lambda _q: httpx.Response(200, content=json.dumps([odd, good]))),
    )
    assert list(real.open_orders()) == [parse_order(odd), parse_order(good)]
