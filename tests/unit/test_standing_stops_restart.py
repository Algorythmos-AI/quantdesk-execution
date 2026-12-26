"""What a restart, a flatten and a view that cannot be read must not lose of a standing stop.

A latch that could not be written is on the file of every trade it was tripped for, so a later start writes it and
takes no arming before that; one that stood and that the owner cleared does not come back. A mark whose save failed is
saved by a later poll. A give-up inside an engine's flatten latches at once. An exit that is not flat in time, and a
position held past its close, refuse entries though no poll could read the account. An exit is measured against the
whole trade before the entry's fill is booked.
"""

from __future__ import annotations

import datetime as dt
import errno
import json
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.night import PatientRig, latched, run, run_until, sells
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.oms.manager import MAX_SELL_REFUSALS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
OCC_2 = "ABC261204C00021000"
KINDS = ("blind_exits", "exit_not_flat", "held_past_close")


def _full_disk(*_: object, **__: object) -> None:
    raise OSError(errno.ENOSPC, "no space left")


def _bought(r: PatientRig, occ: str = OCC) -> Trade:
    r.clock.sleep(1)
    r.quotes.set(occ, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, occ=occ, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    return t


def _out(r: PatientRig, occ: str = OCC, *, qty: int = 1, reason: str = "TARGET", kind: str = "exit") -> Any:
    r.clock.sleep(0.01)
    limit, otype = (1.9, "limit") if kind == "exit" else (None, "market")
    return r.submit(
        r.intent(kind, engine=ENGINE, option=True, occ=occ, qty=qty, limit=limit, stop=None, otype=otype, reason=reason)
    )


def _entry(r: PatientRig, symbol: str = "QRS") -> Any:
    r.beat()
    r.clock.sleep(0.01)
    r.quotes.set(symbol, "19.99", "20.01")
    return r.submit(r.intent(engine="gap_hunter", symbol=symbol))


def _stopped_out(r: PatientRig, *occs: str) -> None:
    """The one sell that works for each contract, its stop or a close's, fills."""
    for occ in occs:
        r.b.fill(next(iter(r.b.working(occ))).id, "1.50")
    run(r, 10)
    assert not r.oms.active()


def _condition(r: PatientRig, kind: str) -> None:
    """The condition of `kind` comes and is over: every trade of it is closed."""
    _bought(r)
    run(r, 10)
    if kind == "blind_exits":
        _bought(r, OCC_2)
        run(r, 10)
        assert _out(r, reason="EXIT_BLIND").status == "accepted"
        assert _out(r, OCC_2, reason="EXIT_BLIND").status == "accepted"
        run(r, 10)
        _stopped_out(r, OCC, OCC_2)
    elif kind == "exit_not_flat":
        assert _out(r).status == "accepted"
        run(r, 330)
        _stopped_out(r, OCC)
    else:
        r.quotes.set(OCC, "0", "0.05")  # no bid: the session-end flatten sells nothing
        r.clock.t = dt.datetime(2026, 12, 1, 15, 45, tzinfo=ET)
        run_until(r, dt.datetime(2026, 12, 1, 16, 1, tzinfo=ET), every=20)
        _stopped_out(r, OCC)


def _a_new_arming(r: PatientRig, when: str) -> None:
    if when == "next_day":
        r.clock.t = dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET)
    r.verify_pager()
    r.arm_record = json.loads(json.dumps(r.arm_doc()))
    run(r, 10)


def _restart(r: PatientRig) -> None:
    r.restart()
    r.sender.confirm_polls = 20


# ---- SX-1 -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("when", ["same_day", "next_day"])
@pytest.mark.parametrize("kind", KINDS)
def test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken(
    tmp_path: Path, kind: str, when: str
) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    _condition(r, kind)
    assert not latched(r, kind) and not r.gw.armed()
    _restart(r)  # the disk takes files again
    assert r.gw.standing.entry_codes() == ["LATCHED"]  # before its first poll
    _a_new_arming(r, when)
    refused = _entry(r)
    assert latched(r, kind) and not r.gw.armed() and "LATCHED" in r.gw.arm_refused
    assert refused.status == "refused" and f"LATCH_{kind.upper()}" in refused.codes


