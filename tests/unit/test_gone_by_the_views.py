"""When the views alone may say that a stop has ended, one lot each (LO-12): two in a row, an old 404 counts no longer,
and a stop whose send got no answer may still arrive. With them a buy told filled without its price, a buy that
waits, and a read after a cancel that raises. Through the real adapter's reads."""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, is_stop, opened, polls
from unit.test_two_stops import Watched, resting


def _bought(tmp_path: Path) -> tuple[Rig, Trade]:
    """A buy of one lot that rests at the broker, not filled."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300, ttl=600)
    assert r.submit(doc).status == "accepted"
    return r, r.trade(doc)


def _sells(r: Rig) -> list[Any]:
    return [x for x in r.b.orders.values() if x.side == "sell" and x.type == "limit"]


@pytest.mark.parametrize("between", ["listed", "lot held"])
@pytest.mark.parametrize("asked", [False, True])
def test_lo12_views_that_show_the_stop_gone_every_other_time_do_not_end_it(
    tmp_path: Path, asked: bool, between: str
) -> None:
    """Its lookups answer 404 and the order history leaves it out. One view shows it gone and its lot free, the next
    lists it, or leaves it out but counts its lot as held, for 40 s. The same while an exit waits for its cancel, which
    stays pending."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    net, w, own, plain, turn = RealReads(r), Watched(r, lax=True), t.stop_broker_id, r.b.positions, [0]

    def hidden(kind: str) -> bool:
        return kind == "list" or (kind == "open" and (turn[0] % 2 == 1 or between == "lot held"))

    def change(kind: str, key: str, body: Any) -> Any:
        if kind in ("id", "cid"):
            return None
        return [x for x in body if x["id"] != own] if hidden(kind) else body

    def positions() -> Any:
        return [replace(p, qty_available=p.qty) if turn[0] % 2 else p for p in plain()]

    def pending(oid: str, **kw: Any) -> None:
        r.b.orders[oid].status = "pending_cancel"

    net.change, r.b.positions = change, positions  # type: ignore[method-assign]
    if asked:
        r.b.cancel = pending  # type: ignore[method-assign,assignment]
    start = r.clock()
    while (r.clock() - start).total_seconds() < 40:
        turn[0] += 1  # whatever is read in this turn is read of the same view
        if asked:
            r.submit(exit_intent(r))
        polls(r, 2, every=2.0)
    assert turn[0] >= 15 and w.tries == [] and _sells(r) == [] and t.stop_broker_id == own


def test_lo12_an_old_404_of_a_stop_that_was_read_resting_since_counts_no_longer(tmp_path: Path) -> None:
    """Its lookup answers 404 once, then that it rests. Then nothing answers for it, and for 10 s the views leave it out
    and call its lot free: that is too short to end a stop nobody said is gone."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    net, w, own, plain = RealReads(r), Watched(r, lax=True), t.stop_broker_id, r.b.positions
    told: list[str] = []

    def change(kind: str, key: str, body: Any) -> Any:
        if kind == "id" and key == own:
            told.append("404" if not told else "rests")
            return None if len(told) == 1 else body
        return [x for x in body if x["id"] != own] if kind in ("open", "list") else body

    net.change = change
    polls(r, 60, every=2.0, until=lambda: "rests" in told)
    assert told[:2] == ["404", "rests"] and w.tries == []
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    r.b.positions = lambda: [replace(p, qty_available=p.qty) for p in plain()]  # type: ignore[method-assign]
    polls(r, 10, every=2.0)
    assert w.tries == [] and t.stop_broker_id == own and resting(r) == [1]


def test_lo12_a_stop_whose_send_got_no_answer_may_still_arrive_for_20_s(tmp_path: Path) -> None:
    """No lookup, list or view knows the stop. An exit asked 5 s after its send sells nothing. The stop arrives 15 s
    after its send: it is found and cancelled, and the lot is sold once."""
    r, t = _bought(tmp_path)
    net, plain, sent = RealReads(r), r.b.place, list[tuple[dt.datetime, OrderRequest]]()

    def place(req: OrderRequest) -> Any:
        if is_stop(req) and not sent:
            sent.append((r.clock(), req))
            raise TransportError("timeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 10, every=2.0, until=lambda: bool(sent))
    at, req = sent[0]
    late: list[str] = []

    def since() -> float:
        return (r.clock() - at).total_seconds()

    def arrives() -> None:
        if not late and since() >= 15:
            late.append(plain(req).id)

    r.clock.on_sleep.append(arrives)
    r.fill_sells_when_sleeping(OCC)
    polls(r, 5, every=2.5)
    while since() < 60 and t.active:
        r.submit(exit_intent(r))
        if since() < 15:
            assert _sells(r) == []
        polls(r, 2, every=2.0)
    assert late and r.b.orders[late[0]].status == "canceled" and net.calls
    assert t.state == "closed" and sum(x.filled for x in _sells(r)) == 1 and r.b.held_qty(OCC) == 0


def test_lo12_a_buy_told_filled_without_its_price_has_its_stop_once_the_order_list_shows_it(tmp_path: Path) -> None:
    """The process ends right after the stream told it, so the next one has the fill on record without its price."""
    r, t = _bought(tmp_path)
    r.gw.on_stream_state(True)
    r.b.fill(t.entry_cid, "2.00")
    told = replace(r.b.view(r.b.rec(t.entry_cid)), filled_avg_price=None)
    r.gw.on_trade_update(TradeUpdate("fill", told, None, 1, 1, "x", ""))
    r.restart()
    net = RealReads(r)
    net.dead = lambda kind, key: kind in ("id", "cid")
    polls(r, 10, every=2.0)
    t = r.oms.trades[t.trade_id]
    assert resting(r) == [1] and t.held == 1
    # by the start's own search (FX-4): with a lot held the list is not asked again for the fill's price (FP-2)
    assert [c[1] for c in net.calls].count("list") == 1


def test_lo12_a_buy_that_waits_unfilled_is_no_lot_without_a_stop(tmp_path: Path) -> None:
    r, t = _bought(tmp_path)
    RealReads(r)
    polls(r, 60, every=2.0)
    assert t.held == 0 and not [p for p in r.pages if p.startswith("NO_STOP_ORDER_UNKNOWN")]


def test_lo12_a_read_after_a_cancel_that_raises_is_one_trades_failure(tmp_path: Path) -> None:
    """With no view the stop's cancel is followed by its id. An error there is paged, and the poll goes on."""
    r, _ = opened(tmp_path)

    def dead() -> Any:
        raise TransportError("http 503")

    def breaks(t: Trade) -> None:
        raise OSError("disk full")

    r.b.account = dead  # type: ignore[method-assign]
    r.oms.follow_cancel = breaks  # type: ignore[method-assign]
    polls(r, 4, every=2.0)
    assert "TRADE_SYNC_FAILED" in r.pages


