"""T1 and T2 of the 24 Dec 2026 review (quantdesk-infra, docs/handover).

T1: an exit that could not go out at once must go out when the engine posts the same exit again (same id, same limit)
    after the reason has passed. Execution never sends an exit on its own timer: there is one re-sender, the engine.
T2: a sell or a stop the broker accepted just before the process died must still belong to its trade in the next
    process, so that its fill is booked and Kill 3 can close what is left.

The trade is the desk's own: one option contract of `options_clone`. The tests named `guard_` pass without the fix: they
hold what a careless fix would break (a sell of another trade's lots, a second sell, a position left without a stop).
The T1 tests look at what reaches the broker, not at how the gateway words its answer.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import itertools
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger
from quantdesk_core.clock import ET, to_utc_iso

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerError, BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.protect.orders import collared_sell_price
from quantdesk_execution.runtime import page_priority
from quantdesk_execution.types import AssetClass, OrderRequest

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


def polls(r: Rig, seconds: float, until: Callable[[], bool] = lambda: False, every: float = POLL_S) -> float:
    """The gateway's own polls, one `every` so many seconds, for `seconds` or until `until` holds. Never sold more than bought."""
    start = r.clock()
    while (r.clock() - start).total_seconds() < seconds and not until():
        r.clock.sleep(every)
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


def reposts(r: Rig, doc: dict[str, Any], seconds: float, until: Callable[[], bool] = lambda: False) -> None:
    """The engine posts the same exit again after every poll of the gateway, unchanged."""
    waited = 0.0
    while waited < seconds and not until():
        waited += polls(r, POLL_S)
        r.submit(dict(doc))
        assert sold(r) <= bought(r)


def sells_sent(r: Rig) -> list[Any]:
    """Every sell the broker was given but the resting stops."""
    return [o for o in r.b.orders.values() if o.side == "sell" and o.type not in ("stop", "stop_limit")]


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("cause", list(CAUSES))
def test_t1_a_held_back_exit_goes_out_when_it_is_posted_again_after_its_reason_has_passed(
    tmp_path: Path, cause: str, kind: str
) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    over = CAUSES[cause](r)
    doc = exit_intent(r, kind)
    r.submit(doc)
    reposts(r, doc, 15)
    assert sells_sent(r) == [] and sold(r) == 0
    over()
    reposts(r, doc, 120, until=lambda: t.state == "closed")
    assert r.b.held_qty(OCC) == 0 and t.state == "closed" and sold(r) == 1
    assert r.b.working(OCC) == []
    assert all(o.type == "limit" for o in sells_sent(r))  # never a market order
    if kind == "exit":  # its own limit; a flatten is priced by execution's own collars
        assert {str(o.limit) for o in sells_sent(r)} == {"1.90"}


@pytest.mark.parametrize("cause", list(CAUSES))
def test_guard_t1_execution_never_sends_a_held_back_exit_by_itself(tmp_path: Path, cause: str) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    over = CAUSES[cause](r)
    r.submit(exit_intent(r))
    over()
    polls(r, 120)
    assert sells_sent(r) == [] and t.state == "open" and len(r.b.resting_stops(OCC)) == 1


@pytest.mark.parametrize("cause", list(CAUSES))
def test_guard_t1_an_exit_asked_after_the_reason_has_passed_closes_the_trade(tmp_path: Path, cause: str) -> None:
    """The control: once the reason is over, nothing in the rig holds a sell back."""
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    CAUSES[cause](r)()
    r.submit(exit_intent(r))
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and sold(r) == 1


def test_t1_a_held_back_exit_posted_again_after_a_restart_goes_out(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    over()
    next_process(r)
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 300, until=lambda: r.b.held_qty(OCC) == 0)
    assert r.b.held_qty(OCC) == 0 and r.oms.trades[t.trade_id].state == "closed" and sold(r) == 1


def test_t1_a_held_back_exit_sells_only_the_lots_its_trade_still_holds(tmp_path: Path) -> None:
    """An exit of two contracts is held by a halt; the stop sells one of them meanwhile. Only the other is sold."""
    r, t = opened(tmp_path, qty=2)
    over = _halt(r)
    doc = exit_intent(r, qty=2)
    r.submit(doc)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50", qty=1)
    polls(r, 5)
    assert t.held == 1 and sold(r) == 1
    over()
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 120, until=lambda: t.state == "closed")
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and sold(r) == 2
    assert [o.qty for o in sells_sent(r)] == [1]


@pytest.mark.parametrize("restarted", [False, True])
def test_guard_t1_an_old_exit_never_sells_a_newer_trade_in_the_same_contract(tmp_path: Path, restarted: bool) -> None:
    """The first trade's exit is held by a halt, then its stop fills. A second trade opens in the same contract, and
    the first trade's exit is posted again and again."""
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    polls(r, 5)
    assert t.state == "closed"
    over()
    t2 = option_entry(r, reason="SETUP2")
    assert t2.trade_id != t.trade_id
    if restarted:
        next_process(r)
        polls(r, 130)
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 60)
    assert r.oms.trades[t2.trade_id].held == 1 and r.b.held_qty(OCC) == 1 and sells_sent(r) == []
    assert len(r.b.resting_stops(OCC)) == 1


@pytest.mark.parametrize("gone", ["stopped-out", "taken-by-hand", "session-over"])
def test_guard_t1_a_held_back_exit_that_is_no_longer_wanted_sends_nothing(tmp_path: Path, gone: str) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    if gone == "stopped-out":
        r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
        polls(r, 5)
        assert t.state == "closed"
    elif gone == "taken-by-hand":
        r.b.pos.pop(OCC)
    else:
        r.clock.t = r.clock.t.replace(hour=16, minute=1)
    over()
    for _ in range(5):
        r.submit(dict(doc))
        r.clock.sleep(POLL_S)
    assert sells_sent(r) == []


def test_guard_t1_posting_a_held_back_exit_again_does_not_fill_the_journal(tmp_path: Path) -> None:
    """Whatever the answer is called, one held-back exit leaves at most one refusal row while its reason stays."""
    r, _ = opened(tmp_path)
    _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    reposts(r, doc, 60)
    rows = [x for x in r.journal.records() if x.get("event") == "rejected" and x["intent_id"] == doc["intent_id"]]
    assert len(rows) <= 1


def _record(r: Rig, doc: dict[str, Any]) -> dict[str, Any]:
    view = r.gw.intent_view(doc["intent_id"], ENGINE)
    assert view is not None
    return view


