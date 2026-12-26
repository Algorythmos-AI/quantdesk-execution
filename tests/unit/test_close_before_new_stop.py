"""KR-1: a close that has asked a stop away gets its sell before a new stop is rested.

The cancel of a stop may land after the hold of its exit has run out, or between two polls. The gateway then rested a
new stop first, which the closer cancelled again: at some speeds of the broker for ever, and nothing was sold. Now the
closer tries its sell once before, and only when the stop is known to have ended. What it cannot sell is under a stop
again in the same poll once the hold's 15 s are over; within them it can be without a stop for up to 15 s, as before.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.kill import KillFiles

from doubles.night import ENGINES, Lots, PatientRig, Uncovered, run, sells, slow_broker
from doubles.real_reads import RealReads
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.budget import BudgetExhausted
from quantdesk_execution.kill.controller import KillController
from quantdesk_execution.lease.lease import LeaseError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.risk.standing import LATE

ENGINE = "options_clone"
OCC = "ABC261231C00020000"
OTHER = "ABC261231C00021000"
SPEEDS = [(1.0, 12.0), (1.0, 20.0), (3.0, 8.0), (5.0, 12.0), (1.0, 40.0)]  # a read, a cancel's landing, in seconds
WHYS = ["kill", "session", "expiry", "silent"]


def _entry(r: PatientRig, occ: str, *, fill: bool = True, qty: int = 1) -> Trade:
    r.clock.sleep(1)  # a later decision: a new intent id
    r.quotes.set(occ, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, occ=occ, qty=qty, limit=2.0, stop=1.5, max_loss=1000, ttl=120)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    if fill:
        r.b.fill(t.entry_cid, "2.00")
        r.gw.poll()
        assert t.held == qty and len(r.b.resting_stops(occ)) == 1
    return t


def _held(tmp_path: Path, why: str = "kill", *, lax: bool = False, qty: int = 1) -> tuple[PatientRig, Trade]:
    at = {"session": dt.time(15, 20), "expiry": dt.time(14, 20)}.get(why, dt.time(10, 30))
    r = PatientRig(tmp_path, now=dt.datetime.combine(dt.date(2026, 12, 22), at, tzinfo=ET))
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
    r.b.holds_lots_back = not lax
    return r, _entry(r, OCC, qty=qty)


def _start(r: PatientRig, why: str, monkeypatch: pytest.MonkeyPatch) -> tuple[str, ...]:
    """The closer `why` is due from here on. Returns the engines that still beat."""
    if why == "kill":
        r.kill(3, ENGINE)
    elif why == "session":
        r.clock.t = r.clock.t.astimezone(ET).replace(hour=15, minute=49, second=50)
    elif why == "expiry":
        monkeypatch.setattr(r.gw, "_is_expiry", lambda contract: True)
        r.clock.t = r.clock.t.astimezone(ET).replace(hour=14, minute=44, second=50)
    else:
        monkeypatch.setattr(r.gw.standing, "_silent", lambda engine: engine == ENGINE)
    return ENGINES


def _until(r: PatientRig, reached: Callable[[], bool], beat: tuple[str, ...] = ENGINES) -> None:
    for _ in range(60):
        if reached():
            return
        run(r, 1, every=2, beat=beat)
    raise AssertionError("not reached")


def _stops_sent(r: PatientRig, occ: str = OCC) -> int:
    return sum(x.symbol == occ and x.side == "sell" and x.type == "stop" for x in r.b.orders.values())


def _hide(r: PatientRig, t: Trade, answer: str) -> Any:
    """The broker's list no longer shows the trade's stop, which is as it was, and its lookups fail or say 404."""
    stop, real = r.b.orders[t.stop_broker_id], r.b.get
    stop.hidden = True

    def get(broker_order_id: str, *, priority: bool = False) -> Any:
        if broker_order_id == stop.id:
            r.clock.sleep(0.1)
            if answer == "dead":
                raise TransportError("lookup timeout")
            return None
        return real(broker_order_id, priority=priority)

    r.b.get = get  # type: ignore[method-assign]
    return stop


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize(("read", "land"), SPEEDS)
@pytest.mark.parametrize("why", WHYS)
def test_kr1_the_sell_goes_before_a_new_stop_whenever_the_cancel_lands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why: str, read: float, land: float, lax: bool
) -> None:
    r, t = _held(tmp_path, why, lax=lax)
    beat = _start(r, why, monkeypatch)
    asked = slow_broker(r, read=read, cancel=land)
    r.fill_sells_when_sleeping(OCC)
    lots, bare = Lots(r), Uncovered(r, OCC)
    run(r, 200, every=2, beat=beat)
    assert t.held == 0 and len(sells(r, OCC)) == 1
    assert len(asked) == 1 and _stops_sent(r) == 1  # one round: no second stop, and no second cancel
    assert not lots.oversold
    # from its landing: the poll in which it lands ends, 2 s to the next one, whose reads come before the sell
    assert bare.longest <= 2 + 8 * read


@pytest.mark.parametrize(("read", "land"), [(1.0, 20.0), (5.0, 12.0)])
def test_kr1_a_late_trade_is_not_left_to_its_next_minute(tmp_path: Path, read: float, land: float) -> None:
    """Its first stop came late: closed a try a minute, and each new stop would start the round again."""
    r = PatientRig(tmp_path, now=dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET))
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, occ=OCC, qty=1, limit=2.0, stop=1.5, max_loss=300, ttl=120)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.clock.sleep(65)
    slow_broker(r, read=read, cancel=land)
    r.fill_sells_when_sleeping(OCC)
    lots = Lots(r)
    run(r, 200, every=2)
    assert t.held == 0 and _stops_sent(r) == 1 and len(sells(r, OCC)) == 1 and not lots.oversold


def test_kr1_an_entry_that_never_filled_does_not_bring_the_round_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _held(tmp_path)
    other = _entry(r, OTHER, fill=False)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=5.0, cancel=12.0)
    r.fill_sells_when_sleeping(OCC)
    lots, bare = Lots(r), Uncovered(r, OCC)
    run(r, 200, every=2)
    assert t.held == 0 and _stops_sent(r) == 1 and other.filled_qty == 0
    assert bare.longest <= 2 + 12 * 5.0
    assert not lots.oversold and not sells(r, OTHER)


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("answer", ["dead", "404"])
def test_kr1_a_stop_missing_from_the_list_is_not_sold_beside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, lax: bool
) -> None:
    """It still rests at the broker, which has not taken the cancel: nothing says that it ended."""
    r, t = _held(tmp_path, lax=lax)
    _start(r, "kill", monkeypatch)
    monkeypatch.setattr(r.b, "cancel", lambda broker_order_id, *, protective=True: None)
    run(r, 4, every=2)
    assert t.exit_hold_stop == t.stop_broker_id
    stop = _hide(r, t, answer)
    lots = Lots(r)
    run(r, 60, every=2)
    assert stop.status == "new" and not r.gw.oms.awaited_stop_ended(t)
    assert not sells(r, OCC) and _stops_sent(r) == 1 and not lots.oversold


@pytest.mark.parametrize("arrived", [True, False])
def test_kr1_nothing_goes_beside_an_early_sell_whose_answer_was_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrived: bool
) -> None:
    r, _ = _held(tmp_path, lax=True)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=3.0, cancel=8.0)
    real, sent = r.b.place, list[Any]()

    def place(req: Any) -> Any:
        if req.type == "stop" or sent:
            return real(req)
        sent.append(req)
        if arrived:
            real(req)
        raise TransportError("timeout")

    monkeypatch.setattr(r.b, "place", place)
    lots = Lots(r)
    _until(r, lambda: bool(sent))
    assert _stops_sent(r) == 1  # not in that poll either
    # what the broker took works its time and is then taken back, as any sell; no stop ever rests beside it
    run(r, 60, every=2)
    assert len(sells(r, OCC)) >= int(arrived) and not lots.oversold


@pytest.mark.parametrize(
    "why", ["kill", "session", "expiry", "silent kill", "silent session", "silent expiry", "late kill"]
)
def test_kr1_a_try_that_sends_nothing_ends_in_a_stop_that_stays_for_the_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    r, t = _held(tmp_path, why.rsplit(maxsplit=1)[-1])
    if why.startswith("late"):
        r.gw.oms.note(t, LATE)
    if why.startswith("silent"):
        _start(r, "silent", monkeypatch)
    beat = _start(r, why.rsplit(maxsplit=1)[-1], monkeypatch)
    # with two closers the cancel lands inside the first one's look at it, just before the 15 s are over
    slow_broker(r, read=1.0 if " " in why else 3.0, cancel=12.0 if " " in why else 8.0)
    r.fill_sells_when_sleeping(OCC)
    real = r.b.position

    def position(symbol: str) -> Any:
        if _stops_sent(r) == 1 and not r.b.resting_stops(OCC) and not sells(r, OCC):
            raise TransportError("timeout")
        return real(symbol)

    monkeypatch.setattr(r.b, "position", position)
    _until(r, lambda: _stops_sent(r) == 2, beat)
    # the poll that could not read the position has rested the stop, and kill 3 has not asked it away again
    assert len(r.b.resting_stops(OCC)) == 1 and not r.gw.oms._cancel_asked(t.stop_broker_id)
    run(r, 120, every=2, beat=beat)
    assert t.held == 0 and _stops_sent(r) == 2 and len(sells(r, OCC)) == 1


def test_kr1_a_kill_taken_back_brings_the_stop_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=8.0)
    _until(r, lambda: bool(t.exit_hold_stop))
    KillFiles(r.control, ENGINE, engines=r.engines).clear("engine", "owner", "TEST", r.clock())
    run(r, 25, every=2)
    assert t.held == 1 and not sells(r, OCC) and len(r.b.resting_stops(OCC)) == 1


@pytest.mark.parametrize("why", ["kill", "silent"])
def test_kr1_with_the_lease_store_lost_its_own_rule_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    """The cancel has landed, and the hold of the exit is over."""
    r, t = _held(tmp_path)
    _start(r, why, monkeypatch)
    slow_broker(r, read=1.0, cancel=12.0)
    _until(r, lambda: bool(t.exit_hold_stop))
    r.clock.sleep(20)
    assert not r.b.resting_stops(OCC) and not r.gw.oms._hold_active(t)
    r.gw._view()
    tried = list[str]()
    monkeypatch.setattr(r.gw.oms, "flatten_isolated", lambda t, reason, *a: tried.append(reason))
    monkeypatch.setattr(r.gw.oms.s.outage, "lost", lambda: True)
    r.gw.standing.ahead()
    assert not tried
    monkeypatch.setattr(r.gw.oms.s.outage, "lost", lambda: False)
    r.gw.standing.ahead()
    assert tried == [{"kill": "KILL_3", "silent": "ENGINE_SILENT"}[why]]


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("filled", [1, 2])
def test_kr1_a_stop_that_filled_before_its_cancel_landed_is_not_sold_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filled: int, lax: bool
) -> None:
    r, t = _held(tmp_path, lax=lax, qty=2)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=3.0, cancel=8.0)
    r.fill_sells_when_sleeping(OCC)
    lots = Lots(r)
    _until(r, lambda: bool(t.exit_hold_stop))
    assert t.held == 2
    r.b.fill(t.stop_broker_id, "1.50", filled)
    run(r, 120, every=2)
    assert t.held == 0 and sum(x.qty for x in sells(r, OCC)) == 2 - filled
    assert r.b.held_qty(OCC) == 0 and not lots.oversold


@pytest.mark.parametrize("before", ["nothing", "silent"])
def test_kr1_a_kill_set_inside_a_poll_is_acted_on_in_that_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    """Also when the closers' own step has tried the trade already for its silent engine."""
    r, _ = _held(tmp_path)
    reasons, ahead, real = list[str](), r.gw.standing.ahead, r.gw.oms.flatten_isolated

    def killed() -> None:
        ahead()
        if before == "silent":
            r.gw.standing._gone_on.add(next(iter(r.gw.oms.trades)))
        r.kill(3, ENGINE)

    def close(t: Trade, why: str, *a: Any) -> bool:
        reasons.append(why)
        return real(t, why, *a)

    monkeypatch.setattr(r.gw.standing, "ahead", killed)
    monkeypatch.setattr(r.gw.oms, "flatten_isolated", close)
    run(r, 1, every=2)
    assert reasons == ["KILL_3"] and len(sells(r, OCC)) == 1


