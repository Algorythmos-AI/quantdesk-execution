"""An option's buy that fills after the last whole view gets its first stop from the buy's own answer (LO-11): one read
of the account that dies alone may not leave a lot without a stop for as long as it is dead. Through the real adapter's
reads, with a broker that refuses a sell beyond the free lots (strict) and with one that takes it (lax)."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from unit.test_t1_t2_exit_and_restart import ENGINE, polls
from unit.test_two_stops import Watched, resting

LAX = pytest.mark.parametrize("lax", [False, True])


def _dies(r: Rig, read: str) -> Callable[[], None]:
    """The read gets no answer from now on. Returned: what makes it answer again."""
    plain, dead = getattr(r.b, read), [True]

    def call() -> Any:
        if dead[0]:
            raise TransportError("http 503")
        return plain()

    setattr(r.b, read, call)
    return lambda: dead.__setitem__(0, False)


def _buys(tmp_path: Path, qty: int, lax: bool, views: int = 2) -> tuple[Rig, Trade, Rec, Watched, RealReads]:
    """A buy that rests, seen unfilled by `views` whole views."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    r.quotes.set(OCC, "1.98", "2.00")
    r.submit(r.intent(engine=ENGINE, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=300 * qty, ttl=600))
    t = next(iter(r.oms.trades.values()))
    net, w = RealReads(r), Watched(r, lax)
    for _ in range(views):
        polls(r, 2, every=2.0)
    return r, t, r.b.orders[r.b.by_cid[t.entry_cid]], w, net


@LAX
@pytest.mark.parametrize("views", [0, 2])
@pytest.mark.parametrize("seconds", [20, 60, 300])
@pytest.mark.parametrize("read", ["account", "positions"])
def test_lo11_a_buy_that_fills_while_one_read_is_dead_has_its_stop_at_once(
    tmp_path: Path, read: str, seconds: int, views: int, lax: bool
) -> None:
    r, t, buy, w, _ = _buys(tmp_path, 1, lax, views)
    again = _dies(r, read)
    polls(r, 2, every=2.0)
    r.b.fill(buy.id, "2.00")
    assert polls(r, 10, until=lambda: resting(r) == [1], every=2.0) <= 4 and resting(r) == [1]
    polls(r, seconds, every=2.0)
    again()
    polls(r, 40, every=2.0)
    assert resting(r) == [1] and w.over == 0 and w.tries == [] and t.held == 1 and t.rerests == 0


@LAX
def test_lo11_a_buy_filled_in_part_has_a_stop_for_what_it_filled(tmp_path: Path, lax: bool) -> None:
    r, t, buy, w, _ = _buys(tmp_path, 3, lax)
    again = _dies(r, "positions")
    r.b.fill(buy.id, "2.00", 1)
    polls(r, 10, every=2.0)
    assert resting(r) == [1] and t.held == 1
    again()
    polls(r, 40, every=2.0)
    assert resting(r) == [1] and w.over == 0 and w.tries == []


@LAX
def test_lo11_lots_that_were_gone_before_the_last_view_get_no_stop(tmp_path: Path, lax: bool) -> None:
    """The buy filled and somebody else sold the lot, then came the last whole view: it neither lists the buy nor shows
    a lot. Only then is the buy's fill known."""
    r, t, buy, w, net = _buys(tmp_path, 1, lax)
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    r.b.fill(buy.id, "2.00")
    r.b.pos.pop(OCC)
    polls(r, 2, every=2.0)
    assert t.held == 0
    _dies(r, "account")
    net.dead = lambda kind, key: False
    polls(r, 60, every=2.0, until=lambda: t.held == 1)
    polls(r, 20, every=2.0)
    assert t.held == 1 and resting(r) == [] and w.tries == [] and w.over == 0


@LAX
def test_lo11_a_whole_view_that_reads_flat_still_waits(tmp_path: Path, lax: bool) -> None:
    """The stream tells the fill, and the whole views after it lag: the buy listed with nothing filled, and no lot."""
    r, t, buy, w, _ = _buys(tmp_path, 1, lax)
    plain, listed, flat = r.b.positions, r.b.open_orders, [True]
    before = listed()
    r.b.positions = lambda: [] if flat[0] else plain()  # type: ignore[method-assign]
    r.b.open_orders = lambda: before if flat[0] else listed()  # type: ignore[method-assign]
    r.b.fill(buy.id, "2.00")
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(buy), None, 1, 1, "x", ""))
    polls(r, 20, every=2.0)
    assert t.held == 1 and resting(r) == [] and w.tries == []
    flat[0] = False
    polls(r, 4, every=2.0)
    assert resting(r) == [1]


def test_lo11_a_refused_stop_uses_up_no_try_and_is_asked_again_every_four_seconds(tmp_path: Path) -> None:
    r, t, buy, _, _ = _buys(tmp_path, 1, lax=False)
    plain, asked, no = r.b.place, list[float](), [True]

    def place(req: Any) -> Any:
        if req.side == "sell":
            asked.append(r.clock().timestamp())
            if no[0]:
                raise BrokerRejected(403, "no lots")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    again = _dies(r, "positions")
    r.b.fill(buy.id, "2.00")
    polls(r, 60, every=2.0)
    assert 4 <= len(asked) <= 8 and all(b - a >= 4 for a, b in itertools.pairwise(asked))
    assert t.rerests == 0 and not t.protect_given_up and t.state == "open" and t.exit_cids == []
    no[0] = False
    again()
    polls(r, 6, every=2.0)
    assert resting(r) == [1]


def test_lo11_the_stream_alone_tells_the_fill(tmp_path: Path) -> None:
    r, t, buy, w, net = _buys(tmp_path, 1, lax=False)
    r.gw.on_stream_state(True)
    _dies(r, "account")
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    r.b.fill(buy.id, "2.00")
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(buy), None, 1, 1, "x", ""))
    assert polls(r, 10, until=lambda: resting(r) == [1], every=2.0) <= 4
    assert resting(r) == [1] and w.tries == [] and t.rerests == 0


def test_lo11_no_stop_beside_another_trade_on_the_symbol(tmp_path: Path) -> None:
    """Its lots cannot be told from the other trade's: the next whole view decides, as before."""
    r, t, buy, w, _ = _buys(tmp_path, 1, lax=False)
    r.oms.trades["other"] = Trade(**{**vars(t), "trade_id": "other", "state": "entering", "notes": []})
    _dies(r, "account")
    r.b.fill(buy.id, "2.00")
    polls(r, 20, every=2.0)
    assert t.held == 1 and resting(r) == [] and w.tries == []