def test_t1_an_exit_whose_sell_never_reached_the_broker_has_ended(tmp_path: Path) -> None:
    """Its leg settles ABSENT. Read as `working`, the engine would wait for it for ever and never send the next."""
    r, t = opened(tmp_path)

    def lost(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            r.b.fail_next_place = "never_arrived"

    r.b.on_place.append(lost)
    doc = exit_intent(r)
    r.submit(doc)
    polls(r, 200)
    view = _record(r, doc)
    assert [x["state"] for x in view["legs"]] == ["absent"] and t.held == 1
    assert view["state"] == "done"


def test_t1_an_exit_refused_then_sent_is_not_refused_again_after_a_restart(tmp_path: Path) -> None:
    """Read as refused for a passing reason, the engine would post the same limit for ever and never widen its collar."""
    r, _ = opened(tmp_path)
    doc = exit_intent(r)
    view, usable = r.gw._view, r.gw._snapshot_usable
    r.gw._view, r.gw._snapshot_usable = lambda: None, lambda: False  # type: ignore[method-assign]
    assert r.submit(doc).codes == ["BROKER_UNREADABLE"]
    r.gw._view, r.gw._snapshot_usable = view, usable  # type: ignore[method-assign]
    r.submit(doc)
    assert len(sells_sent(r)) == 1 and _record(r, doc)["status"] == "accepted"  # it went out and ended unfilled
    next_process(r)
    polls(r, 130)
    assert _record(r, doc)["status"] != "refused"


def held_then_replaced(tmp_path: Path) -> tuple[Rig, Trade, dict[str, Any], dict[str, Any], Callable[[], None]]:
    """An exit is held by a halt, and the engine's forced close, a flatten, has taken its place. Still halted."""
    r, t = opened(tmp_path)
    over = _halt(r)
    old, forced = exit_intent(r), exit_intent(r, "flatten")
    r.submit(old)
    r.submit(forced)
    assert sells_sent(r) == []
    return r, t, old, forced, over


@pytest.mark.parametrize("fills", [True, False])
@pytest.mark.parametrize("order", ["old-first", "forced-first"])
def test_t1_a_forced_close_and_the_exit_it_replaced_make_one_sell(tmp_path: Path, order: str, fills: bool) -> None:
    """Both are posted in the same instant, just after the halt."""
    r, t, old, forced, over = held_then_replaced(tmp_path)
    over()
    if fills:
        r.fill_sells_when_sleeping(OCC)
    for doc in (old, forced) if order == "old-first" else (forced, old):
        r.submit(dict(doc))
    (sell,) = sells_sent(r)
    assert _record(r, old)["legs"] == [] and [x["broker_order_id"] for x in _record(r, forced)["legs"]] == [sell.id]
    assert (t.held, sold(r), t.state) == ((0, 1, "closed") if fills else (1, 0, "open"))


@pytest.mark.parametrize("order", ["old-first", "forced-first"])
def test_guard_t1_two_exits_first_posted_in_the_same_instant_make_one_sell(tmp_path: Path, order: str) -> None:
    """Neither was held: the second finds the first one's sell filled, or ended."""
    r, _ = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    docs = [exit_intent(r), exit_intent(r, "flatten")]
    for doc in docs if order == "old-first" else docs[::-1]:
        r.submit(doc)
    assert len(sells_sent(r)) == 1 and sold(r) == 1 and r.b.held_qty(OCC) == 0


@pytest.mark.parametrize("restarted", [False, True])
def test_t1_a_replaced_exit_never_runs_again(tmp_path: Path, restarted: bool) -> None:
    """The forced close's sell went out and ended unfilled. The old exit is posted again: nothing more is sent."""
    r, t, old, forced, over = held_then_replaced(tmp_path)
    over()
    r.submit(dict(forced))
    assert len(sells_sent(r)) == 1 and t.state == "open"
    if restarted:
        next_process(r)
        polls(r, 130)
    reposts(r, old, 60)
    assert len(sells_sent(r)) == 1 and len(r.b.resting_stops(OCC)) == 1


def test_t1_the_old_exit_sends_nothing_while_the_forced_closes_sell_is_unresolved(tmp_path: Path) -> None:
    r, t, old, forced, over = held_then_replaced(tmp_path)
    over()

    def lost(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            r.b.fail_next_place = "never_arrived"

    r.b.on_place.append(lost)
    r.submit(dict(forced))
    legs = [x for x in r.sender.ob.legs.values() if x.kind in ("exit", "flatten")]
    assert len(legs) == 1 and legs[0].unresolved
    for _ in range(3):
        r.submit(dict(old))
        r.submit(dict(forced))
    assert len([x for x in r.sender.ob.legs.values() if x.kind in ("exit", "flatten")]) == 1 and t.held == 1


def test_t1_a_flatten_posted_again_while_held_goes_out_at_the_first_collar(tmp_path: Path) -> None:
    """The collar never widens while nothing has been sent."""
    r, _ = opened(tmp_path)
    over = _position_read_fails(r)
    doc = exit_intent(r, "flatten")
    r.submit(doc)
    reposts(r, doc, 30)
    assert sells_sent(r) == []
    over()
    r.submit(dict(doc))
    q = r.quotes.quote(OCC, True)
    assert q is not None
    want = collared_sell_price(q, r.oms.cfg.flatten_collars_pct[0], AssetClass.OPTION)
    assert [o.limit for o in sells_sent(r)] == [want]


def test_guard_t1_executions_own_collars_widen_poll_by_poll_also_while_nothing_is_sent(tmp_path: Path) -> None:
    """Kill 3 with its sells held for three polls: the fourth try goes out at the widest collar, as before T1."""
    r, t = opened(tmp_path)
    over = _position_read_fails(r)
    r.kill(3)
    polls(r, 300, until=lambda: t.flatten_attempts >= 3)
    assert t.flatten_attempts == 3 and sells_sent(r) == []
    over()
    polls(r, 60, until=lambda: bool(sells_sent(r)))
    q = r.quotes.quote(OCC, True)
    assert q is not None and len(r.oms.cfg.flatten_collars_pct) == 3
    want = collared_sell_price(q, r.oms.cfg.flatten_collars_pct[-1], AssetClass.OPTION)
    assert sells_sent(r)[0].limit == want


def test_t1_an_exit_whose_trade_has_closed_is_answered_no_trade_and_journals_nothing(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    polls(r, 5)
    assert t.state == "closed"
    for _ in range(3):
        assert r.submit(dict(doc)).codes == ["NO_TRADE"]
    assert _record(r, doc)["codes"] == ["NO_TRADE"]
    assert not [x for x in r.journal.records() if x.get("event") == "rejected"]


def test_guard_t1_an_exit_left_untied_by_a_crash_never_sells_a_newer_trade(tmp_path: Path) -> None:
    """The process died after the intent was journalled and before it was tied to its trade."""
    r, t = opened(tmp_path)
    doc = exit_intent(r)
    r.gw._manage = _dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(doc)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    next_process(r)
    polls(r, 130)
    assert r.oms.trades[t.trade_id].state == "closed"
    t2 = option_entry(r, reason="SETUP2")
    reposts(r, doc, 30)
    assert t2.held == 1 and sells_sent(r) == []


def _dies(intent: dict[str, Any]) -> Any:
    raise ProcessDied


def _untied(root: Path, created_at: str | None = None) -> tuple[Rig, Trade, dict[str, Any]]:
    """An exit of the first trade, left untied by a crash; that trade closes by its stop, and a second trade opens in
    the same contract. `created_at`: what the engine's own clock wrote on the exit."""
    r, t = opened(root)
    doc = exit_intent(r)
    doc["created_at"] = created_at or doc["created_at"]  # not one of the exit's terms: its id stands
    r.gw._manage = _dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(doc)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    next_process(r)
    polls(r, 130)
    assert r.oms.trades[t.trade_id].state == "closed"
    return r, option_entry(r, reason="SETUP2"), doc


@pytest.mark.parametrize("ahead_s", [0, 1, 300])
def test_t1_the_engines_clock_never_ties_an_old_exit_to_a_newer_trade(tmp_path: Path, ahead_s: int) -> None:
    """The exit says it was made `ahead_s` after the newer trade's entry was sent. It was received long before it."""
    _, t2, _ = _untied(tmp_path / "a")
    made = dt.datetime.fromisoformat(t2.entry_sent_at) + dt.timedelta(seconds=ahead_s)
    r, t2, doc = _untied(tmp_path / "b", to_utc_iso(made))
    assert (dt.datetime.fromisoformat(doc["created_at"]) - dt.datetime.fromisoformat(t2.entry_sent_at)) == (
        dt.timedelta(seconds=ahead_s)
    )
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 30)
    assert r.submit(dict(doc)).codes == ["NO_TRADE"]
    assert t2.held == 1 and sells_sent(r) == []


def test_t1_an_engine_clock_that_is_behind_never_loses_its_own_trades_exit(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    doc = exit_intent(r)
    doc["created_at"] = to_utc_iso(dt.datetime.fromisoformat(t.entry_sent_at) - dt.timedelta(seconds=1))
    r.gw._manage = _dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(doc)
    next_process(r)
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 200, until=lambda: r.b.held_qty(OCC) == 0)
    assert r.oms.trades[t.trade_id].state == "closed" and len(sells_sent(r)) == 1


def test_t1_an_untied_exit_whose_receipt_is_not_known_is_tied_to_nothing(tmp_path: Path) -> None:
    """The entry's own record is gone from the journal: which came first cannot be told."""
    r, t = opened(tmp_path)
    doc = exit_intent(r)
    r.gw._manage = _dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(doc)
    next_process(r)
    del r.gw.intents[t.trade_id]
    reposts(r, doc, 200)
    assert r.submit(dict(doc)).codes == ["NO_TRADE"]
    assert sells_sent(r) == [] and len(r.b.resting_stops(OCC)) == 1


def test_t1_an_exit_left_untied_by_a_crash_still_goes_out(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    doc = exit_intent(r)
    r.gw._manage = _dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(doc)
    next_process(r)
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 200, until=lambda: r.b.held_qty(OCC) == 0)
    assert r.oms.trades[t.trade_id].state == "closed" and sold(r) == 1


def test_t1_an_error_after_the_sell_went_out_is_not_a_refusal(tmp_path: Path) -> None:
    """Refused, it would be run again for ever, although its sell is at the broker."""
    r, _ = opened(tmp_path)
    doc = exit_intent(r)

    def broken(*_: Any) -> bool:
        raise RuntimeError("after the send")

    r.oms._resume_exit = broken  # type: ignore[method-assign,assignment]
    assert r.submit(doc).status == "accepted" and len(sells_sent(r)) == 1
    assert _record(r, doc)["state"] == "working"
    assert r.submit(dict(doc)).status == "duplicate" and len(sells_sent(r)) == 1


def test_t1_a_held_back_exit_is_marked_for_its_costs_once(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    _halt(r)
    marks: list[str] = []

    def mark(intent_id: str, _symbol: str | None, _occ: str | None) -> bool:
        marks.append(intent_id)
        return True

    r.gw.arrival = mark
    doc = exit_intent(r)
    r.submit(doc)
    reposts(r, doc, 30)
    assert marks == [doc["intent_id"]]


def test_t1_the_record_of_a_held_back_exit(tmp_path: Path) -> None:
    """What the engine goes by (its docs/gateway-contract.md): accepted, no leg, nothing sold."""
    r, _ = opened(tmp_path)
    _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    view = _record(r, doc)
    assert (view["status"], view["codes"], view["state"], view["legs"], view["filled_qty"]) == (
        "accepted",
        [],
        "accepted",
        [],
        0,
    )


def _rejected(r: Rig, doc: dict[str, Any]) -> list[Any]:
    rows = [x for x in r.journal.records() if x.get("event") == "rejected" and x["intent_id"] == doc["intent_id"]]
    return [x["reason_codes"] for x in rows]


def _held_on_disk(r: Rig, t: Trade, doc: dict[str, Any]) -> dict[str, Any] | None:
    (on_disk,) = [x for x in r.oms.store.load_all() if x.trade_id == t.trade_id]
    return on_disk.held_exits.get(doc["intent_id"])


@pytest.mark.parametrize("cause", list(CAUSES))
@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_t1_a_held_exit_leaves_a_record_and_no_refusal_row(tmp_path: Path, kind: str, cause: str) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    over = CAUSES[cause](r)
    doc = exit_intent(r, kind)
    before = to_utc_iso(r.clock())
    r.submit(doc)
    held = _held_on_disk(r, t, doc)
    assert held is not None and held["codes"] and "NOT_NAMED" not in held["codes"]
    assert before <= held["first_at"] <= to_utc_iso(r.clock())
    reposts(r, doc, 15)
    assert _held_on_disk(r, t, doc) == held  # the same reason is not written again
    over()
    reposts(r, doc, 120, until=lambda: t.state == "closed")
    assert _held_on_disk(r, t, doc) == held and _rejected(r, doc) == []


def test_t1_a_held_exits_record_gains_each_new_reason_and_keeps_its_first_time(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    first = _held_on_disk(r, t, doc)
    over()
    _position_read_fails(r)
    reposts(r, doc, 10)
    assert first == {"codes": ["EXIT_DEFERRED_HALT"], "first_at": first["first_at"] if first else ""}
    assert _held_on_disk(r, t, doc) == {**first, "codes": ["EXIT_DEFERRED_HALT", "EXIT_DEFERRED_NO_FRESH_POSITION"]}


def test_t1_a_held_record_that_cannot_be_saved_never_stops_the_exit(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    over = _halt(r)
    real = r.oms.store.save

    def save(x: Trade) -> None:
        if x.held_exits:
            raise OSError("no space")
        real(x)

    r.oms.store.save = save  # type: ignore[method-assign,assignment]
    doc = exit_intent(r)
    assert r.submit(doc).status == "accepted"
    over()
    r.submit(dict(doc))
    assert t.state == "closed" and sold(r) == 1


def test_t1_an_exit_posted_again_while_the_lease_is_away_leaves_one_refusal_row(tmp_path: Path) -> None:
    """After a restart the dead process still holds the lease for a while. The scorer reads every such row."""
    r, _ = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    assert _rejected(r, doc) == []  # held by a halt: accepted, so no row
    over()
    next_process(r)
    r.fill_sells_when_sleeping(OCC)
    codes = {tuple(r.submit(dict(doc)).codes) for _ in range(5)}
    assert len(codes) == 1 and _rejected(r, doc) == [list(next(iter(codes)))]
    reposts(r, doc, 300, until=lambda: r.b.held_qty(OCC) == 0)
    assert sold(r) == 1 and len(sells_sent(r)) == 1


def _broker_unreadable(r: Rig) -> Callable[[], None]:
    """No view of the account, and none recent enough to act on."""
    view, usable = r.gw._view, r.gw._snapshot_usable
    r.gw._view = lambda *_a, **_k: None  # type: ignore[method-assign]
    r.gw._snapshot_usable = lambda *_a, **_k: False  # type: ignore[method-assign]

    def over() -> None:
        r.gw._view, r.gw._snapshot_usable = view, usable  # type: ignore[method-assign]

    return over


def test_t1_a_refusal_row_is_written_once_a_change_of_codes_and_not_again_after_held_answers(tmp_path: Path) -> None:
    """Held, unreadable, held, unreadable: the last row written still says what the refusal says."""
    r, _ = opened(tmp_path)
    _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    for n in range(8):
        over = _broker_unreadable(r)
        assert r.submit(dict(doc)).codes == ["BROKER_UNREADABLE"]
        over()
        polls(r, POLL_S)
        assert r.submit(dict(doc)).status == "accepted"
        if n == 4:
            next_process(r)
            polls(r, 130)
    assert _rejected(r, doc) == [["BROKER_UNREADABLE"]]


def test_t1_a_refusal_with_other_codes_has_its_own_row(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    doc = exit_intent(r)
    over = _broker_unreadable(r)
    r.submit(doc)
    over()
    next_process(r)  # the dead process still holds the lease
    lease = r.submit(dict(doc)).codes
    r.submit(dict(doc))
    _broker_unreadable(r)
    r.submit(dict(doc))
    assert lease[0].startswith("LEASE_")
    assert _rejected(r, doc) == [["BROKER_UNREADABLE"], lease, ["BROKER_UNREADABLE"]]


def test_guard_t1_every_refusal_of_a_stop_move_has_its_row(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    doc = r.intent("protect", engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.7, reason="KEEP")
    _broker_unreadable(r)
    for _ in range(6):
        assert r.submit(dict(doc)).codes == ["BROKER_UNREADABLE"]
    assert _rejected(r, doc) == [["BROKER_UNREADABLE"]] * 6


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_t1_a_held_exit_sends_do_not_exercise_once_a_trade_and_never_without_the_lease(
    tmp_path: Path, kind: str
) -> None:
    r, _ = opened(tmp_path)
    over = _halt(r)
    doc = r.intent(kind, engine=ENGINE, option=True, qty=1, limit=1.9, stop=None, reason="DNE_EXPIRY")
    lease = r.gw.lease.assert_may_reduce

    def away() -> None:
        e = RuntimeError("away")
        e.code = "LEASE_NOT_HELD"  # type: ignore[attr-defined]
        raise e

    r.gw.lease.assert_may_reduce = away  # type: ignore[method-assign]
    assert r.submit(doc).codes == ["LEASE_NOT_HELD"] and r.b.dne == []
    r.gw.lease.assert_may_reduce = lease  # type: ignore[method-assign]
    reposts(r, doc, 30)
    assert r.b.dne == [OCC]
    next_process(r)
    reposts(r, doc, 200)
    assert r.b.dne == [OCC] and sells_sent(r) == []
    over()
    r.fill_sells_when_sleeping(OCC)
    r.submit(dict(doc))
    assert sold(r) == 1 and r.b.dne == [OCC]


@pytest.mark.parametrize("broken", ["note", "time"])
def test_t1_a_held_record_that_cannot_be_built_changes_no_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    if broken == "note":
        real = r.oms.exit

        def leaves_a_torn_note(*a: Any, **k: Any) -> bool:
            done = real(*a, **k)
            t.notes.append([])
            return done

        monkeypatch.setattr(r.oms, "exit", leaves_a_torn_note)
    else:
        monkeypatch.setattr("quantdesk_execution.gateway.to_utc_iso", lambda *_: 1 / 0)
    assert r.submit(doc).status == "accepted"
    assert r.submit(dict(doc)).status == "accepted"
    assert any(e == "held_exit_record_failed" for e, _ in r.logs) and _rejected(r, doc) == []
    monkeypatch.undo()
    over()
    r.fill_sells_when_sleeping(OCC)
    r.submit(dict(doc))
    assert t.state == "closed" and sold(r) == 1


def test_t1_a_held_flatten_posted_again_never_holds_up_another_trades_stop_move(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    _, other = r.entered(symbol="ABC")
    _position_read_fails(r)
    doc = exit_intent(r, "flatten")
    r.submit(doc)
    other.stop_deferred = Decimal("19.50")
    seconds = 0.0
    while other.stop_price != Decimal("19.50") and seconds < 300:
        r.quotes.set("ABC", "19.99", "20.01")
        seconds += polls(r, POLL_S)
        r.submit(dict(doc))
    assert sells_sent(r) == [] and 55 <= seconds <= 70


def test_t1_an_exit_that_went_out_at_once_has_no_held_record(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    doc = exit_intent(r)
    r.submit(doc)
    assert t.state == "closed" and _held_on_disk(r, t, doc) is None


def test_t1_a_held_exit_goes_out_while_the_calendar_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    over()
    monkeypatch.setattr(r.gw, "_close_at", lambda: None)
    r.submit(dict(doc))
    assert t.state == "closed" and sold(r) == 1


def _killed(root: Path, reposted: bool, falls: bool) -> tuple[float, int, int]:
    """Kill 3 with an exit that was held by a halt. Returns the seconds until flat, the sells sent and the most sells
    working at once. `falls`: the market is under the exit's limit by then."""
    r, _ = opened(root)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    over()
    if falls:
        r.quotes.set(OCC, "1.50", "1.55")
    bid_fills(r, "1.50" if falls else "1.98")
    most: list[int] = []
    r.clock.on_sleep.append(lambda: most.append(len([x for x in r.b.working(OCC) if x.type == "limit"])))
    r.kill(3)
    waited = 0.0
    start = r.clock()
    while r.b.held_qty(OCC) and waited < 300:
        if reposted:
            r.submit(dict(doc))  # the worst order: the engine's post comes just before every poll
        polls(r, 1.0, every=1.0)
        waited = (r.clock() - start).total_seconds()  # with what the posts themselves took
    return waited, len(sells_sent(r)), max(most, default=0)


@pytest.mark.parametrize("falls", [False, True])
def test_guard_t1_kill_3_is_no_slower_while_a_held_exit_is_posted_again(tmp_path: Path, falls: bool) -> None:
    alone, _, _ = _killed(tmp_path / "a", False, falls)
    both, _, most = _killed(tmp_path / "b", True, falls)
    assert most <= 1 and alone < 300 and both <= alone


def _kill_3(r: Rig, _m: pytest.MonkeyPatch) -> None:
    r.kill(3)


def _session_end(r: Rig, _m: pytest.MonkeyPatch) -> None:
    close = r.gw._close_at()
    assert close is not None
    r.clock.sleep((close - r.gw.lim.flat_before_close - r.clock()).total_seconds())


def _expiry(r: Rig, m: pytest.MonkeyPatch) -> None:
    close = r.gw._close_at()
    assert close is not None
    r.clock.sleep((close - r.gw.lim.option_flat_before_close - r.clock()).total_seconds())
    m.setattr(r.gw, "_is_expiry", lambda _contract: True)


def _given_up(r: Rig, _m: pytest.MonkeyPatch) -> None:
    """The broker keeps ending the trade's stops: execution stops resting them and closes the trade once a minute."""
    (t,) = r.oms.active()
    for stop in r.b.resting_stops(OCC):
        r.b.cancel(stop.id)
    t.rerests = r.oms.cfg.max_rerest
    r.quotes.set(OCC, "1.98", "2.00", halt_state="halted")
    polls(r, POLL_S)
    assert t.protect_given_up and t.give_up_at and r.b.working(OCC) == []


@pytest.mark.parametrize("bid", ["1.98", "1.50"])
@pytest.mark.parametrize("post_first", [True, False])
@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_guard_t1_a_held_exit_and_the_close_of_a_trade_given_up_sell_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, post_first: bool, bid: str
) -> None:
    """Both are alive together for minutes, the post just before or just after every poll. One sell works at a time and
    one lot is sold, also with the market under the exit's limit."""
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r, kind)
    r.submit(doc)
    _given_up(r, monkeypatch)
    over()
    r.quotes.set(OCC, bid, "2.00")
    bid_fills(r, bid)
    most: list[int] = []
    r.b.on_place.append(lambda _q: most.append(len(r.b.working(OCC)) + 1))  # this one, and any beside it
    r.clock.on_sleep.append(lambda: most.append(len(r.b.working(OCC))))
    waited = 0
    while t.active and waited < 600:
        if post_first:
            r.submit(dict(doc))
        polls(r, 5.0, every=5.0)
        if not post_first and t.active:
            r.submit(dict(doc))
        waited += 5
    assert t.state == "closed" and max(most) == 1
    assert sold(r) == 1 and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []


def test_guard_t1_after_an_exit_the_journal_could_not_take_no_new_trade_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Which trade an exit belongs to is judged by the journal's order. An exit missing from it can meet no newer trade
    in this process: the failure disarms it, and it stays disarmed once the journal writes again."""
    r, t = opened(tmp_path)
    _halt(r)

    def fails(_path: Path, _doc: Any) -> Any:
        raise ledger.LedgerWriteError("no space")

    doc = exit_intent(r)
    with monkeypatch.context() as m:
        m.setattr(ledger, "append", fails)
        r.submit(doc)
    assert t.exit_intents == [doc["intent_id"]]  # the exit is run all the same
    assert "JOURNAL_FAILURE" in r.gw.disarmed
    placed = len(r.b.placed)
    polls(r, 60)
    assert r.journal.healthy and "JOURNAL_FAILURE" in r.gw.disarmed
    late = r.submit(r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300))
    assert late.status == "refused" and any("JOURNAL_FAILURE" in c for c in late.codes), late.codes
    assert len(r.b.placed) == placed
    order = [x["intent_id"] for x in r.journal.records() if x.get("kind") in ("entry", "exit")]
    assert order[:2] == [t.trade_id, doc["intent_id"]]  # and it has its place in the journal, before anything newer


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("closer", [_kill_3, _session_end, _expiry])
def test_t1_a_held_exit_sends_nothing_once_executions_own_close_is_due(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    closer: Callable[[Rig, pytest.MonkeyPatch], None],
) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r, kind)
    r.submit(doc)
    over()
    closer(r, monkeypatch)
    r.quotes.set(OCC, "1.98", "2.00")
    res = r.submit(dict(doc))
    assert (res.status, res.detail) == (
        "accepted",
        {"flat": False, "state": "open"},
    )  # held on: no new exit from the bot
    assert sells_sent(r) == [] and len(r.b.resting_stops(OCC)) == 1
    r.fill_sells_when_sleeping(OCC)
    polls(r, POLL_S)
    assert t.state == "closed" and [x.requested_by for x in r.outbox.legs.values() if x.kind == "flatten"] == [None]
    assert r.submit(dict(doc)).codes == ["NO_TRADE"] and sold(r) == 1


@pytest.mark.parametrize("closer", [_kill_3, _session_end, _expiry, _given_up])
def test_guard_t1_a_first_exit_still_goes_out_while_executions_own_close_is_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closer: Callable[[Rig, pytest.MonkeyPatch], None]
) -> None:
    r, _ = opened(tmp_path)
    closer(r, monkeypatch)
    r.quotes.set(OCC, "1.98", "2.00")
    r.fill_sells_when_sleeping(OCC)
    r.submit(exit_intent(r))
    assert sold(r) == 1


@pytest.mark.parametrize(("known", "at", "sells"), [(False, -1, 1), (False, 0, 0), (True, -1, 0), (True, 0, 0)])
def test_t1_a_held_exit_sends_nothing_from_the_close_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: bool, at: int, sells: int
) -> None:
    """`at`: seconds from 16:00 New York. A close that is not known is taken as the latest regular one."""
    r, _ = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    close = r.gw._close_at()
    assert close is not None and close.astimezone(ET).hour == 16
    r.clock.sleep((close - r.clock()).total_seconds() + at)
    over()
    r.fill_sells_when_sleeping(OCC)
    if not known:
        monkeypatch.setattr(r.gw, "_close_at", lambda: None)
    res = r.submit(dict(doc))
    assert res.status == ("duplicate" if at == 0 else "accepted") and len(sells_sent(r)) == sells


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


@pytest.mark.parametrize("when", WHEN)
def test_t2_a_sell_left_working_by_a_crash_is_cancelled_and_the_stop_rests_again(tmp_path: Path, when: str) -> None:
    """It reached the broker and does not fill. Nobody posts it again and there is no kill."""
    r, tid = died_in_exit(tmp_path, when)
    r.pages.clear()
    polls(r, 180, until=r.lease.held)
    waited = polls(r, 120, until=lambda: bool(r.b.resting_stops(OCC)))
    assert waited <= 30 and [x.type for x in r.b.working(OCC)] == ["stop"]
    t = r.oms.trades[tid]
    assert t.held == 1 and sold(r) == 0 and t.stop_broker_id == r.b.resting_stops(OCC)[0].id
    assert "UNPROTECTED_NO_ROOM" not in r.pages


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


@pytest.mark.parametrize("when", WHEN)
def test_t2_a_raised_stop_sent_just_before_a_crash_replaces_the_one_in_the_trades_file(
    tmp_path: Path, when: str
) -> None:
    """The trade's file still names the old stop, which was cancelled for the new one."""
    r, t = opened(tmp_path)
    old = r.b.resting_stops(OCC)[0].id
    die_after_accept(r, is_stop, when)
    with pytest.raises(ProcessDied):
        r.submit(r.intent("protect", engine=ENGINE, option=True, qty=1, stop=1.7, reason="TRAIL"))
    next_process(r)
    r.pages.clear()
    polls(r, 180)
    (stop,) = r.b.resting_stops(OCC)
    now = r.oms.trades[t.trade_id]
    assert stop.id != old and now.stop_broker_id == stop.id and str(stop.stop) == "1.70"
    assert "PROTECT_MISSING" not in r.pages and "UNPROTECTED_NO_ROOM" not in r.pages


@pytest.mark.parametrize("when", WHEN)
def test_t2_a_partial_exit_sent_just_before_a_crash_keeps_its_fill_and_its_stop(tmp_path: Path, when: str) -> None:
    """Two contracts, one to be sold: the other's stop and the sell both went out, and no file names either."""
    r, t = opened(tmp_path, qty=2)
    die_after_accept(r, is_sell, when)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, qty=1))
    assert sorted(x.type for x in r.b.working(OCC)) == ["limit", "stop"]
    next_process(r)
    r.b.fill(next(x.id for x in r.b.working(OCC) if x.type == "limit"), "1.90")
    polls(r, 240)
    now = r.oms.trades[t.trade_id]
    (stop,) = r.b.resting_stops(OCC)
    assert now.held == 1 and sold(r) == 1 and now.stop_broker_id == stop.id and stop.qty == 1


@pytest.mark.parametrize("down_s", [0, 130])
def test_guard_t2_a_sell_the_broker_never_got_leaves_no_trade_without_a_stop(tmp_path: Path, down_s: float) -> None:
    """The process dies with the sell written down and never sent: its stop is already cancelled. The next process must
    rest a stop within 30 s of the moment it holds the lease, whether it starts at once and waits for the old lease,
    or starts after that lease has run out. (That bound, not 30 s from the restart, is pending the owner.)"""
    r, t = opened(tmp_path)

    def dies(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r))
    assert r.b.working(OCC) == []  # nothing works for one held contract
    r.clock.sleep(down_s)
    next_process(r)
    polls(r, 180, until=r.lease.held)
    assert r.lease.held()
    waited = polls(r, 120, until=lambda: bool(r.b.working(OCC)))
    assert r.b.resting_stops(OCC) and waited <= 30
    assert r.oms.trades[t.trade_id].held == 1 and sold(r) == 0


def test_guard_t2_a_send_time_ahead_of_the_clock_does_not_shorten_the_wait(tmp_path: Path) -> None:
    """The clock was set back between the two processes. The window then runs from the first lookup."""
    r, tid = died_in_exit(tmp_path, "unanswered")
    r.clock.t -= dt.timedelta(minutes=5)
    r.restart()
    (sell,) = [x for x in r.oms.s.ob.for_intent(tid) if x.kind == "exit"]
    assert sell.unresolved and sell.pending_since is None


def test_guard_t2_an_old_orphan_still_needs_three_answered_lookups(tmp_path: Path) -> None:
    """Long after its send, so the window is over at once: only broker reads that were answered count."""
    r, t = opened(tmp_path)

    def dies(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r))
    r.clock.sleep(600)
    next_process(r)
    (sell,) = [x for x in r.oms.s.ob.for_intent(t.trade_id) if x.kind == "exit"]
    real = r.b.get_by_client_id

    def down(*a: Any, **k: Any) -> Any:
        raise TransportError("down")

    r.b.get_by_client_id = down  # type: ignore[method-assign]
    for _ in range(5):
        r.sender.resolver.resolve(sell)
    assert sell.unresolved and sell.lookups == 0
    r.b.get_by_client_id = real  # type: ignore[method-assign]
    seen = []
    for _ in range(3):
        r.sender.resolver.resolve(sell)
        seen.append(str(sell.state))
    assert sell.lookups == 3 and seen[-1] == str(S.ABSENT) and str(S.ABSENT) not in seen[:2]


def bid_fills(r: Rig, bid: str) -> None:
    """The market takes a working limit sell only when its limit is at or under the bid."""

    def take() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.limit is not None and x.limit <= type(x.limit)(bid):
                r.b.fill(x.id, bid)

    r.clock.on_sleep.append(take)


def _lost_order(tmp_path: Path, what: str, gone_s: float = 121) -> tuple[Rig, Trade]:
    """The process dies as it sends its sell or its stop, and the broker never gets the order. The next process starts
    `gone_s` later; the lookups by client id get no answer."""
    if what == "sell":
        r, t = opened(tmp_path)
    else:
        r = Rig(tmp_path)
        r.arm(per_trade_max_loss_usd=500)
        r.quotes.set(OCC, "1.98", "2.00")
        doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
        r.submit(doc)
        t = r.trade(doc)
        r.b.fill(t.entry_cid, "2.00")

    def dies(req: OrderRequest) -> None:
        if req.side == "sell":
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        if what == "sell":
            r.submit(exit_intent(r))
        r.gw.poll()
    r.clock.sleep(gone_s)
    next_process(r)
    r.pages.clear()
    r.b.fail_gets = 10**6
    return r, r.oms.trades[t.trade_id]


@pytest.mark.parametrize("what", ["sell", "stop"])
def test_t2_a_lost_order_whose_lookups_get_no_answer_leaves_no_trade_without_a_stop(tmp_path: Path, what: str) -> None:
    """Both pages go out at the first poll, at priority 5, the one that wakes by the page rule (a warning about one
    trade is 3). The stop rests again on two fresh views, while the lookups still fail. (Until 25 December this test
    pinned the opposite: no stop for as long as the lookups failed.)"""
    r, _ = _lost_order(tmp_path, what)
    r.beat()
    r.gw.poll()
    assert {"ORDER_OUTCOME_UNKNOWN", "RESTARTED_WITH_OPEN_TRADES"} <= set(r.pages)
    assert page_priority("ORDER_OUTCOME_UNKNOWN") == page_priority("RESTARTED_WITH_OPEN_TRADES") == 5
    assert r.b.working(OCC) == []
    waited = polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC)))
    assert waited <= 30 and len(r.b.working(OCC)) == 1
    assert r.b.fail_gets > 0 and not [x for x in r.pages if x.startswith("NO_STOP")]
    polls(r, 60)
    r.b.fail_gets = 0
    polls(r, 60)
    assert len(r.b.working(OCC)) == 1


