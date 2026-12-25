"""ST-2, ST-3, ST-4, ST-6, ST-8: a fault that was found stays found.

The latch stands before the sell it goes with, and never holds that sell back. Which trade a latch stood for is kept on
the trade's own file, so a process that dies anywhere in between leaves no trade closed for a fault with the gateway
armed again, and a latch the owner has cleared does not come back for the same trade. A latch that could not be written
is owed. An engine that holds a trade and has not been heard since the start keeps the gateway disarmed.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.night import (
    ENGINES,
    Lots,
    PatientRig,
    disarm_codes,
    latch_page,
    latched,
    option_trade,
    run,
    sells,
    slow_broker,
    working_sells,
)
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
OTHER = "gap_hunter"
OCC_2 = "ABC261204C00021000"


class Died(BaseException):
    """The process, gone."""


# ---- scenes ------------------------------------------------------------------------------------------------------
def _entered(r: Rig, occ: str = OCC) -> Trade:
    r.clock.sleep(1)
    r.quotes.set(occ, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, occ=occ, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    return t


def _late(tmp_path: Path) -> tuple[PatientRig, Trade]:
    r = PatientRig(tmp_path)
    r.arm()
    t = _entered(r)
    r.clock.sleep(65)
    return r, t


def _silent(tmp_path: Path) -> tuple[PatientRig, Trade]:
    r = PatientRig(tmp_path)
    r.arm()
    t = _entered(r)
    run(r, 5)
    run(r, 592, every=37, beat=(OTHER,))
    assert not r.gw.latches.active(r.gw.ny_date()) and r.gw.armed()
    return r, t


def _given_up(tmp_path: Path) -> tuple[PatientRig, Trade]:
    """The stop was ended by the broker three times, and is ended a fourth: the next poll gives the trade up."""
    r = PatientRig(tmp_path)
    r.arm()
    t = _entered(r)
    run(r, 2)
    for _ in range(3):
        r.b._cancel_now(r.b.orders[t.stop_broker_id])
        run(r, 2)
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    assert not t.protect_given_up and r.gw.armed()
    return r, t


SCENES: dict[str, tuple[Callable[[Path], tuple[PatientRig, Trade]], str, tuple[str, ...]]] = {
    "late": (_late, "unprotected", ENGINES),
    "given_up": (_given_up, "unprotected", ENGINES),
    "silent": (_silent, "engine_silent", (OTHER,)),
}


def _full_disk(*_: object, **__: object) -> None:
    raise OSError(errno.ENOSPC, "no space left")


def _new_arming(r: Rig) -> None:
    r.verify_pager()
    r.arm_record = json.loads(json.dumps(r.arm_doc()))


def _entry(r: Rig, symbol: str = "QRS") -> Any:
    r.quotes.set(symbol, "19.99", "20.01")
    return r.submit(r.intent(symbol=symbol))


def _refuse_sells(r: Rig) -> list[bool]:
    on = [True]

    def refuse(req: Any) -> None:
        if on[0] and req.side == "sell" and req.type == "limit":
            raise BrokerRejected(403, "refused")

    r.b.on_place.append(refuse)
    return on


def _exit(r: Rig, occ: str = OCC, reason: str = "TARGET") -> Any:
    r.clock.sleep(0.01)
    doc = r.intent("exit", engine=ENGINE, option=True, occ=occ, qty=1, limit=1.9, otype="limit", reason=reason)
    return r.submit(doc)


# ---- ST-2: the latch first -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("at", ["wait", "write"])
@pytest.mark.parametrize("scene", list(SCENES))
def test_st2_wherever_the_process_dies_no_trade_is_closed_for_a_fault_with_the_gateway_armed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scene: str, at: str
) -> None:
    """The process dies at the n-th wait, or the n-th write to disk, of the poll that finds the fault and closes the
    trade; for every n there is. The market takes the sell. A new process starts."""
    build, kind, beat = SCENES[scene]
    real, points, wrong = os.fsync, 0, []
    for n in range(1, 200):
        r, t = build(tmp_path / f"{n}")
        slow_broker(r, read=0.1, cancel=0.3)
        r.fill_sells_when_sleeping(OCC)
        left = [n]

        def tick(left: list[int] = left) -> None:
            left[0] -= 1
            if left[0] == 0:
                raise Died

        def write(fd: int, tick: Callable[[], None] = tick) -> None:
            tick()
            real(fd)

        if at == "wait":
            r.clock.on_sleep.append(tick)
        else:
            monkeypatch.setattr(os, "fsync", write)
        try:
            run(r, 10, every=5, beat=beat)
            died = False
        except Died:
            died = True
        finally:
            left[0] = -1
            monkeypatch.setattr(os, "fsync", real)
        if not died:
            break
        points += 1
        r.restart()
        r.sender.confirm_polls = 20
        run(r, 40, beat=beat)
        t = r.oms.trades[t.trade_id]
        if not t.active and (r.gw.armed() or not latched(r, kind)):
            wrong.append(n)
    assert points > 10 and wrong == []


@pytest.mark.parametrize("scene", list(SCENES))
def test_st2_the_latch_stands_before_the_sell_goes_out(tmp_path: Path, scene: str) -> None:
    build, kind, beat = SCENES[scene]
    r, t = build(tmp_path)
    stood: list[bool] = []

    def look(req: Any) -> None:
        if req.side == "sell" and req.type == "limit":
            stood.append(latched(r, kind))

    r.b.on_place.append(look)
    r.fill_sells_when_sleeping(OCC)
    run(r, 10, beat=beat)
    assert t.state == "closed" and stood == [True]


@pytest.mark.parametrize("scene", list(SCENES))
def test_st2_a_latch_that_cannot_be_written_never_holds_the_sell_back_and_is_owed_over_a_restart(
    tmp_path: Path, scene: str
) -> None:
    build, kind, beat = SCENES[scene]
    r, t = build(tmp_path)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(OCC)
    run(r, 10, beat=beat)
    assert t.state == "closed" and not latched(r, kind) and "LATCH_UNREADABLE" in r.pages and not r.gw.armed()
    r.restart()
    _new_arming(r)
    r.gw.poll()
    r.gw.poll()
    assert latched(r, kind) and not r.gw.armed()


def test_st2_a_latch_the_owner_cleared_is_not_counted_again_for_a_trade_closed_before_the_restart(
    tmp_path: Path,
) -> None:
    r, t = _late(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    run(r, 10)
    assert t.state == "closed" and latched(r, "unprotected")
    (r.gw.latches.root / "unprotected").unlink()
    r.restart()
    _new_arming(r)
    run(r, 15)
    assert not latched(r, "unprotected") and r.gw.armed()


# ---- ST-3: an engine not heard since the start -----------------------------------------------------------------------
@pytest.mark.parametrize("arming", ["restored", "new"])
def test_st3_while_an_engine_that_holds_a_trade_is_not_heard_since_the_start_nothing_is_armed(
    tmp_path: Path, arming: str
) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _entered(r)
    run(r, 60, beat=ENGINES)
    before = [x for x in r.pages if x.startswith("ARM_")]
    r.restart()
    if arming == "new":
        r.clock.sleep(1)
        _new_arming(r)
        r.gw.heartbeat(OTHER)
        r.gw.poll()  # the first poll has no reconciled view: that refusal is told as it always was
        before = [x for x in r.pages if x.startswith("ARM_")]
    run(r, 105, beat=(OTHER,))
    assert r.gw.arm_refused == ["LATCHED"] and not r.gw.armed()
    assert _entry(r).status == "refused"
    assert [x for x in r.pages if x.startswith("ARM_")] == before  # not told for two minutes: it may just be late
    run(r, 30, beat=(OTHER,))
    assert [x for x in r.pages if x.startswith("ARM_")] == [*before, "ARM_REFUSED"] and not r.gw.armed()
    run(r, 10, beat=ENGINES)
    assert r.gw.armed() and not r.gw.latches.active(r.gw.ny_date())
    assert _entry(r, "XYZ").status == "accepted" and r.oms.trades[t.trade_id].held == 1


def test_st3_a_cleared_latch_and_a_restart_arm_nothing_while_the_engine_is_still_silent(tmp_path: Path) -> None:
    r, _ = _silent(tmp_path)
    r.quotes.set(OCC, "1.95", "2.05", halted=True)  # so the trade stays held
    run(r, 30, beat=(OTHER,))
    assert latched(r, "engine_silent")
    (r.gw.latches.root / "engine_silent").unlink()
    r.restart()
    _new_arming(r)
    armed = []
    for i in range(118):
        run(r, 5, beat=(OTHER,))
        armed.append(r.gw.armed())
        if i % 20 == 3:
            assert _entry(r, "QR" + "ABCDEFGH"[i // 20]).status == "refused"
    assert not any(armed) and not latched(r, "engine_silent")
    run(r, 30, beat=(OTHER,))
    assert latched(r, "engine_silent")  # ten minutes from the start, as before


def test_guard_st3_meanwhile_exits_stops_and_closers_run(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _entered(r)
    run(r, 10)
    r.restart()
    t = r.oms.trades[t.trade_id]
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    run(r, 5, beat=(OTHER,))
    assert len(r.b.resting_stops(OCC)) == 1  # put back
    r.fill_sells_when_sleeping(OCC)
    assert _exit(r).status == "accepted" and t.state == "closed"


def test_guard_st3_an_engine_that_holds_nothing_need_not_be_heard(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    run(r, 10)
    r.restart()
    run(r, 10, beat=(OTHER,))
    assert r.gw.armed()


# ---- ST-4: three refusals ----------------------------------------------------------------------------------------
def test_st4_no_entry_is_accepted_between_the_third_refusal_and_the_poll(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    _refuse_sells(r)
    for _ in range(3):
        _exit(r)
    assert t.sell_blocked and len(r.b.resting_stops(OCC)) == 1
    res = _entry(r)
    assert res.status == "refused" and "LATCHED" in res.codes  # its file is the poll's to write
    r.gw.poll()
    assert latched(r, "sell_refused") and "LATCH_SELL_REFUSED" in _entry(r, "XYZ").codes


@pytest.mark.parametrize("latch_written", [True, False])
def test_st4_three_refusals_latch_although_the_stop_fills_before_the_poll(tmp_path: Path, latch_written: bool) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    _refuse_sells(r)
    if not latch_written:
        r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    for _ in range(3):
        _exit(r)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.5")
    if not latch_written:
        assert _entry(r).status == "refused"
        r.restart()
    run(r, 10)
    assert not r.oms.trades[t.trade_id].active and latched(r, "sell_refused") and not r.gw.armed()
    (r.gw.latches.root / "sell_refused").unlink()
    r.restart()
    _new_arming(r)
    run(r, 15)
    assert not latched(r, "sell_refused") and r.gw.armed()  # the owner cleared it: not again for this trade


# ---- ST-6: a latch that could not be written --------------------------------------------------------------------------
def test_st6_a_latch_that_could_not_be_written_is_owed_and_nothing_is_armed_or_entered_until_it_stands(
    tmp_path: Path,
) -> None:
    """The second trade's blind exit is one event: nothing about the trades says it again at a later poll."""
    r = PatientRig(tmp_path)
    r.arm()
    option_trade(r)
    option_trade(r, occ=OCC_2)
    r.fill_sells_when_sleeping(OCC)
    r.fill_sells_when_sleeping(OCC_2)
    _exit(r, reason="EXIT_BLIND")
    trip = r.gw.latches.trip
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    assert _exit(r, OCC_2, reason="EXIT_BLIND").status == "accepted"
    assert not r.oms.active() and not latched(r, "blind_exits")
    _new_arming(r)
    for i in range(3):
        run(r, 5)
        assert not r.gw.armed() and "LATCHED" in r.gw.arm_refused
        res = _entry(r, "QR" + "ABC"[i])
        assert res.status == "refused" and "LATCHED" in res.codes
    r.gw.latches.trip = trip  # type: ignore[method-assign]
    run(r, 5)
    assert latched(r, "blind_exits") and not r.gw.armed()
    (r.gw.latches.root / "blind_exits").unlink()
    run(r, 10)
    assert r.gw.armed()  # written once, cleared once: no longer owed