def test_lo17_a_trade_whose_settling_fails_still_has_its_cancel_followed(tmp_path: Path) -> None:
    """With no view the read of a stop by its id is all that tells that its cancel landed: a failure in the step before
    does not take it away, and each is paged."""
    r, t = opened(tmp_path)
    followed: list[str] = []

    def dead() -> Any:
        raise TransportError("http 503")

    def breaks(*_: Any) -> None:
        raise OSError("disk full")

    r.b.account = dead  # type: ignore[method-assign]
    r.oms.settle_lost = breaks  # type: ignore[method-assign,assignment]
    r.oms.follow_cancel = lambda t: followed.append(t.trade_id)  # type: ignore[method-assign]
    polls(r, 4, every=2.0)
    assert len(followed) >= 2 and set(followed) == {t.trade_id} and "TRADE_SYNC_FAILED" in r.pages


def _cancel_lost(r: Rig, own: str, lands: bool) -> list[str]:
    """The answer to every cancel of the stop is lost: on the way there, or on the way back."""
    plain, asked = r.b.cancel, list[str]()

    def cancel(oid: str, **kw: Any) -> None:
        if oid != own:
            return plain(oid, **kw)
        asked.append(oid)
        if lands:
            r.b._cancel_now(r.b.orders[oid])
        raise TransportError("ReadTimeout")

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    return asked


@pytest.mark.parametrize("lands", [False, True])
def test_lo15_a_cancel_whose_answer_was_lost_is_no_cancel_for_the_views(tmp_path: Path, lands: bool) -> None:
    """A stop move asks for the cancel and hears nothing. From then on no lookup answers, and for 20 s the views leave the stop out and
    call its lot free. When the cancel never arrived the stop rests on: no second one beside it. When it did, the lot
    has its stop back within 40 s."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    net, w, own, plain = RealReads(r), Watched(r, lax=True), t.stop_broker_id, r.b.positions
    asked = _cancel_lost(r, own, lands)
    net.dead = lambda kind, key: bool(asked) and kind in ("id", "cid", "list")
    r.quotes.set(OCC, "1.98", "2.00")
    r.submit(r.intent("protect", engine=ENGINE, option=True, stop=1.7, reason="TRAIL"))
    assert asked
    short = [True]
    net.change = lambda kind, key, body: [x for x in body if x["id"] != own] if short[0] and kind == "open" else body
    r.b.positions = lambda: [replace(p, qty_available=p.qty) if short[0] else p for p in plain()]  # type: ignore[method-assign]
    polls(r, 20, every=2.0)
    assert w.tries == []
    if lands:
        assert polls(r, 20, every=2.0, until=lambda: resting(r) == [1]) <= 20 and resting(r) == [1]
    else:
        short[0] = False
        polls(r, 20, every=2.0)
        assert resting(r) == [1] and t.stop_broker_id == own
    assert w.tries == [] and w.over == 0