def test_guard_t2_a_lost_sell_is_not_settled_before_its_window_has_passed_since_the_send(tmp_path: Path) -> None:
    r, _ = _lost_order(tmp_path, "sell", gone_s=1)
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "exit"]
    polls(r, 118)
    assert leg.unresolved and r.b.working(OCC) == []
    polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC)))
    assert (r.clock() - leg.sent_at).total_seconds() <= 150 and len(r.b.resting_stops(OCC)) == 1


def test_t2_a_lost_order_with_no_view_of_the_account_sends_nothing_and_says_there_is_no_stop(tmp_path: Path) -> None:
    r, _ = _lost_order(tmp_path, "sell")
    r.b.fail_reads = 10**6
    polls(r, 120)
    assert r.b.working(OCC) == [] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    assert page_priority("NO_STOP_ORDER_UNKNOWN_T1") == 5
    r.b.fail_reads = 0
    assert polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC))) <= 15


def test_t2_a_lost_order_is_settled_only_by_two_views_in_a_row(tmp_path: Path) -> None:
    r, _ = _lost_order(tmp_path, "sell")
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "exit"]
    polls(r, 60, until=lambda: r.oms.s.resolver.overdue(leg))
    seen = r.oms._views_agree
    for _ in range(4):
        seen.clear()
        polls(r, POLL_S)
        assert seen and leg.unresolved
        r.b.fail_reads = 1
        polls(r, POLL_S)
        assert not seen and leg.unresolved
    polls(r, 2 * POLL_S)
    assert leg.state is S.ABSENT