@pytest.mark.parametrize("sold", [True, False])
def test_kr1_the_lease_lost_after_the_early_try_sends_nothing_more_in_that_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sold: bool
) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=3.0, cancel=8.0)
    r.fill_sells_when_sleeping(OCC)
    lots = Lots(r)
    ahead, lease, position = r.gw.standing.ahead, r.gw.lease.assert_may_reduce, r.b.position
    lost, orders = list[bool](), list[int]()

    def unread(symbol: str) -> Any:
        raise TransportError("timeout")

    def refuse() -> None:
        raise LeaseError("LEASE_NOT_HELD")

    def step() -> None:
        ended = not r.b.resting_stops(OCC) and not lost
        if ended and not sold:
            monkeypatch.setattr(r.b, "position", unread)
        ahead()
        monkeypatch.setattr(r.b, "position", position)
        if ended:
            lost.append(True)
            orders.append(len(r.b.orders))
            monkeypatch.setattr(r.gw.lease, "assert_may_reduce", refuse)

    monkeypatch.setattr(r.gw.standing, "ahead", step)
    _until(r, lambda: bool(lost))
    assert len(r.b.orders) == orders[0] and len(sells(r, OCC)) == int(sold)
    monkeypatch.setattr(r.gw.lease, "assert_may_reduce", lease)
    run(r, 120, every=2)
    assert t.held == 0 and len(sells(r, OCC)) == 1 and not lots.oversold