@pytest.mark.parametrize("kind", KINDS)
def test_guard_sx1_a_latch_that_stood_and_that_the_owner_cleared_does_not_come_back_at_a_start(
    tmp_path: Path, kind: str
) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    _condition(r, kind)
    assert latched(r, kind)
    (r.gw.latches.root / kind).unlink()
    _restart(r)
    _a_new_arming(r, "next_day" if kind == "held_past_close" else "same_day")
    assert not latched(r, kind) and r.gw.armed()
    assert _entry(r).status == "accepted"


@pytest.mark.parametrize("kind", ["exit_not_flat", "held_past_close"])
def test_sx1_every_trade_that_meets_the_condition_is_marked(tmp_path: Path, kind: str) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    trades = [_bought(r), _bought(r, OCC_2)]
    run(r, 10)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    if kind == "exit_not_flat":
        _out(r)
        _out(r, OCC_2)
        run(r, 330)
    else:
        for occ in (OCC, OCC_2):
            r.quotes.set(occ, "0", "0.05")
        r.clock.t = dt.datetime(2026, 12, 1, 15, 45, tzinfo=ET)
        run_until(r, dt.datetime(2026, 12, 1, 16, 1, tzinfo=ET), every=20)
    assert [t.latched.get(kind) for t in trades] == [False, False]
    _restart(r)
    assert [r.oms.trades[t.trade_id].latched.get(kind) for t in trades] == [False, False]  # and on their files