@pytest.mark.parametrize("what", ["sell", "stop"])
def test_guard_t2_an_order_the_broker_has_but_does_not_list_is_never_doubled(tmp_path: Path, what: str) -> None:
    """It holds the lots, and that shows in what the position has free. Nothing is sent, and the owner is paged."""
    r, _ = died_in_exit(tmp_path, "unanswered") if what == "sell" else died_in_protect(tmp_path, "unanswered")
    (rec,) = r.b.working(OCC)
    rec.hidden = True
    r.b.fail_gets = 10**6
    r.pages.clear()
    polls(r, 300)
    assert [x.id for x in r.b.working(OCC)] == [rec.id] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    rec.hidden, r.b.fail_gets = False, 0
    polls(r, 60)
    (leg,) = [x for x in r.outbox.legs.values() if x.cid == rec.cid]
    assert not leg.unresolved


def _lost_part_sell(tmp_path: Path, arrives: bool) -> tuple[Rig, Trade]:
    """Two contracts, one being sold: the other's stop went out, then the process died as it sent the sell."""
    r, t = opened(tmp_path, qty=2)
    if arrives:
        die_after_accept(r, is_sell, "unanswered")
    else:

        def dies(req: OrderRequest) -> None:
            if is_sell(req):
                r.b.on_place.clear()
                raise ProcessDied

        r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, qty=1))
    r.clock.sleep(121)
    next_process(r)
    r.pages.clear()
    r.b.fail_gets = 10**6
    return r, r.oms.trades[t.trade_id]