def test_kr1_a_kill_controller_without_a_gateway_closes_at_kill_3(tmp_path: Path) -> None:
    r, _ = _held(tmp_path)
    r.kill(3, ENGINE)
    alone = KillController(r.control, r.gw.oms, r.page, r.gw.hb, r.engines)
    alone.apply([ENGINE], {p.symbol: p for p in r.b.positions()}, r.b.open_orders(), market_halt=False)
    assert len(sells(r, OCC)) == 1


def test_kr1_asking_whether_the_stop_has_ended_uses_no_call_the_trade_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    reads = RealReads(r)
    slow_broker(r, read=1.0, cancel=12.0)
    r.fill_sells_when_sleeping(OCC)
    _until(r, lambda: bool(t.exit_hold_stop))
    r.clock.sleep(20)  # the hold is over, and the cancel has landed
    with pytest.raises(BudgetExhausted):
        while True:
            reads.budget.take("priority")
    held = r.gw.oms.s.holding(t.trade_id)
    assert held >= 2
    r.gw.oms.awaited_stop_ended(t)
    assert r.gw.oms.s.holding(t.trade_id) == held
    run(r, 90, every=2)
    assert t.held == 0 and len(sells(r, OCC)) == 1


def test_kr1_an_early_step_that_fails_leaves_the_close_to_the_same_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=5.0, cancel=12.0)
    r.fill_sells_when_sleeping(OCC)

    def broken(t: Trade) -> bool:
        raise RuntimeError

    monkeypatch.setattr(r.gw.oms, "awaited_stop_ended", broken)
    _until(r, lambda: _stops_sent(r) == 2)  # as without the step
    assert r.gw.oms._cancel_asked(t.stop_broker_id)  # kill 3 has worked the trade in that very poll
    monkeypatch.undo()
    r.kill(3, ENGINE)
    run(r, 120, every=2)
    assert t.held == 0 and len(sells(r, OCC)) == 1


