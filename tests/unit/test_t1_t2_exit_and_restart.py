"""T1 and T2 of the 24 Dec 2026 review (quantdesk-infra, docs/handover).

T1: an exit the gateway accepted but could not send at once must go out once the reason has passed, bound to its own
    trade, with no second request from the engine.
T2: a sell or a stop the broker accepted just before the process died must still belong to its trade in the next
    process, so that its fill is booked and Kill 3 can close what is left.

The trade is the desk's own: one option contract of `options_clone`. The tests named `guard_` pass without the fix: they
hold what a careless fix would break (a sell of another trade's lots, a second sell, a position left without a stop).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
POLL_S = 5.0


class ProcessDied(BaseException):
    """The process ends here: nothing in the gateway may catch it."""


def bought(r: Rig) -> int:
    return sum(f.qty for f in r.b.fill_log if f.side == "buy")


def sold(r: Rig) -> int:
    return sum(f.qty for f in r.b.fill_log if f.side == "sell")


def option_entry(r: Rig, qty: int = 1, reason: str = "SETUP") -> Trade:
    """An armed option entry, filled, with its stop resting."""
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=100 + 200 * qty, reason=reason)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    assert t.state == "open" and t.held == qty and len(r.b.resting_stops(OCC)) == 1
    return t


def opened(tmp_path: Path, qty: int = 1) -> tuple[Rig, Trade]:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    return r, option_entry(r, qty)


def polls(r: Rig, seconds: float, until: Callable[[], bool] = lambda: False) -> float:
    """The gateway's own polls, one every POLL_S, for `seconds` or until `until` holds. Never sold more than bought."""
    start = r.clock()
    while (r.clock() - start).total_seconds() < seconds and not until():
        r.clock.sleep(POLL_S)
        q = r.quotes.q.get(OCC)
        if q is not None:
            q["ts"] = None  # the market goes on quoting
        r.beat()
        r.gw.poll()
        assert r.b.held_qty(OCC) >= 0 and sold(r) <= bought(r)
    return (r.clock() - start).total_seconds()


def exit_intent(r: Rig, kind: str = "exit", qty: int = 1) -> dict[str, Any]:
    return r.intent(
        kind, engine=ENGINE, option=True, qty=qty, limit=1.9, stop=None, reason="TIME" if kind == "exit" else "EOD"
    )


# ---- T1: an exit that could not go out at once --------------------------------------------------------------------
def _halt(r: Rig) -> Callable[[], None]:
    r.quotes.set(OCC, "1.98", "2.00", halt_state="halted")
    return lambda: r.quotes.set(OCC, "1.98", "2.00")


def _halt_unknown(r: Rig) -> Callable[[], None]:
    r.quotes.set(OCC, "1.98", "2.00", halt_state="unknown")
    return lambda: r.quotes.set(OCC, "1.98", "2.00")


def _position_read_fails(r: Rig) -> Callable[[], None]:
    real = r.b.position

    def fails(symbol: str) -> Any:
        r.b.fail_reads = 1
        return real(symbol)

    r.b.position = fails  # type: ignore[method-assign]

    def over() -> None:
        r.b.position = real  # type: ignore[method-assign]

    return over


def _stop_cancel_is_slow(r: Rig) -> Callable[[], None]:
    r.b.slow_cancel = True

    def over() -> None:
        r.b.slow_cancel = False
        r.b.settle()

    return over


CAUSES = {
    "halted": _halt,
    "halt-state-unknown": _halt_unknown,
    "position-read-failed": _position_read_fails,
    "stop-cancel-not-confirmed": _stop_cancel_is_slow,
}


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("cause", list(CAUSES))
def test_t1_an_accepted_exit_that_could_not_go_out_is_sent_once_its_reason_has_passed(
    tmp_path: Path, cause: str, kind: str
) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    over = CAUSES[cause](r)
    res = r.submit(exit_intent(r, kind))
    assert res.status == "accepted" and res.detail["flat"] is False and sold(r) == 0  # taken, and nothing sold yet
    over()
    polls(r, 120, until=lambda: t.state == "closed")
    assert r.b.held_qty(OCC) == 0 and t.state == "closed" and sold(r) == 1
    assert r.b.working(OCC) == []