def _stops(r: Rig) -> list[int]:
    return sorted(x.qty - x.filled for x in r.b.resting_stops(OCC))


def _never_over(r: Rig, seconds: float, until: Callable[[], bool] = lambda: False) -> float:
    """Polls on, and at every poll: no more lots are offered for sale at the broker than the account holds."""

    def look() -> bool:
        p = r.b.position(OCC) if r.b.fail_reads == 0 else None
        if p is not None or r.b.fail_reads == 0:
            assert sum(x.qty - x.filled for x in r.b.working(OCC) if x.side == "sell") <= (p.qty if p else 0)
        return until()

    return polls(r, seconds, until=look)


def test_t2_a_lost_sell_of_a_part_leaves_no_lot_without_a_stop(tmp_path: Path) -> None:
    """The other lot's stop is not touched: its cancel could not be confirmed. A second stop rests for the lot whose
    sell was lost, on two fresh views, and both stay when lookups are answered again. (Until this change the test
    pinned the opposite: that lot had no stop for as long as the lookups failed.)"""
    r, t = _lost_part_sell(tmp_path, arrives=False)
    (own,) = r.b.resting_stops(OCC)
    assert _never_over(r, 60, until=lambda: _stops(r) == [1, 1]) <= 30
    _never_over(r, 300)
    assert _stops(r) == [1, 1] and own.id in {x.id for x in r.b.resting_stops(OCC)} and t.held == 2
    assert not [x for x in r.pages if x.startswith(("NO_STOP", "STOP_UNDERSIZED", "PROTECT_MISSING"))]
    (pos,) = r.gw.engine_state(t.engine)["positions"]
    assert pos["protected_at_broker"] is True and pos["stop_order_ids"][0] == own.id
    assert sorted(pos["stop_order_ids"]) == sorted(x.id for x in r.b.resting_stops(OCC))
    assert r.gw._held_unprotected() is False
    r.b.fail_gets = 0
    _never_over(r, 120)
    assert _stops(r) == [1, 1] and t.state == "open"


@pytest.mark.parametrize("answered", range(6))
@pytest.mark.parametrize("two", [False, True])
def test_t2_lookups_that_answer_a_few_times_and_fail_again_cost_no_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answered: int, two: bool
) -> None:
    """A lookup that was just answered does not promise the one that confirms a cancel."""
    r, t = _lost_part_sell(tmp_path, arrives=False)
    if two:
        _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    left = [answered]

    def flicker(real: Callable[..., Any]) -> Callable[..., Any]:
        def get(*a: Any, **kw: Any) -> Any:
            r.b.fail_gets = 0 if left[0] > 0 else 10**6
            left[0] -= 1
            return real(*a, **kw)

        return get

    monkeypatch.setattr(r.b, "get", flicker(r.b.get))
    monkeypatch.setattr(r.b, "get_by_client_id", flicker(r.b.get_by_client_id))
    low: list[int] = []

    def look() -> bool:
        low.append(sum(_stops(r)))
        return False

    _never_over(r, 300, until=look)
    assert left[0] <= 0  # they did answer that often, and failed after it
    assert min(low) >= (2 if two else 1) and sum(_stops(r)) == 2 and t.held == 2


@pytest.mark.parametrize("back", [False, True])
def test_t2_a_second_crash_with_two_stops_resting_keeps_both(tmp_path: Path, back: bool) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.clock.sleep(121)
    next_process(r)
    r.b.fail_gets = 0 if back else 10**6
    _never_over(r, 120)
    assert _stops(r) == [1, 1] and r.oms.trades[t.trade_id].held == 2


@pytest.mark.parametrize("arrives", [False, True])
def test_t2_a_crash_as_the_second_stop_is_sent(tmp_path: Path, arrives: bool) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    if arrives:
        die_after_accept(r, lambda q: q.type == "stop", "unanswered")
    else:

        def dies(req: OrderRequest) -> None:
            r.b.on_place.clear()
            raise ProcessDied

        r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        polls(r, 60)
    r.clock.sleep(121)
    next_process(r)
    r.b.fail_gets = 10**6
    _never_over(r, 60)
    assert _stops(r) == [1, 1]
    r.b.fail_gets = 0
    _never_over(r, 120)
    assert sum(_stops(r)) == 2 and r.oms.trades[t.trade_id].held == 2


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_t2_an_exit_with_two_stops_resting_waits_for_lookups_and_then_sells_every_lot_once(
    tmp_path: Path, kind: str
) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.arm()
    doc = exit_intent(r, kind, qty=2)
    r.submit(doc)
    _never_over(r, 60)
    assert _stops(r) == [1, 1]  # neither is cancelled on a guess
    r.b.fail_gets = 0
    r.fill_sells_when_sleeping(OCC)
    r.submit(doc)
    _never_over(r, 60)
    assert r.b.working(OCC) == [] and t.held == 0 and sold(r) == 2


def test_t2_both_stops_filling_close_the_trade(tmp_path: Path) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    for x in list(r.b.resting_stops(OCC)):
        r.b.fill(x.id, str(t.stop_price))
    r.b.fail_gets = 0
    _never_over(r, 60)
    assert t.state == "closed" and t.held == 0 and r.b.working(OCC) == []


@pytest.mark.parametrize("which", [0, 1])
def test_t2_one_of_two_stops_filling_leaves_the_other_for_the_rest(tmp_path: Path, which: int) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.b.fill(r.b.resting_stops(OCC)[which].id, str(t.stop_price))
    _never_over(r, 60)
    assert _stops(r) == [1]
    r.b.fail_gets = 0
    r.pages.clear()
    _never_over(r, 60)
    assert _stops(r) == [1] and t.held == 1 and t.state == "open"
    assert t.stop_broker_id == r.b.resting_stops(OCC)[0].id  # the one that rests is the trade's stop now
    assert not [x for x in r.pages if x.startswith(("PROTECT_MISSING", "UNPROTECTED", "NO_STOP"))]


def test_t2_a_second_stop_the_broker_refuses_leaves_the_first_and_is_paged(tmp_path: Path) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    r.b.refuse_stop_types = {"stop"}
    sent: list[OrderRequest] = []
    r.b.on_place.append(sent.append)
    polls(r, 120)
    assert _stops(r) == [1] and t.held == 2 and not t.protect_given_up
    assert r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    assert len(sent) <= 12  # one a PART_STOPS_TRY_S at most
    r.b.refuse_stop_types = set()
    assert _never_over(r, 60, until=lambda: _stops(r) == [1, 1]) <= 30


def test_t2_a_second_stop_the_broker_ends_while_nobody_can_look_rests_again_by_its_row_in_the_order_list(
    tmp_path: Path,
) -> None:
    r, _ = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.b.resting_stops(OCC)[1].status = "canceled"
    assert _never_over(r, 60, until=lambda: _stops(r) == [1, 1]) <= 30


def test_t2_a_second_stop_lost_after_an_earlier_page_is_paged_again(tmp_path: Path) -> None:
    r, _ = _lost_part_sell(tmp_path, arrives=False)
    r.b.fail_reads = 10**6
    polls(r, 30)
    assert r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    r.b.fail_reads = 0
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    polls(r, 10)
    r.b.resting_stops(OCC)[1].status = "canceled"
    polls(r, 60, until=lambda: r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 2)
    assert r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 2


def test_guard_t2_no_second_stop_for_a_lot_a_hidden_order_holds(tmp_path: Path) -> None:
    """The lost sell was settled and the second stop rested; the broker then ends that stop, and an order it does not
    list holds the lot. The other stop stays and nothing is even tried."""
    r, _ = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.b.resting_stops(OCC)[1].hidden = True
    r.b.fail_gets = 0
    r.b.on_place.clear()
    sent: list[OrderRequest] = []
    r.b.on_place.append(sent.append)
    leg = r.oms.s.ob.legs[r.b.orders[next(x.id for x in r.b.orders.values() if x.hidden)].cid]
    leg.state = S.ABSENT  # taken as never arrived
    r.b.fail_gets = 10**6
    polls(r, 60)
    assert sent == [] and _stops(r) == [1, 1] and "NO_STOP_ORDER_UNKNOWN_T1" in r.pages


def test_t2_a_later_partial_exit_that_does_not_fill_leaves_every_lot_under_a_stop(tmp_path: Path) -> None:
    """In the same call, as for any trade: not a poll later."""
    r, t = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.b.fail_gets = 0
    r.arm()
    r.submit(exit_intent(r, qty=1))
    assert [x.type for x in r.b.working(OCC)] == ["stop"] and _stops(r) == [2] and t.held == 2


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("qty", [1, 2])
def test_t2_an_exit_right_after_the_second_stop_went_out_cancels_both(tmp_path: Path, kind: str, qty: int) -> None:
    """No poll in between: the open-orders list the exit starts from was read before that stop was sent."""
    r, t = _lost_part_sell(tmp_path, arrives=False)
    r.b.fail_reads = 0
    r.arm()
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.b.fail_gets = 0
    r.fill_sells_when_sleeping(OCC)
    r.submit(exit_intent(r, kind, qty=qty))
    sells = sum(x.qty - x.filled for x in r.b.working(OCC) if x.side == "sell")
    assert sells <= r.b.held_qty(OCC)
    _never_over(r, 120)
    left = 0 if kind == "flatten" else 2 - qty
    assert t.held == left and sum(_stops(r)) == left and sold(r) == 2 - left


def test_t2_a_stop_limit_beside_a_second_stop_is_still_watched(tmp_path: Path) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    _never_over(r, 60, until=lambda: _stops(r) == [1, 1])
    r.b.fail_gets = 0
    own = r.b.orders[t.stop_broker_id]
    own.type, own.limit = "stop_limit", t.stop_price
    r.quotes.set(OCC, "1.40", "1.60", last="1.45")  # traded through, and it does not fill
    polls(r, 40)
    assert "STOP_LIMIT_UNFILLED_T1" in r.pages
    assert sum(_stops(r)) == 2 and {x.type for x in r.b.resting_stops(OCC)} == {"stop"}