def test_kr1_a_restart_between_the_cancel_and_the_sell_sells_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=12.0)
    r.fill_sells_when_sleeping(OCC)
    lots = Lots(r)
    _until(r, lambda: bool(t.exit_hold_stop))
    r.clock.sleep(20)
    r.restart()
    run(r, 60, every=2)
    assert len(sells(r, OCC)) == 1 and r.b.held_qty(OCC) == 0 and not lots.oversold


def test_kr1_the_lease_store_lost_and_back_within_one_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=20.0)
    r.fill_sells_when_sleeping(OCC)
    lots = Lots(r)
    _until(r, lambda: bool(t.exit_hold_stop))
    r.lease_store.down = True
    run(r, 16, every=2)
    r.lease_store.down = False
    run(r, 90, every=2)
    assert t.held == 0 and len(sells(r, OCC)) == 1 and not lots.oversold


def test_kr1_another_trades_first_stop_does_not_wait_for_the_early_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry fills while the first trade's cancel is on its way: its stop goes with the first poll that shows it."""
    r, t = _held(tmp_path)
    other = _entry(r, OTHER, fill=False)
    slow_broker(r, read=3.0, cancel=12.0)
    monkeypatch.setattr(r.gw, "own_close", lambda x: "KILL_3" if x is t else "")
    monkeypatch.setattr(r.gw.kill, "apply", lambda *a, **k: r.gw.standing.own_close(t, "KILL_3", *a[1:3]))
    _until(r, lambda: bool(t.exit_hold_stop))
    r.clock.sleep(20)
    r.b.fill(other.entry_cid, "2.00")
    at = r.clock()
    _until(r, lambda: bool(r.b.resting_stops(OTHER)))
    stop = r.b.resting_stops(OTHER)[0].submitted_at
    assert stop is not None and (stop - at).total_seconds() <= 16  # as without the early step
    assert len(sells(r, OCC)) == 1 and _stops_sent(r) == 1