def test_sx1_a_latch_cleared_while_its_condition_held_and_not_written_again_is_remembered_too(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    _bought(r)
    run(r, 10)
    _out(r)
    run(r, 330)
    assert latched(r, "exit_not_flat")
    (r.gw.latches.root / "exit_not_flat").unlink()
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    run(r, 10)
    _stopped_out(r, OCC)
    _restart(r)
    _a_new_arming(r, "same_day")
    assert latched(r, "exit_not_flat") and not r.gw.armed()


def test_sx1_the_count_of_polls_with_no_stop_is_remembered_too(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _bought(r)
    run(r, 10)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    run(r, 4, every=2)
    r.b.refuse_stop_types = set()
    run(r, 10)
    assert not t.protect_given_up and not r.gw.armed()
    _stopped_out(r, OCC)
    _restart(r)
    _a_new_arming(r, "same_day")
    assert latched(r, "unprotected") and not r.gw.armed()


# ---- SZ-1 -------------------------------------------------------------------------------------------------------
def _saves_fail(r: PatientRig, kind: str, times: int, *, stood: bool = False) -> list[bool]:
    """The first `times` writes of a trade's file that carry the mark of `kind` fail. What each one tried came to."""
    real = r.oms.store.save
    tried: list[bool] = []

    def save(t: Trade) -> None:
        if t.latched.get(kind) is not stood:
            real(t)
            return
        tried.append(len(tried) >= times)
        if not tried[-1]:
            _full_disk()
        real(t)

    r.oms.store.save = save  # type: ignore[method-assign]
    return tried


def _exit_overdue(r: PatientRig, *, until: float = 280) -> Trade:
    """A trade whose exit was asked `until` seconds ago (300 trip the latch), still under its stop."""
    t = _bought(r)
    run(r, 10)
    assert _out(r).status == "accepted"
    run(r, until)
    return t


def _on_file(r: PatientRig, t: Trade) -> dict[str, bool]:
    return next(x.latched for x in r.oms.store.load_all() if x.trade_id == t.trade_id)


def test_sz1_a_mark_whose_one_save_failed_is_saved_later_and_the_latch_is_not_forgotten(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _exit_overdue(r)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    tried = _saves_fail(r, "exit_not_flat", 1)
    run(r, 60)
    assert tried[0] is False and _on_file(r, t) == {"exit_not_flat": False}
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")  # while the gateway is down
    _restart(r)
    _a_new_arming(r, "same_day")
    assert latched(r, "exit_not_flat") and not r.gw.armed() and "LATCHED" in r.gw.arm_refused


def test_sz1_it_is_tried_at_every_poll_until_it_is_written_and_not_after(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _exit_overdue(r)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    tried = _saves_fail(r, "exit_not_flat", 6)
    run(r, 25)
    assert t.latched == {"exit_not_flat": False} and _on_file(r, t) == {}
    before = len(tried)
    _polls_unread(r, 1)  # the last usable view stands
    assert len(tried) == before + 1
    r.clock.sleep(60)
    before = len(tried)
    _polls_unread(r, 1)  # and at a poll with no usable view
    assert len(tried) == before + 1
    while not tried[-1]:
        _polls_unread(r, 1)
    assert tried == [False] * 6 + [True] and _on_file(r, t) == {"exit_not_flat": False}
    _polls_unread(r, 3)
    assert len(tried) == 7


def test_sz1_that_a_latch_stood_is_saved_later_too(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _exit_overdue(r)
    tried = _saves_fail(r, "exit_not_flat", 1, stood=True)
    run(r, 60)
    assert latched(r, "exit_not_flat") and tried[0] is False
    assert _on_file(r, t) == {"exit_not_flat": True}
    _stopped_out(r, OCC)
    (r.gw.latches.root / "exit_not_flat").unlink()  # the owner clears it
    _restart(r)
    _a_new_arming(r, "same_day")
    assert not latched(r, "exit_not_flat") and r.gw.armed()


def test_sz1_a_third_refusal_whose_save_failed_is_saved_later_too(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _bought(r)
    run(r, 10)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    real = r.oms.store.save
    tried = _saves_fail(r, "sell_refused", 10_000)

    def refuse(req: OrderRequest) -> None:
        if req.side == "sell" and req.type in ("limit", "market"):
            raise BrokerRejected(403, "refused")

    r.b.on_place.append(refuse)
    for _ in range(MAX_SELL_REFUSALS):
        _out(r)
    assert t.broker_sell_refusals == MAX_SELL_REFUSALS and tried
    run(r, 10)  # its stop is back
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    run(r, 10)
    assert not t.active and _on_file(r, t) == {}  # closed: nothing else of the gateway saves it again
    r.oms.store.save = real  # type: ignore[method-assign]
    run(r, 10)
    assert _on_file(r, t) == {"sell_refused": False}


@pytest.mark.parametrize("fault", ["raises", "disk_full"])
def test_sz1_a_mark_that_cannot_be_saved_holds_back_neither_a_sell_nor_a_close(tmp_path: Path, fault: str) -> None:
    """One trade's file takes no write any more. Another trade's engine falls silent: the gateway closes it, and tries
    the first one's mark only after that poll's sells. A disk that refuses is not raised (`OMS.save`), and the start of
    every poll tries it again (`OMS.save_again`): then the sell goes out in the same poll, and which is first is no
    matter."""
    r = PatientRig(tmp_path)
    r.arm()
    other = _bought(r, OCC_2)
    t = _exit_overdue(r)
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    did: list[str] = []
    raises: list[bool] = []
    real = r.oms.store.save

    def save(x: Trade) -> None:
        if x is t:
            did.append("mark")
            if raises:
                raise RuntimeError("a save that fails in a way nobody foresaw")
            _full_disk()
        real(x)

    r.oms.store.save = save  # type: ignore[method-assign,assignment]
    run(r, 30)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    run(r, 10)
    assert not t.active and t.latched == {"exit_not_flat": False} and other.active and not sells(r, OCC_2)
    if (
        fault == "raises"
    ):  # the mark is not on the file, and not for the disk's sake: so it is not the manager's to save
        raises.append(True)
        r.oms._unsaved.discard(t.trade_id)
        del r.gw.standing._on_file[t.trade_id]
    r.b.on_place.append(lambda req: did.append(f"{req.side} {req.type}"))
    while not sells(r, OCC_2):
        r.clock.sleep(5)
        r.gw.heartbeat("gap_hunter")
        did.clear()
        r.gw.poll()
    assert did == ["sell limit", "mark"] if fault == "raises" else sorted(did) == ["mark", "sell limit"]
    r.b.fill(sells(r, OCC_2)[0].id, "1.90")
    run(r, 10, beat=("gap_hunter",))
    assert not other.active and _on_file(r, other)["engine_silent"] is False


# ---- SX-2 -------------------------------------------------------------------------------------------------------
def test_sx2_a_give_up_inside_an_engines_flatten_latches_at_once_and_no_entry_goes_between(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _bought(r)
    run(r, 10)
    for _ in range(3):
        r.b.cancel(t.stop_broker_id)
        run(r, 5)
    assert t.rerests == 3 and not t.protect_given_up

    def refuse(req: OrderRequest) -> None:
        if req.side == "sell":
            raise BrokerRejected(403, "refused")

    r.b.on_place.append(refuse)
    _out(r, kind="flatten")
    assert t.protect_given_up and latched(r, "unprotected")
    refused = _entry(r)
    assert refused.status == "refused" and "LATCH_UNPROTECTED" in refused.codes


# ---- SX-3 -------------------------------------------------------------------------------------------------------
def _polls_unread(r: PatientRig, n: int) -> None:
    for _ in range(n):
        r.clock.sleep(5)
        r.beat()
        r.b.fail_reads = 1
        r.gw.poll()


def test_sx3_an_exit_not_flat_in_time_refuses_entries_though_no_poll_reads_the_account(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _bought(r)
    run(r, 10)
    _out(r)
    asked = dt.datetime.fromisoformat(t.exit_asked_at)
    run(r, 285)
    _polls_unread(r, 1)
    r.clock.t = (asked + dt.timedelta(seconds=299)).astimezone(ET)
    assert r.gw.standing.entry_codes() == []
    r.clock.t = (asked + dt.timedelta(seconds=300)).astimezone(ET)
    assert r.gw.standing.entry_codes() == ["LATCHED"]
    _polls_unread(r, 3)
    refused = _entry(r)
    assert refused.status == "refused" and refused.codes == ["LATCHED"]
    assert not latched(r, "exit_not_flat") and r.gw.armed()  # the latch and its disarm wait for a fresh view
    run(r, 5)
    assert latched(r, "exit_not_flat") and not r.gw.armed()


def test_sx3_a_trade_held_past_its_close_refuses_entries_though_no_poll_reads_the_account(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    _bought(r)
    run(r, 10)
    r.clock.t = dt.datetime(2026, 12, 1, 15, 59, 59, tzinfo=ET)
    assert r.gw.standing.entry_codes() == []
    r.clock.t = dt.datetime(2026, 12, 1, 16, 0, tzinfo=ET)
    assert r.gw.standing.entry_codes() == ["LATCHED"]
    r.clock.t = dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET)  # the next session, its trade of yesterday still held
    _polls_unread(r, 2)
    assert "LATCHED" in _entry(r).codes and not latched(r, "held_past_close")


def test_sx3_a_time_that_cannot_be_read_refuses_entries_and_raises_nothing(tmp_path: Path) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    t = _bought(r)
    run(r, 10)
    t.exit_asked_at = "noon"
    assert r.gw.standing.entry_codes() == ["LATCHED"]


# ---- SX-4 -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kind", "qty", "starts"), [("exit", 2, False), ("exit", 10, True), ("flatten", 10, True), ("flatten", 2, True)]
)
def test_sx4_an_exit_before_the_fill_is_booked_is_measured_against_what_the_entry_was_sent_for(
    tmp_path: Path, kind: str, qty: int, starts: bool
) -> None:
    r = PatientRig(tmp_path)
    r.arm()
    r.quotes.set("QRS", "19.99", "20.01")
    bought = r.intent(engine="gap_hunter", symbol="QRS")
    assert r.submit(bought).status == "accepted"
    t = r.trade(bought)
    r.b.fill(t.entry_cid, "20.00")
    assert t.held == 0 and t.qty == 10  # filled at the broker, and no poll has booked it
    limit, otype = (19.9, "limit") if kind == "exit" else (None, "market")
    r.submit(r.intent(kind, engine="gap_hunter", symbol="QRS", qty=qty, limit=limit, stop=None, otype=otype))
    assert bool(t.exit_asked_at) is starts