@pytest.mark.parametrize("cause", list(CAUSES))
def test_guard_t1_the_same_exit_asked_after_the_reason_has_passed_closes_the_trade(tmp_path: Path, cause: str) -> None:
    """The control of the test above: once the reason is over, nothing in the rig holds a sell back."""
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    CAUSES[cause](r)()
    r.submit(exit_intent(r))
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and sold(r) == 1


def test_t1_a_deferred_exit_outlives_a_restart(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    assert r.submit(exit_intent(r)).status == "accepted"
    over()
    r.holder = "execution.serve.2"
    r.restart()
    r.fill_sells_when_sleeping(OCC)
    polls(r, 300, until=lambda: r.b.held_qty(OCC) == 0)
    assert r.b.held_qty(OCC) == 0 and r.oms.trades[t.trade_id].state == "closed" and sold(r) == 1


def test_t1_a_deferred_exit_sells_only_the_lots_its_trade_still_holds(tmp_path: Path) -> None:
    """An exit of two contracts is held by a halt; the stop sells one of them meanwhile. Only the other is sold."""
    r, t = opened(tmp_path, qty=2)
    over = _halt(r)
    assert r.submit(exit_intent(r, qty=2)).status == "accepted"
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50", qty=1)
    polls(r, 5)
    assert t.held == 1 and sold(r) == 1
    placed = set(r.b.orders)
    over()
    r.fill_sells_when_sleeping(OCC)
    polls(r, 120, until=lambda: t.state == "closed")
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and sold(r) == 2
    assert [o.qty for i, o in r.b.orders.items() if i not in placed and o.type == "limit"] == [1]


def test_guard_t1_a_deferred_exit_never_sells_a_newer_trade_in_the_same_contract(tmp_path: Path) -> None:
    """The first trade's exit is held by a halt, then its stop fills. A second trade opens in the same contract."""
    r, t = opened(tmp_path)
    over = _halt(r)
    assert r.submit(exit_intent(r)).status == "accepted"
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    polls(r, 5)
    assert t.state == "closed"
    over()
    t2 = option_entry(r, reason="SETUP2")
    assert t2.trade_id != t.trade_id
    r.fill_sells_when_sleeping(OCC)
    polls(r, 180)
    assert t2.state == "open" and t2.held == 1 and r.b.held_qty(OCC) == 1
    assert len(r.b.resting_stops(OCC)) == 1


# ---- T2: the process dies just after the broker accepted an order ----------------------------------------------------
def die_after_accept(r: Rig, wanted: Callable[[OrderRequest], bool], when: str) -> None:
    """The process ends right after the broker took the first order `wanted`: `unanswered`, before the broker's answer
    is in the outbox; `answered`, once it is, and before the trade's own file names the order."""
    if when == "unanswered":
        place = r.b.place

        def dies(req: OrderRequest) -> Any:
            o = place(req)
            if wanted(req):
                r.b.place = place  # type: ignore[method-assign]
                raise ProcessDied
            return o

        r.b.place = dies  # type: ignore[method-assign]
        return
    send = r.sender.send

    def sends(kind: str, intent_id: str, engine: str, req: OrderRequest, **kw: Any) -> Any:
        leg = send(kind, intent_id, engine, req, **kw)
        if wanted(req):
            raise ProcessDied
        return leg

    r.sender.send = sends  # type: ignore[method-assign]


def next_process(r: Rig) -> None:
    """A new process under a new holder id, as in production: it may write only once the old lease has run out."""
    r.holder = "execution.serve.2"
    r.restart()


def is_sell(req: OrderRequest) -> bool:
    return req.side == "sell" and req.type == "limit"


def is_stop(req: OrderRequest) -> bool:
    return req.side == "sell" and req.type in ("stop", "stop_limit")


WHEN = ["unanswered", "answered"]


def died_in_exit(tmp_path: Path, when: str, kind: str = "exit") -> tuple[Rig, str]:
    """One contract; its exit's sell was accepted by the broker, still works, and the process that sent it is gone."""
    r, t = opened(tmp_path)
    die_after_accept(r, is_sell, when)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, kind))
    assert [x.type for x in r.b.working(OCC)] == ["limit"]
    next_process(r)
    return r, t.trade_id