@pytest.mark.parametrize("lax", [False, True])
def test_kr1_a_stop_whose_read_the_broker_refuses_is_not_known_to_have_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lax: bool
) -> None:
    r, t = _held(tmp_path, lax=lax)
    _start(r, "kill", monkeypatch)
    r.fill_sells_when_sleeping(OCC)
    monkeypatch.setattr(r.b, "cancel", lambda broker_order_id, *, protective=True: None)
    run(r, 4, every=2)
    stop, real = r.b.orders[t.stop_broker_id], r.b.get

    def refused(broker_order_id: str, *, priority: bool = False) -> Any:
        if broker_order_id == stop.id:
            raise BrokerRejected(403, "refused")
        return real(broker_order_id, priority=priority)

    stop.hidden = True
    monkeypatch.setattr(r.b, "get", refused)
    lots = Lots(r)
    run(r, 60, every=2)
    assert not r.gw.oms.awaited_stop_ended(t)
    assert not sells(r, OCC) and _stops_sent(r) == 1 and not lots.oversold
    r.b.fill(stop.id, "1.50")  # it filled, and the broker answers again
    monkeypatch.setattr(r.b, "get", real)
    run(r, 60, every=2)
    assert t.held == 0 and not sells(r, OCC) and r.b.held_qty(OCC) == 0