@pytest.mark.parametrize("mode", ["never_arrived", "lost_response"])
@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("up", [False, True])
def test_t2_an_exit_while_the_second_stops_send_is_unanswered_never_oversells(
    tmp_path: Path, mode: str, kind: str, up: bool
) -> None:
    r, t = _lost_part_sell(tmp_path, arrives=False)
    r.b.fail_next_place = mode
    polls(r, 60, until=lambda: r.b.fail_next_place is None)
    assert r.b.fail_next_place is None
    r.b.fail_gets = 0 if up else 10**6
    r.arm()
    doc = exit_intent(r, kind, qty=2)
    if up:
        r.fill_sells_when_sleeping(OCC)
    r.submit(doc)
    assert sum(x.qty - x.filled for x in r.b.working(OCC) if x.side == "sell") <= r.b.held_qty(OCC)
    _never_over(r, 60)
    r.b.fail_gets = 0
    if not up:
        r.fill_sells_when_sleeping(OCC)
    r.submit(doc)
    _never_over(r, 300)
    assert r.b.working(OCC) == [] and t.held == 0 and sold(r) == 2


def test_guard_t2_a_stop_that_filled_before_the_second_one_rested_is_not_guessed_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The named limit: the other lot's stop fills while the next process waits for its lease, and nobody can look, in
    the order list neither. One lot is gone, and nothing tells whether that stop or the lost sell took it: nothing is
    sent, and it is paged."""
    r, t = _lost_part_sell(tmp_path, arrives=False)

    def unread(*a: Any, **kw: Any) -> Any:
        raise TransportError("list")

    monkeypatch.setattr(r.b, "orders_since", unread)
    r.b.fill(r.b.resting_stops(OCC)[0].id, str(t.stop_price))
    _never_over(r, 120)
    assert r.b.working(OCC) == [] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    r.b.fail_gets = 0
    _never_over(r, 120)
    assert _stops(r) == [1] and t.held == 1


def test_guard_t2_a_late_sell_beside_two_stops_never_oversells(tmp_path: Path) -> None:
    """The broker had the lost sell all along, hid it and counted its lot as free: against its own documents. The
    second stop then rests beside it. Once it is listed, no more is left working than the account holds."""
    r, t = _lost_part_sell(tmp_path, arrives=True)
    (rec,) = [x for x in r.b.working(OCC) if x.type == "limit"]
    rec.hidden = True
    rec.qty = 0  # holds nothing in the broker's count
    polls(r, 60, until=lambda: _stops(r) == [1, 1])
    assert _stops(r) == [1, 1]
    rec.hidden, rec.qty, r.b.fail_gets = False, 1, 0
    polls(r, 10)
    _never_over(r, 120)
    assert t.held == 2


def test_guard_t2_no_second_stop_without_a_fresh_view(tmp_path: Path) -> None:
    r, _ = _lost_part_sell(tmp_path, arrives=False)
    r.b.fail_reads = 10**6
    polls(r, 120)
    assert _stops(r) == [1] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1


def test_guard_t2_a_sell_of_a_part_the_broker_has_but_does_not_list_is_never_doubled(tmp_path: Path) -> None:
    r, _ = _lost_part_sell(tmp_path, arrives=True)
    (rec,) = [x for x in r.b.working(OCC) if x.type == "limit"]
    rec.hidden = True
    sent: list[OrderRequest] = []
    r.b.on_place.append(sent.append)
    polls(r, 300)
    assert sent == []  # not even tried: the broker's refusal is not the guard
    assert sorted((x.type, x.qty) for x in r.b.working(OCC)) == [("limit", 1), ("stop", 1)]
    assert r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1


def test_guard_t2_a_sell_that_filled_while_nobody_could_look_is_not_settled_as_lost(tmp_path: Path) -> None:
    r, trade_id = died_in_exit(tmp_path, "unanswered")
    (rec,) = r.b.working(OCC)
    r.b.fill(rec.id, "1.98")
    r.b.fail_gets = 10**6
    r.pages.clear()
    polls(r, 300)
    assert r.b.working(OCC) == [] and not [x for x in r.pages if x.startswith("NO_STOP")]
    r.b.fail_gets = 0
    polls(r, 90)
    assert r.oms.trades[trade_id].state == "closed" and sold(r) == 1


def test_t2_a_lost_order_the_history_shows_is_booked_and_not_settled_as_lost(tmp_path: Path) -> None:
    """Ended with nothing sold: neither in the open orders nor in the position, and the lookup by id gets no answer."""
    r, tid = died_in_exit(tmp_path, "unanswered")
    (rec,) = r.b.working(OCC)
    rec.status = "canceled"
    r.b.fail_gets = 10**6
    polls(r, 200, until=lambda: bool(r.b.resting_stops(OCC)))
    (leg,) = [x for x in r.outbox.legs.values() if x.cid == rec.cid]
    assert leg.state is S.CANCELED and len(r.b.resting_stops(OCC)) == 1
    assert not [n for n in r.oms.trades[tid].notes if n[1] == "LOST_ORDER_SETTLED"]


def test_guard_t2_an_order_that_reaches_the_broker_after_it_was_settled_never_sells_twice(tmp_path: Path) -> None:
    """The stop holds the lots by then: the broker's own quantity check is what is left against it."""
    r, t = _lost_order(tmp_path, "sell")
    polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC)))
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "exit"]
    assert leg.state is S.ABSENT
    with pytest.raises(BrokerError):
        r.b.place(leg.request)
    r.b.fail_gets = 0
    r.fill_sells_when_sleeping(OCC)
    r.submit(exit_intent(r, "flatten"))
    polls(r, 30)
    assert r.oms.trades[t.trade_id].state == "closed" and sold(r) == 1 and r.b.held_qty(OCC) == 0


def test_guard_t2_a_lost_order_of_one_trade_is_judged_with_the_lots_of_every_trade(tmp_path: Path) -> None:
    """Two trades in one contract. The position is one lot short of what both hold: one of them may have sold."""
    r, t = _lost_order(tmp_path, "sell")
    other = dataclasses.replace(t, trade_id=t.trade_id[:-1] + "x", stop_broker_id="other", relinked=[], exit_cids=[])
    r.oms.trades[other.trade_id] = other
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "exit"]
    polls(r, 60, until=lambda: r.oms.s.resolver.overdue(leg))
    for _ in range(4):
        r.oms.settle_lost(t, True, r.gw.positions, [])
    assert leg.unresolved
    row = r.gw.positions[OCC]
    for _ in range(2):
        r.oms.settle_lost(t, True, {OCC: dataclasses.replace(row, qty=2, qty_available=1)}, [])
    assert leg.state is S.ABSENT


@pytest.mark.parametrize("read", ["account", "open_orders", "positions"])
def test_guard_t2_a_view_with_one_failed_read_is_no_view_of_a_lost_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: str
) -> None:
    r, _ = _lost_order(tmp_path, "sell")

    def down() -> Any:
        raise TransportError("read timeout")

    with monkeypatch.context() as m:
        m.setattr(r.b, read, down)
        polls(r, 120)
        assert r.b.working(OCC) == [] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    assert polls(r, 60, until=lambda: bool(r.b.resting_stops(OCC))) <= 15


def test_guard_t2_a_failure_while_a_lost_order_is_settled_never_stops_the_poll(tmp_path: Path) -> None:
    r, t = _lost_order(tmp_path, "sell")
    r.oms.settle_lost = lambda *_a: _dies_of_a_full_disk()  # type: ignore[method-assign]
    beat = r.gw.last_view
    polls(r, 30)
    assert r.gw.last_view is not None and beat != r.gw.last_view
    assert r.pages.count("TRADE_SYNC_FAILED") == 1 and t.active


def _dies_of_a_full_disk() -> None:
    raise OSError(28, "No space left on device")


def test_guard_t2_a_stop_the_broker_gave_an_id_was_never_one_that_did_not_arrive(tmp_path: Path) -> None:
    """The states cannot reach this by themselves (only an order the broker never showed is settled as absent); a
    journal whose rows were written late could. Such a stop was lost, and counts as one."""
    r, t = _lost_order(tmp_path, "stop")
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "protect"]
    leg.state = S.ABSENT
    assert r.oms._never_arrived(t)
    leg.broker_id = "b-1"
    assert not r.oms._never_arrived(t)


def test_guard_t2_a_lost_order_is_not_settled_while_any_sell_works_on_its_contract(tmp_path: Path) -> None:
    """Also when the position still shows every lot free: the two reads are not made in the same instant."""
    r, t = _lost_order(tmp_path, "sell")
    (leg,) = [x for x in r.outbox.legs.values() if x.kind == "exit"]
    polls(r, 60, until=lambda: r.oms.s.resolver.overdue(leg))
    cid = r.b.place(dataclasses.replace(leg.request, client_order_id="somebody-elses")).client_order_id
    (sell,) = [x for x in r.b.open_orders() if x.client_order_id == cid]
    for _ in range(4):
        r.oms.settle_lost(t, True, r.gw.positions, [sell])
    assert r.gw.positions[OCC].qty_available == 1 and leg.unresolved and t.held == 1