def died_in_protect(tmp_path: Path, when: str) -> tuple[Rig, str]:
    """One contract, just filled; its stop was accepted by the broker, and the process that sent it is gone."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    die_after_accept(r, is_stop, when)
    with pytest.raises(ProcessDied):
        r.gw.poll()
    assert len(r.b.resting_stops(OCC)) == 1
    next_process(r)
    return r, doc["intent_id"]


@pytest.mark.parametrize("when", WHEN)
def test_t2_the_fill_of_a_sell_sent_just_before_a_crash_closes_its_trade(tmp_path: Path, when: str) -> None:
    r, tid = died_in_exit(tmp_path, when)
    r.b.fill(r.b.working(OCC)[0].id, "1.90")
    polls(r, 240, until=lambda: r.oms.trades[tid].state == "closed")
    t = r.oms.trades[tid]
    assert t.state == "closed" and t.held == 0 and sold(r) == 1


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("when", WHEN)
def test_t2_kill_3_closes_a_trade_whose_sell_was_sent_just_before_a_crash(tmp_path: Path, when: str, kind: str) -> None:
    """With `exit` this passes without the fix: Kill 3 cancels a working sell of kind `exit` by its own outbox, link or
    no link (kill/controller.py). A sell of kind `flatten` is not in that list."""
    r, tid = died_in_exit(tmp_path, when, kind)
    r.quotes.set(OCC, "1.50", "1.55")  # the old sell's price is gone: it has to be replaced
    polls(r, 150)
    r.kill(3)
    bid_fills(r, "1.50")
    polls(r, 120, until=lambda: r.b.held_qty(OCC) == 0)
    assert r.b.held_qty(OCC) == 0 and sold(r) == 1 and r.b.working(OCC) == []
    assert r.oms.trades[tid].state == "closed"


@pytest.mark.parametrize("when", WHEN)
def test_t2_a_stop_sent_just_before_a_crash_is_the_trades_own_stop(tmp_path: Path, when: str) -> None:
    r, tid = died_in_protect(tmp_path, when)
    polls(r, 180)
    (stop,) = r.b.resting_stops(OCC)  # one stop, not two
    assert r.oms.trades[tid].stop_broker_id == stop.id
    assert "unprotected" not in r.gw.latches.active(r.gw.ny_date())  # a position with a resting stop is protected


@pytest.mark.parametrize("when", WHEN)
def test_t2_kill_3_closes_a_trade_whose_stop_was_sent_just_before_a_crash(tmp_path: Path, when: str) -> None:
    r, tid = died_in_protect(tmp_path, when)
    polls(r, 180)
    r.kill(3)
    bid_fills(r, "1.98")
    polls(r, 120, until=lambda: r.b.held_qty(OCC) == 0)
    assert r.b.held_qty(OCC) == 0 and sold(r) == 1 and r.b.working(OCC) == []
    assert r.oms.trades[tid].state == "closed"


@pytest.mark.parametrize("when", WHEN)
def test_t2_the_fill_of_a_stop_sent_just_before_a_crash_closes_its_trade(tmp_path: Path, when: str) -> None:
    r, tid = died_in_protect(tmp_path, when)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    polls(r, 240, until=lambda: r.oms.trades[tid].state == "closed")
    assert r.oms.trades[tid].state == "closed" and r.oms.trades[tid].held == 0 and sold(r) == 1


def test_guard_t2_a_sell_the_broker_never_got_leaves_no_trade_without_a_stop(tmp_path: Path) -> None:
    """The process dies with the sell written down and never sent: its stop is already cancelled. The next process must
    rest a stop within 30 s of being allowed to write. The strict case: the old lease has run out at the restart, so
    waiting out the resolver's 120 s window for the lost sell (a naive relink) is too long."""
    r, t = opened(tmp_path)

    def dies(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r))
    assert r.b.working(OCC) == []  # nothing works for one held contract
    r.lease_store.rows["live-main"][2] = r.clock()
    next_process(r)
    polls(r, 30, until=r.lease.held)
    assert r.lease.held()
    waited = polls(r, 120, until=lambda: bool(r.b.working(OCC)))
    assert r.b.working(OCC) and waited <= 30
    assert r.oms.trades[t.trade_id].held == 1 and sold(r) == 0


def bid_fills(r: Rig, bid: str) -> None:
    """The market takes a working limit sell only when its limit is at or under the bid."""

    def take() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.limit is not None and x.limit <= type(x.limit)(bid):
                r.b.fill(x.id, bid)

    r.clock.on_sleep.append(take)