def test_kr1_the_early_step_does_not_ask_for_the_stop_of_an_engines_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It goes on when the engine posts it again, so the early step does not ask for its stop."""
    r, t = _held(tmp_path)
    monkeypatch.setattr(r.b, "cancel", lambda broker_order_id, *, protective=True: None)
    r.submit(r.intent("exit", engine=ENGINE, option=True, occ=OCC, qty=1, limit=1.9, stop=None))
    assert t.exit_hold_stop == t.stop_broker_id != ""
    _hide(r, t, "404")
    asked, real = list[str](), r.gw.oms.awaited_stop_ended

    def ended(x: Trade) -> bool:
        asked.append(x.trade_id)
        return real(x)

    monkeypatch.setattr(r.gw.oms, "awaited_stop_ended", ended)
    run(r, 20, every=2)
    assert not asked


def test_kr1_a_stock_under_its_entrys_own_stop_is_sold_before_a_new_one(tmp_path: Path) -> None:
    r = PatientRig(tmp_path, now=dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET))
    r.arm()
    _, t = r.entered(qty=10)
    r.gw.poll()
    assert t.stop_is_leg and len(r.b.resting_stops("ABC")) == 1
    r.kill(3)
    slow_broker(r, read=5.0, cancel=12.0)
    r.fill_sells_when_sleeping("ABC")
    lots = Lots(r)
    run(r, 200, every=2)
    assert t.held == 0 and len(sells(r, "ABC")) == 1 and not lots.oversold
    assert not t.protect_cids  # no stop of the gateway's own was ever sent


@pytest.mark.parametrize(
    ("why_not", "page", "seconds"), [("no quote", "FLATTEN_DEFERRED", 240), ("refused", "FLATTEN_NOT_FLAT", 330)]
)
def test_kr1_what_can_never_be_sold_stays_under_a_stop_with_a_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why_not: str, page: str, seconds: int
) -> None:
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=12.0)
    _until(r, lambda: bool(t.exit_hold_stop))
    real = r.b.place

    def place(req: Any) -> Any:
        if req.type != "stop":
            raise BrokerRejected(403, "refused")
        return real(req)

    if why_not == "refused":
        monkeypatch.setattr(r.b, "place", place)
    else:
        r.quotes.q.pop(OCC)
    lots = Lots(r)
    run(r, seconds, every=2)  # without a quote a flatten may go by the broker's own mark after 5 minutes
    assert t.held == 1 and not sells(r, OCC) and len(r.b.resting_stops(OCC)) == 1 and not lots.oversold
    assert any(p.startswith(page) for p in r.pages)


@pytest.mark.parametrize("stopped", [True, False])
@pytest.mark.parametrize("read", [1.0, 3.0, 5.0])
def test_kr1_with_one_trade_the_rule_for_first_stops_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: float, stopped: bool
) -> None:
    """Kill 3 with one trade: held under its stop, or just filled and never stopped. Its orders go out at the same
    seconds without the rule, so its own missing stop does not hold back its own sell."""

    def night(folder: Path, rule: bool) -> list[tuple[str, str, float]]:
        r = PatientRig(folder, now=dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET))
        r.arm()
        t = _entry(r, OCC, fill=stopped)
        if not rule:
            monkeypatch.setattr(r.gw.standing, "_first_stops_go_first", lambda: None)
        slow_broker(r, read=read, cancel=12.0)
        r.kill(3, ENGINE)
        r.fill_sells_when_sleeping(OCC)
        if not stopped:
            r.b.fill(t.entry_cid, "2.00")
        start = r.clock()
        run(r, 150, every=2)
        assert t.held == 0 and len(sells(r, OCC)) == 1
        sent = [x for x in r.b.orders.values() if x.side == "sell" and x.submitted_at is not None]
        return [(x.type, x.status, (x.submitted_at - start).total_seconds()) for x in sent if x.submitted_at]

    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    assert night(tmp_path / "with", True) == night(tmp_path / "without", False)


def _fills_without_a_price(
    r: PatientRig, t: Trade, patch: pytest.MonkeyPatch, *, after: float, price_after: float | None, shown_for: float
) -> str:
    """The stop, asked away, fills `after` seconds later. The broker says so without a price, for `price_after`
    seconds, and its positions still show the lot, as free, for `shown_for` seconds."""
    _until(r, lambda: bool(t.exit_hold_stop))
    stop, real = r.b.orders[t.stop_broker_id], r.b.positions
    shown = [dataclasses.replace(x, qty_available=x.qty) for x in real()]
    r.clock.sleep(0.1)
    fills = r.clock() + dt.timedelta(seconds=after)
    done, price = list[bool](), list[Any]()

    def step() -> None:
        if not done and r.clock() >= fills and stop.status == "new":
            done.append(True)
            r.b.fill(stop.id, "1.50")
            price.append(stop.avg)
            stop.avg = None
        if price and price_after is not None and r.clock() >= fills + dt.timedelta(seconds=price_after):
            stop.avg = price.pop()

    gone = fills + dt.timedelta(seconds=shown_for)
    patch.setattr(r.b, "positions", lambda: shown if done and r.clock() < gone else real())
    r.clock.on_sleep.append(step)
    return stop.id


def _below_the_stop(r: PatientRig, stop: str) -> None:
    """The market stays below the stop, so one that is rested again fills at once."""

    def market() -> None:
        for x in r.b.resting_stops(OCC):
            if x.id != stop:
                r.b.fill(x.id, "1.50")

    r.clock.on_sleep.append(market)


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("after", [6.0, 8.3, 9.0, 10.0, 13.0, 15.0])
def test_kr1_a_stop_that_filled_without_a_price_is_not_sold_beside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: float, lax: bool
) -> None:
    r, t = _held(tmp_path, lax=lax)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=20.0)
    r.fill_sells_when_sleeping(OCC)
    stop = _fills_without_a_price(r, t, monkeypatch, after=after, price_after=30.0, shown_for=20.0)
    _below_the_stop(r, stop)
    run(r, 90, every=2)
    assert r.b.orders[stop].filled == 1 and not sells(r, OCC)
    assert r.b.held_qty(OCC) == 0 and t.held == 0 and not r.b.resting_stops(OCC)
    assert _stops_sent(r) == 1


@pytest.mark.parametrize("lax", [False, True])
def test_kr1_a_sell_that_filled_without_a_price_is_not_sold_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lax: bool
) -> None:
    r, t = _held(tmp_path, lax=lax)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=0.3)
    real = r.b.positions
    shown = [dataclasses.replace(x, qty_available=x.qty) for x in real()]
    filled: list[tuple[Any, Any, dt.datetime]] = []

    def step() -> None:
        for x in sells(r, OCC):
            if x.status == "new":
                r.b.fill(x.id, str(x.limit))
                filled.append((x, x.avg, r.clock()))
                x.avg = None
        for x, price, at in filled:
            if r.clock() >= at + dt.timedelta(seconds=30):
                x.avg = price

    def positions() -> Any:
        return shown if filled and r.clock() < filled[0][2] + dt.timedelta(seconds=20) else real()

    monkeypatch.setattr(r.b, "positions", positions)
    r.clock.on_sleep.append(step)
    run(r, 90, every=2)
    assert len(sells(r, OCC)) == 1 and r.b.held_qty(OCC) == 0 and t.held == 0


def test_kr1_a_price_that_never_comes_is_paged_and_nothing_is_sold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _held(tmp_path, lax=True)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=20.0)
    r.fill_sells_when_sleeping(OCC)
    asked = r.clock()
    stop = _fills_without_a_price(r, t, monkeypatch, after=10.0, price_after=None, shown_for=600.0)
    _below_the_stop(r, stop)
    _until(r, lambda: t.state == "closed")
    assert (r.clock() - asked).total_seconds() <= 40
    run(r, 330, every=2)
    assert not sells(r, OCC) and r.b.held_qty(OCC) == 0 and _stops_sent(r) == 1
    assert r.pages.count("FILL_PRICE_MISSING") == 1
    assert t.result_unknown and "FLATTEN_NOT_FLAT" not in r.pages  # it is flat: only its result is not known
    entry = r.intent(engine=ENGINE, option=True, occ=OTHER, qty=1, limit=2.0, stop=1.5, max_loss=1000)
    assert "RESULT_UNKNOWN" in r.submit(entry).codes


def test_kr1_the_early_step_sells_no_lot_the_journal_knows_as_sold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier sell filled after the last poll had booked its trades. The early step goes before `sync` books it."""
    r, t = _held(tmp_path, lax=True)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=20.0)
    _until(r, lambda: bool(t.exit_hold_stop))
    stop = t.stop_broker_id
    r.b._cancel_now(r.b.orders[stop])
    leg = r.gw.oms.s.ob.legs[t.protect_cids[0]]
    earlier = dataclasses.replace(leg, cid=t.trade_id + "-x9", kind="exit", broker_id="b-earlier", state=S.FILLED)
    earlier.filled_qty, earlier.avg_price = 1, None
    r.gw.oms.s.ob.legs[earlier.cid] = earlier
    t.exit_cids.append(earlier.cid)
    r.gw.poll()
    assert t.held == 0 and not sells(r, OCC)


