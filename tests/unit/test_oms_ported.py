# Ported from trading-lab-research@96b66c09 tests/unit/test_oms_faults.py, test_oms_exit_hold.py, test_oms_multi.py, test_oms_deferred_move_partial.py; changes: the live OMS on the broker double, labels renamed off the old audit.
"""The production OMS's fault tests, on the new manager. The old files' `c1`..`m5` labels named an earlier audit;
they are renamed here so they cannot be mistaken for this repository's C/H/M items."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from doubles.rig import Rig
from quantdesk_execution.outbox.machine import S


def held(r: Rig, qty: int = 10) -> object:
    r.arm()
    return r.entered(qty=qty)[1]


# ---- test_oms_faults ----------------------------------------------------------------------------------------
def test_port_a_stop_out_closes_the_trade_with_the_stop_fill_price(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    r.b.fill(t.stop_broker_id, "18.90")  # type: ignore[attr-defined]
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "stop"  # type: ignore[attr-defined]
    assert t.exit_value == Decimal("189.00")  # type: ignore[attr-defined]


def test_port_a_broker_expiring_a_partially_filled_entry_is_a_position_with_a_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", qty=1)
    r.b.rec(t.entry_cid).status = "expired"
    r.b.stop_leg(t.entry_cid).status = "canceled"
    r.gw.poll()
    assert t.state == "open" and [s.qty for s in r.b.resting_stops("ABC")] == [1]


def test_port_a_submit_that_never_arrived_is_pending_and_never_resent(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "never_arrived"
    doc = r.intent()
    r.submit(doc)
    assert r.outbox.legs[r.trade(doc).entry_cid].state is S.PENDING_UNRESOLVED and r.b.orders == {}


def test_port_a_lost_response_is_resolved_by_id(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "lost_response"
    doc = r.intent()
    r.submit(doc)
    assert r.outbox.legs[r.trade(doc).entry_cid].state is S.WORKING and len(r.b.placed) == 1


def test_port_retries_and_restops_never_reuse_an_id(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    for _ in range(2):
        r.submit(r.intent("exit", qty=10, limit=25.0, stop=None, reason=f"T{_}"))  # far limit: unfilled, restopped
    assert len(r.b.placed) == len(set(r.b.placed))
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and t.state == "open"  # type: ignore[attr-defined]


def test_port_an_exit_is_deferred_when_the_stop_cancel_cannot_be_confirmed(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    r.b.slow_cancel = True
    res = r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    assert res.detail["flat"] is False and not [
        x for x in r.b.orders.values() if x.type == "limit" and x.side == "sell"
    ]
    assert t.notes[-1][1] == "EXIT_DEFERRED_STOP_UNCONFIRMED"  # type: ignore[attr-defined]


def test_port_excess_resting_sells_are_cancelled_so_no_short_can_open(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    held(r)
    r.b.pos["ABC"][0] = 0  # closed outside the gateway (a manual flatten)
    r.gw.poll()
    assert r.b.resting_stops("ABC")  # one read is not enough to cancel a stop (E4)
    r.gw.poll()
    assert "EXCESS_SELLS_CANCELLED" in r.gw.reconcile_codes and not r.b.resting_stops("ABC")


def test_port_the_trade_and_its_ids_survive_a_restart(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    stop = t.stop_broker_id  # type: ignore[attr-defined]
    r.restart()
    t2 = r.oms.trades[t.trade_id]  # type: ignore[attr-defined]
    assert t2.state == "open" and t2.stop_broker_id == stop and r.outbox.legs[t2.entry_cid].state is S.FILLED
    r.b.cancel(stop)  # lost while we were down
    r.beat()
    r.gw.poll()
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and len(r.b.placed) == len(set(r.b.placed))


# ---- test_oms_exit_hold (DEC-0071) ----------------------------------------------------------------------------
def test_port_a_cancel_confirmed_late_is_sold_on_the_next_ask_without_a_second_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    r.b.slow_cancel = True
    r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    r.b.settle()
    r.gw.poll()  # inside the hold: no fresh stop
    assert not r.b.resting_stops("ABC")
    r.b.slow_cancel = False
    r.fill_sells_when_sleeping("ABC")
    r.submit(r.intent("exit", qty=10, limit=19.97, stop=None))
    assert t.state == "closed" and not [c for c in r.b.placed if "-p" in c]  # type: ignore[attr-defined]


def test_port_an_exit_not_asked_again_gets_its_stop_back_after_the_hold(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    r.b.slow_cancel = True
    r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    r.b.settle()
    r.b.slow_cancel = False
    r.clock.sleep(16)
    r.beat()
    r.gw.poll()
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10] and t.state == "open"  # type: ignore[attr-defined]


# ---- test_oms_multi and test_oms_deferred_move_partial (DEC-0075) ---------------------------------------------
def test_port_a_partial_exit_rests_the_remainders_stop_and_counts_the_sale(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    r.fill_sells_when_sleeping("ABC")
    r.submit(r.intent("exit", qty=5, limit=19.98, stop=None))
    assert t.held == 5 and [s.qty for s in r.b.resting_stops("ABC")] == [5]  # type: ignore[attr-defined]


def test_port_the_stop_moves_up_and_never_down(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"
    assert [s.stop for s in r.b.resting_stops("ABC")] == [Decimal("19.50")] and t.stop_price == Decimal("19.5")  # type: ignore[attr-defined]
    res = r.submit(r.intent("protect", stop=19.2, reason="LOWER"))
    assert res.codes == ["STOP_NOT_RAISED"] and [s.stop for s in r.b.resting_stops("ABC")] == [Decimal("19.50")]


def test_port_a_refused_new_stop_puts_the_old_one_back(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    real = r.b.place
    calls = {"n": 0}

    def place(req: object) -> object:
        calls["n"] += 1
        if calls["n"] == 1:
            r.b.refuse_stop_types = {"stop"}
        else:
            r.b.refuse_stop_types = set()
        return real(req)  # type: ignore[arg-type]

    r.b.place = place  # type: ignore[method-assign,assignment]
    res = r.submit(r.intent("protect", stop=19.5, reason="TRAIL"))
    assert res.codes == ["STOP_MOVE_REFUSED"] and t.stop_price == Decimal("19.0")  # type: ignore[attr-defined]
    assert [s.stop for s in r.b.resting_stops("ABC")] == [Decimal("19.00")]


def test_port_a_deferred_move_lands_at_the_new_price_once_the_old_stop_is_gone(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = held(r)
    r.b.slow_cancel = True
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).codes == ["STOP_MOVE_DEFERRED"]
    r.b.settle()
    r.gw.poll()
    assert [s.stop for s in r.b.resting_stops("ABC")] == [Decimal("19.50")] and t.stop_deferred is None  # type: ignore[attr-defined]