def test_st6_the_count_of_polls_with_no_stop_is_owed_too(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    trip = r.gw.latches.trip
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    r.gw._unprotected[t.trade_id] = r.gw.lim.unprotected_polls_latch - 1
    real = r.gw._stop_working
    r.gw._stop_working = lambda t: False  # type: ignore[method-assign]
    run(r, 5)
    r.gw._stop_working = real  # type: ignore[method-assign]
    r.gw.latches.trip = trip  # type: ignore[method-assign]
    run(r, 5)
    assert latched(r, "unprotected") and r.pages.count(latch_page("unprotected")) == 1


# ---- ST-8: taken, and then rejected ------------------------------------------------------------------------------------
def test_st8_a_sell_the_broker_takes_and_then_rejects_counts_for_the_latch_and_not_for_the_block(
    tmp_path: Path,
) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    real = r.b.place

    def place(req: Any) -> Any:
        o = real(req)
        if req.side == "sell" and req.type == "limit":
            r.b.orders[o.id].status = "rejected"
        return o

    r.b.place = place  # type: ignore[method-assign]
    lots = Lots(r)
    for n in range(3):
        assert not latched(r, "sell_refused") and r.gw.armed(), n
        _exit(r)
        run(r, 5)
    assert latched(r, "sell_refused") and not r.gw.armed() and "LATCH" in "".join(disarm_codes(r))
    assert t.sell_refusals == 0 and not t.sell_blocked  # the block is as it was
    assert len(r.b.resting_stops(OCC)) == 1 and not lots.oversold and not working_sells(r, OCC)


def test_guard_st8_a_sell_that_worked_and_ended_unfilled_ends_the_count(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    on = _refuse_sells(r)
    for refused in (True, True, False, True, True):
        on[0] = refused
        _exit(r)
        run(r, 15)
    assert t.held == 1 and len(sells(r, OCC)) == 1 and not latched(r, "sell_refused") and r.gw.armed()


# ---- ST-7: a first stop the broker no longer knows -----------------------------------------------------------------------
@pytest.mark.parametrize("answers", [1, 10_000])
def test_st7_a_404_on_a_replaced_first_stop_after_a_restart_never_sells_a_trade_whose_own_stop_rests(
    tmp_path: Path, answers: int
) -> None:
    """The first stop rested in time and was moved later. The new process looks it up and the broker says 404."""
    r = PatientRig(tmp_path)
    r.arm()
    t = option_trade(r)
    first = t.stop_broker_id
    run(r, 90)
    r.gw.submit(
        r.intent("protect", engine=ENGINE, option=True, occ=OCC, qty=1, limit=None, stop=1.7, otype="market"), ENGINE
    )
    assert t.stop_broker_id != first
    run(r, 10)
    r.restart()
    real, left = r.b.get, [answers]

    def get(broker_order_id: str, *, priority: bool = False) -> Any:
        if broker_order_id == first and left[0] > 0:
            left[0] -= 1
            return None
        return real(broker_order_id, priority=priority)

    r.b.get = get  # type: ignore[method-assign]
    run(r, 120)
    t = r.oms.trades[t.trade_id]
    assert t.held == 1 and not sells(r, OCC) and len(r.b.resting_stops(OCC)) == 1
    assert not latched(r, "unprotected") and r.gw.armed()


def test_guard_st7_a_first_stop_the_broker_shows_as_late_is_still_closed_for(tmp_path: Path) -> None:
    r, t = _late(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    run(r, 10)
    assert t.state == "closed" and latched(r, "unprotected")