def test_kr1_the_early_step_pages_nothing_for_a_lot_the_journal_knows_as_sold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same with no quote: a close put off for want of one is paged, and this trade has nothing left to close."""
    r, t = _held(tmp_path, lax=True)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=20.0)
    _until(r, lambda: bool(t.exit_hold_stop))
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    leg = r.gw.oms.s.ob.legs[t.protect_cids[0]]
    earlier = dataclasses.replace(leg, cid=t.trade_id + "-x9", kind="exit", broker_id="b-earlier", state=S.FILLED)
    earlier.filled_qty, earlier.avg_price = 1, None
    r.gw.oms.s.ob.legs[earlier.cid] = earlier
    t.exit_cids.append(earlier.cid)
    r.quotes.q.pop(OCC, None)
    r.pages.clear()
    r.gw.poll()
    assert t.held == 0 and not sells(r, OCC)
    assert not [p for p in r.pages if "DEFERRED" in p], r.pages


def test_kr1_a_stop_whose_lookup_says_404_once_it_has_ended_is_sold_before_a_new_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its cancel was answered, and two views show its lots free: that is what an ordinary close accepts."""
    r, t = _held(tmp_path)
    _start(r, "kill", monkeypatch)
    slow_broker(r, read=1.0, cancel=12.0)
    r.fill_sells_when_sleeping(OCC)
    stop, real = r.b.orders[t.stop_broker_id], r.b.get

    def get(broker_order_id: str, *, priority: bool = False) -> Any:
        if broker_order_id == stop.id and stop.status == "canceled":
            r.clock.sleep(1.0)
            return None
        return real(broker_order_id, priority=priority)

    monkeypatch.setattr(r.b, "get", get)
    lots = Lots(r)
    run(r, 120, every=2)
    assert t.held == 0 and len(sells(r, OCC)) == 1 and _stops_sent(r) == 1 and not lots.oversold