def test_t1_a_flatten_held_before_a_restart_never_holds_up_another_trades_stop_move_after_it(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    _, other = r.entered(symbol="ABC")
    _halt(r)
    doc = exit_intent(r, "flatten")
    r.submit(doc)
    next_process(r)
    r.clock.sleep(121)
    r.gw.poll()
    r.submit(dict(doc))  # the new process's first post of it
    assert sells_sent(r) == []
    other = r.oms.trades[other.trade_id]
    other.stop_deferred = Decimal("19.50")
    r.quotes.set("ABC", "19.99", "20.01")
    waited = polls(r, 60, until=lambda: other.stop_price == Decimal("19.50"))
    assert waited <= 2 * POLL_S


def test_guard_t1_a_held_exit_does_not_wait_for_the_close_of_a_trade_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """That close is tried once a minute. The exit goes out at its first post after the halt."""
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    _given_up(r, monkeypatch)
    over()
    r.fill_sells_when_sleeping(OCC)
    r.submit(dict(doc))
    assert sold(r) == 1 and t.state == "closed"


def test_guard_t1_an_exit_with_only_a_remainders_stop_that_ended_reads_as_done(tmp_path: Path) -> None:
    r, _ = opened(tmp_path, qty=2)
    send = r.sender.send

    def dies(kind: str, *a: Any, **k: Any) -> Any:
        if kind == "exit":
            raise ProcessDied
        return send(kind, *a, **k)

    r.sender.send = dies  # type: ignore[method-assign]
    doc = exit_intent(r)
    with pytest.raises(ProcessDied):
        r.submit(doc)
    assert _record(r, doc)["state"] == "working"
    (stop,) = r.b.resting_stops(OCC)
    r.b.cancel(stop.id)
    next_process(r)
    r.gw.poll()
    assert _record(r, doc)["state"] == "done"


def test_t2_restarts_that_each_lose_a_stop_never_use_up_the_trades_tries(tmp_path: Path) -> None:
    """Every process dies as it sends the stop, and the broker gets none of them. The trade is not given up; twelve
    minutes without a first stop end it all the same, by the rule for that: one sell, under the reason of the rule."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    r.submit(doc)
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    for n in range(6):

        def dies(req: OrderRequest) -> None:
            if is_stop(req):
                r.b.on_place.clear()
                raise ProcessDied

        r.b.on_place.append(dies)
        with pytest.raises(ProcessDied):
            polls(r, 300)
        r.holder = f"execution.serve.{n}"
        r.restart()
    r.fill_sells_when_sleeping(OCC)
    polls(r, 300, until=lambda: not r.oms.trades[doc["intent_id"]].active)
    t = r.oms.trades[doc["intent_id"]]
    assert (t.state, t.held, t.exit_reason) == ("closed", 0, "PROTECT_FAILED")
    assert [n[1] for n in t.notes].count("STOP_NOT_CONFIRMED_IN_TIME") == 1
    assert len(sells_sent(r)) == 1 and sold(r) == 1 and r.b.held_qty(OCC) == 0 and r.b.working(OCC) == []
    assert (t.rerests, t.protect_given_up) == (0, False)


@pytest.mark.parametrize("cause", list(CAUSES))
def test_t1_a_flatten_held_through_many_posts_pages_each_cause_once(tmp_path: Path, cause: str) -> None:
    r, _ = opened(tmp_path)
    CAUSES[cause](r)
    doc = exit_intent(r, "flatten")
    told: list[str] = []
    r.oms.page = told.append
    r.submit(doc)
    reposts(r, doc, 100)
    next_process(r)
    r.oms.page = told.append
    reposts(r, doc, 200)
    of_the_trade = [c for c in told if c.endswith("_T1")]
    # the lot has no stop all that time: that page (LO-6) comes from each process that finds it so
    once = {"stop-cancel-not-confirmed": ["EXIT_STOP_UNCONFIRMED_T1", *["NO_STOP_ORDER_UNKNOWN_T1"] * 2]}
    assert of_the_trade == (["FLATTEN_DEFERRED_T1"] if cause.startswith("halt") else once.get(cause, []))


# ---- each rule of the fix on its own ---------------------------------------------------------------------------------
def _on_disk(r: Rig, trade_id: str) -> Trade:
    (t,) = [x for x in r.oms.store.load_all() if x.trade_id == trade_id]
    return t


def test_t1_an_exit_is_tied_to_its_trade_on_disk_before_anything_is_asked_of_the_broker(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    doc = exit_intent(r)
    r.oms.exit = lambda *_a, **_k: _dies({})  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(doc)
    assert _on_disk(r, t.trade_id).exit_intents == [doc["intent_id"]]


def test_t1_a_held_exit_goes_to_its_own_trade_and_not_to_another_open_one(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    over()
    other = dataclasses.replace(t, trade_id=t.trade_id[:-1] + "x", exit_intents=[], held_exits={}, notes=[])
    r.oms.trades = {other.trade_id: other, t.trade_id: t}
    assert r.oms.find(ENGINE, OCC) is other
    r.fill_sells_when_sleeping(OCC)
    r.submit(dict(doc))
    assert (t.state, other.state, other.exit_intents) == ("closed", "open", [])


def test_guard_t2_a_restart_changes_nothing_in_a_closed_trade(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    r.submit(exit_intent(r))
    assert t.state == "closed" and t.exit_cids
    t.exit_cids, t.exit_sent_at = [], ""
    r.oms.save(t)
    next_process(r)
    assert (r.oms.trades[t.trade_id].exit_cids, r.oms.trades[t.trade_id].exit_sent_at) == ([], "")


def test_t2_a_stop_known_never_to_have_arrived_is_not_the_trades_stop_after_a_restart(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    r.submit(doc)
    r.b.fill(r.trade(doc).entry_cid, "2.00")

    def dies(req: OrderRequest) -> None:
        if is_stop(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.gw.poll()
    next_process(r)
    (stop,) = [x for x in r.outbox.legs.values() if x.kind == "protect"]
    for _ in range(60):  # only its lookups: this process dies too before it can put a stop back
        r.clock.sleep(5)
        r.oms.s.resolver.sweep()
    assert stop.state is S.ABSENT
    r.holder = "execution.serve.3"
    r.restart()
    t = r.oms.trades[doc["intent_id"]]
    assert (t.stop_cid, t.stop_broker_id, t.protect_cids) == ("", "", [stop.cid])
    polls(r, 200, until=lambda: bool(r.b.resting_stops(OCC)))
    assert len(r.b.resting_stops(OCC)) == 1 and t.rerests == 0


@pytest.mark.parametrize("when", WHEN)
def test_t2_an_orphan_goes_back_to_its_trade_with_its_send_time(tmp_path: Path, when: str) -> None:
    r, trade_id = died_in_exit(tmp_path / "sell", when)
    (sell,) = [x for x in r.outbox.legs.values() if x.kind == "exit"]
    t = r.oms.trades[trade_id]
    assert (t.exit_cids, t.exit_sent_at) == ([sell.cid], to_utc_iso(sell.sent_at))
    r, trade_id = died_in_protect(tmp_path / "stop", when)
    (stop,) = [x for x in r.outbox.legs.values() if x.kind == "protect"]
    t = r.oms.trades[trade_id]
    assert (t.protect_cids, t.stop_cid) == ([stop.cid], stop.cid)


def test_guard_t2_an_entry_left_by_a_crash_still_waits_from_its_first_lookup(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")

    def dies(_req: OrderRequest) -> None:
        r.b.on_place.clear()
        raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300))
    r.clock.sleep(300)
    next_process(r)
    (entry,) = r.outbox.legs.values()
    assert entry.unresolved and entry.pending_since is None


def test_t1_a_partial_exit_that_died_before_its_sell_is_not_taken_as_sold(tmp_path: Path) -> None:
    """The remainder's stop went out under the exit's id; the sell itself did not."""
    r, t = opened(tmp_path, qty=2)
    send = r.sender.send

    def dies(kind: str, *a: Any, **k: Any) -> Any:
        if kind == "exit":
            raise ProcessDied
        return send(kind, *a, **k)

    r.sender.send = dies  # type: ignore[method-assign]
    doc = exit_intent(r)
    with pytest.raises(ProcessDied):
        r.submit(doc)
    assert [x.kind for x in r.outbox.legs.values() if x.requested_by == doc["intent_id"]] == ["protect"]
    next_process(r)
    r.fill_sells_when_sleeping(OCC)
    reposts(r, doc, 200, until=lambda: sold(r) == 1)
    assert sold(r) == 1 and r.oms.trades[t.trade_id].held == 1


def test_guard_t1_an_exit_that_found_its_trade_already_sold_has_no_held_record(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")  # no poll has seen it yet
    doc = exit_intent(r)
    assert r.submit(doc).status == "accepted" and t.state == "closed"
    assert _held_on_disk(r, t, doc) is None


def test_guard_t1_an_exit_whose_sell_found_no_buyer_has_no_held_record(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    doc = exit_intent(r)
    r.submit(doc)
    assert len(sells_sent(r)) == 1 and t.active and _held_on_disk(r, t, doc) is None


def test_t1_a_held_exit_refused_in_between_is_still_marked_for_its_costs_once(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    over = _broker_unreadable(r)
    assert r.submit(dict(doc)).status == "refused"
    over()
    assert r.submit(dict(doc)).status == "accepted"
    assert [x[0] for x in r.arrivals].count(doc["intent_id"]) == 1


def test_guard_t1_a_held_exit_still_goes_out_under_kill_2(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    over()
    r.kill(2)
    r.fill_sells_when_sleeping(OCC)
    r.submit(dict(doc))
    assert sold(r) == 1


def test_guard_t1_a_contract_that_does_not_expire_today_has_no_early_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _ = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r)
    r.submit(doc)
    _expiry(r, monkeypatch)
    monkeypatch.setattr(r.gw, "_is_expiry", lambda _contract: False)
    over()
    r.fill_sells_when_sleeping(OCC)
    r.submit(dict(doc))
    assert sold(r) == 1


def test_guard_t1_a_partial_exit_reads_as_working_while_its_remainders_stop_rests(tmp_path: Path) -> None:
    r, t = opened(tmp_path, qty=2)
    r.fill_sells_when_sleeping(OCC)
    doc = exit_intent(r)
    r.submit(doc)
    assert t.held == 1 and len(r.b.resting_stops(OCC)) == 1
    assert (_record(r, doc)["state"], _record(r, doc)["filled_qty"]) == ("working", 1)


def test_t1_a_held_flatten_that_goes_out_holds_other_trades_stop_moves_again(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    over = _halt(r)
    doc = exit_intent(r, "flatten")
    r.submit(doc)
    first = r.oms._flatten_at
    reposts(r, doc, 90)
    assert r.oms._flatten_at == first
    over()
    asked = r.clock()
    r.submit(dict(doc))
    assert len(sells_sent(r)) == 1 and r.oms._flatten_at == asked


def test_guard_t2_a_stop_lost_without_a_crash_still_counts_as_missing(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    r.submit(doc)
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.b.fail_next_place = "never_arrived"
    polls(r, 200, until=lambda: bool(r.b.resting_stops(OCC)))
    assert t.rerests == 1 and "PROTECT_MISSING" in r.pages


def test_guard_t1_executions_own_held_flatten_is_paged_at_every_poll(tmp_path: Path) -> None:
    r, _ = opened(tmp_path)
    _halt(r)
    r.kill(3)
    polls(r, 15)
    assert r.pages.count("FLATTEN_DEFERRED_T1") == 3


# ---- the safety review of a lost order's settlement (V3) ----------------------------------------------------------
def _lost_sell(
    tmp_path: Path, ids_only: bool = True, qty: int = 1, sells: int = 1, after_s: float = 121
) -> tuple[Rig, Trade]:
    """A sell the broker never got, its process dead, the next one holding the lease. `ids_only`: only lookups by our
    own order id get no answer; else no lookup of one order does."""
    r, t = opened(tmp_path, qty)

    def dies(req: OrderRequest) -> None:
        if is_sell(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r, qty=sells))
    r.clock.sleep(after_s)
    if after_s < 121:
        r.lease_store.rows.clear()  # the lease is not what is measured
    next_process(r)
    r.pages.clear()
    if ids_only:

        def lost(*_a: Any, **_kw: Any) -> Any:
            raise TransportError("lookup timeout")

        r.b.get_by_client_id = lost  # type: ignore[method-assign]
    else:
        r.b.fail_gets = 10**6
    return r, r.oms.trades[t.trade_id]


@pytest.mark.parametrize("error", [TransportError("history"), BrokerRejected(403, "read refused")])
def test_v3_1_a_history_that_cannot_be_read_never_settles_a_lost_order(tmp_path: Path, error: BrokerError) -> None:
    r, t = _lost_sell(tmp_path)
    real = r.b.orders_since

    day = r.clock().astimezone(ET).replace(hour=0, minute=0, second=0, microsecond=0)
    starts: list[dt.datetime] = []  # the list of the day, for what the process before may have sent (`find_lost`)
    looks: list[dt.datetime] = []  # the history from just before the send, for this one sell (the resolver's)

    def unread(after: dt.datetime, **_kw: Any) -> Any:
        (starts if after == day else looks).append(r.clock())
        raise error

    r.b.orders_since = unread  # type: ignore[method-assign]
    assert polls(r, 120, until=lambda: "NO_STOP_ORDER_UNKNOWN_T1" in r.pages) <= 60
    polls(r, 120)
    leg = r.outbox.legs[t.exit_cids[-1]]
    assert leg.unresolved and r.b.working(OCC) == [] and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1
    assert len(looks) > 1
    assert all((b - a).total_seconds() >= 10 for a, b in itertools.pairwise(looks))  # a page of calls, not each poll
    assert len(starts) == len(set(starts))  # once a poll at most; behind the adapter's pauses it is less
    r.b.orders_since = real  # type: ignore[method-assign]
    assert polls(r, 60, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 20  # asked again


def test_v3_1_one_failed_look_in_the_history_is_asked_again_and_not_paged(tmp_path: Path) -> None:
    r, t = _lost_sell(tmp_path)
    real, looks = r.b.orders_since, [0]

    def once(after: dt.datetime, **_kw: Any) -> Any:
        looks[0] += 1
        if looks[0] == 1:
            raise TransportError("history")
        return real(after)

    r.b.orders_since = once  # type: ignore[method-assign]
    polls(r, 60, until=lambda: looks[0] == 1)
    assert r.outbox.legs[t.exit_cids[-1]].unresolved and r.b.working(OCC) == []
    assert polls(r, 60, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 20
    assert not [x for x in r.pages if x.startswith("NO_STOP")]


def test_v3_2_lookups_that_fail_for_hours_never_stop_the_poll(tmp_path: Path) -> None:
    r, t = _lost_sell(tmp_path)
    r.oms.s.resolver._failed[t.exit_cids[-1]] = 5000  # what hours of polls reach
    polls(r, 120)
    assert len(r.b.resting_stops(OCC)) == 1


def _lost_stop(tmp_path: Path) -> tuple[Rig, Trade]:
    """The broker ended the stop; the one sent in its place never arrived, and its process is dead."""
    r, t = opened(tmp_path)
    r.b.cancel(r.b.resting_stops(OCC)[0].id)

    def dies(req: OrderRequest) -> None:
        if is_stop(req):
            r.b.on_place.clear()
            raise ProcessDied

    r.b.on_place.append(dies)
    with pytest.raises(ProcessDied):
        polls(r, 5)
    r.lease_store.rows.clear()  # the lease is not what is measured
    next_process(r)
    r.pages.clear()

    def lost(*_a: Any, **_kw: Any) -> Any:
        raise TransportError("lookup timeout")

    r.b.get_by_client_id = lost  # type: ignore[method-assign]
    return r, r.oms.trades[t.trade_id]


def _watched(r: Rig, t: Trade, n: int) -> list[str]:
    """`n` orders of the day already settled ABSENT, older than any other in the outbox."""
    old = {}
    for i in range(n):
        leg = copy.copy(r.outbox.legs[t.entry_cid])
        leg.cid, leg.intent_id, leg.state, leg.broker_id = f"{t.entry_cid[:-1]}{i + 4}", f"other{i}", S.ABSENT, None
        old[leg.cid] = leg
    now = dict(r.outbox.legs)
    r.outbox.legs.clear()
    r.outbox.legs.update({**old, **now})
    return list(old)


@pytest.mark.parametrize("n", [5, 8])
def test_v3_3_absent_legs_that_are_only_watched_never_starve_a_lost_stop(tmp_path: Path, n: int) -> None:
    r, t = _lost_stop(tmp_path)
    _watched(r, t, n)
    assert polls(r, 600, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 60


def test_guard_v3_3_absent_legs_take_turns_while_a_lost_stop_is_looked_up(tmp_path: Path) -> None:
    r, t = _lost_stop(tmp_path)
    watched = _watched(r, t, 5)
    r.b.fail_reads = 10**6  # no view: the stop stays unresolved throughout
    real, seen = r.oms.s.resolver.resolve, []

    def resolve(leg: Any) -> Any:
        seen.append((r.clock(), leg.cid))
        return real(leg)

    r.oms.s.resolver.resolve = resolve  # type: ignore[method-assign]
    polls(r, 300)
    assert set(watched) <= {c for _, c in seen}
    for at, _ in seen:
        assert len([1 for x, _ in seen if 0 <= (at - x).total_seconds() < 60]) <= 5  # the cap of all legs stands


def _slept(r: Rig) -> Callable[[], float]:
    """The time that really goes by from now on: every sleep, the gateway's own included, whatever the clock says."""
    total, last = [0.0], [r.clock()]

    def slept() -> None:
        total[0] += max((r.clock() - last[0]).total_seconds(), 0.0)  # a clock set back: that one sleep is not counted
        last[0] = r.clock()

    r.clock.on_sleep.append(slept)
    return lambda: total[0]


@pytest.mark.parametrize("back_s", [300, 3600])
@pytest.mark.parametrize("when", ["before the start", "after the start"])
@pytest.mark.parametrize(("what", "least", "most"), [("stop", 20, 60), ("sell", 120, 180)])
def test_v3_4_a_clock_set_back_holds_a_lost_order_no_longer_than_its_window(
    tmp_path: Path, what: str, least: int, most: int, when: str, back_s: int
) -> None:
    r, _ = _lost_stop(tmp_path) if what == "stop" else _lost_sell(tmp_path, after_s=0)
    r.clock.t -= dt.timedelta(seconds=back_s if when == "before the start" else 0)
    if when == "before the start":
        lookup = r.b.get_by_client_id
        r.lease_store.rows.clear()  # the rig's lease reads the clock that was set back, the real one the database's
        next_process(r)
        r.b.get_by_client_id = lookup  # type: ignore[method-assign]
    slept = _slept(r)
    if when == "after the start":
        polls(r, 4)
        r.clock.t -= dt.timedelta(seconds=back_s)
        r.lease_store.rows.clear()
    polls(r, 9000, until=lambda: len(r.b.resting_stops(OCC)) == 1)
    assert least <= slept() <= most


def test_guard_v3_4_an_order_sent_after_the_clock_was_set_back_still_has_its_whole_window(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.oms.s.resolver.sweep()
    r.clock.t -= dt.timedelta(hours=1)
    r.oms.s.resolver.sweep()
    leg = r.outbox.sent("exit", t.trade_id, t.engine, _a_sell(r, t), must_journal=False)
    start = r.clock()
    while leg.state is not S.ABSENT and (r.clock() - start).total_seconds() < 600:
        r.clock.sleep(5)
        r.oms.s.resolver.sweep()
    assert (r.clock() - start).total_seconds() >= 120


def _a_sell(r: Rig, t: Trade) -> OrderRequest:
    return dataclasses.replace(
        r.outbox.legs[t.entry_cid].request, client_order_id=t.entry_cid.replace("-e0", "-x0"), side="sell"
    )


def test_v3_5_a_page_goes_out_once_when_the_trades_file_cannot_be_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _lost_sell(tmp_path)
    r.b.fail_reads = 10**6
    t.page_no = 0
    real, failed = r.oms.save, [0]

    def save(x: Trade) -> None:
        if failed[0] == 0:
            failed[0] = 1
            raise OSError("disk full")
        real(x)

    monkeypatch.setattr(r.oms, "save", save)
    monkeypatch.setattr(r.gw.trade_watch, "_stops", lambda: None)  # NO_KNOWN_STOP would number the trade first (QP)
    polls(r, 120)
    assert failed[0] == 1 and r.pages.count("NO_STOP_ORDER_UNKNOWN_T1") == 1


@pytest.mark.parametrize("asks", ["kill 3", "session end", "engine flatten"])
@pytest.mark.parametrize("sells", [1, 2])
def test_a_lost_sell_never_keeps_a_closer_from_selling_every_lot(tmp_path: Path, asks: str, sells: int) -> None:
    """The lost sell was of one lot, or of both. Lookups by our own order id stay unanswered throughout. The closer
    waits out the lost sell's 120 s, no longer; an engine posts its flatten again every 10 s until it is done."""
    r, t = _lost_sell(tmp_path, qty=2, sells=sells, after_s=0)
    r.arm()
    r.fill_sells_when_sleeping(OCC)
    if asks == "kill 3":
        r.kill(3)
    elif asks == "session end":
        r.clock.t = r.clock.t.replace(hour=20, minute=51, second=0)
        r.lease_store.rows.clear()
    slept, posted = _slept(r), [-10.0]
    doc = exit_intent(r, "flatten", qty=2) if asks == "engine flatten" else None

    def look() -> bool:
        if doc is not None and t.held and slept() - posted[0] >= 10:
            posted[0] = slept()
            r.submit(doc)
        return t.held == 0

    _never_over(r, 600, until=look)
    assert slept() <= 150
    assert sold(r) == 2 and r.b.working(OCC) == [] and r.b.held_qty(OCC) == 0


def test_v3_4_a_second_stop_waits_no_longer_for_a_clock_set_back(tmp_path: Path) -> None:
    """The second stop rests, the clock goes back an hour, and the broker ends that stop: the next one rests in its
    place at once, not an hour later."""
    r, t = _lost_sell(tmp_path, qty=2)
    polls(r, 60, until=lambda: len(r.b.resting_stops(OCC)) == 2)
    (extra,) = [x for x in r.b.resting_stops(OCC) if x.id != t.stop_broker_id]
    slept = _slept(r)
    r.clock.t -= dt.timedelta(hours=1)
    r.lease_store.rows.clear()
    r.b.cancel(extra.id)
    polls(r, 9000, until=lambda: sum(x.qty for x in r.b.resting_stops(OCC)) == 2)
    assert slept() <= 60


def test_v3_4_an_order_recorded_ahead_of_the_clock_is_looked_for_in_the_whole_session(tmp_path: Path) -> None:
    """The clock ran an hour ahead when the sell went out and was set right after: its record is in the future."""
    r, _ = opened(tmp_path)
    die_after_accept(r, is_sell, "unanswered")
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r))
    (rec,) = [x for x in r.b.working(OCC) if x.type == "limit"]
    r.lease_store.rows.clear()
    next_process(r)
    leg = r.outbox.legs[rec.cid]
    leg.sent_at += dt.timedelta(hours=1)
    asked: list[dt.datetime] = []
    real = r.b.orders_since
    r.b.orders_since = lambda after: asked.append(after) or real(after)  # type: ignore
    r.b.get_by_client_id = lambda *_a, **_kw: None  # type: ignore
    r.oms.s.resolver.resolve(leg)
    assert rec.submitted_at is not None and asked[0] < rec.submitted_at and leg.broker_id == rec.id


def test_v3_1_a_lookup_the_broker_refuses_is_a_lookup_without_an_answer(tmp_path: Path) -> None:
    r, _ = _lost_sell(tmp_path)

    def refused(*_a: Any, **_kw: Any) -> Any:
        raise BrokerRejected(403, "read refused")

    r.b.get_by_client_id = refused  # type: ignore[method-assign]
    assert polls(r, 120, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 60