def test_kr1_a_trade_left_without_a_stop_after_its_try_is_closed_in_the_same_poll(tmp_path: Path) -> None:
    r, t = _held(tmp_path)
    r.b.cancel(t.stop_broker_id)
    t.stop_broker_id = t.stop_cid = ""
    r.gw.standing._own_tried = {t.trade_id}
    r.gw.standing.own_close(t, "KILL_3", {p.symbol: p for p in r.b.positions()}, r.b.open_orders())
    assert len(sells(r, OCC)) == 1


def test_kr1_a_first_stop_that_fails_does_not_keep_the_other_trade_from_its_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t = _held(tmp_path)
    other = _entry(r, OTHER, fill=False)
    slow_broker(r, read=1.0, cancel=12.0)
    monkeypatch.setattr(r.gw, "own_close", lambda x: "KILL_3" if x is t else "")
    monkeypatch.setattr(r.gw.kill, "apply", lambda *a, **k: r.gw.standing.own_close(t, "KILL_3", *a[1:3]))
    _until(r, lambda: bool(t.exit_hold_stop))
    r.clock.sleep(20)
    r.b.fill(other.entry_cid, "2.00")
    real = r.gw.oms.sync

    def sync(x: Trade, *a: Any, **k: Any) -> None:
        if x is other:
            raise RuntimeError
        real(x, *a, **k)

    monkeypatch.setattr(r.gw.oms, "sync", sync)
    r.gw.standing.ahead()
    r.gw.poll()
    assert len(sells(r, OCC)) == 1 and _stops_sent(r) == 1
