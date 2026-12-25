"""Joined: what no branch could test alone, because the two rules that meet came from two of them."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger
from quantdesk_core.clock import to_utc_iso

from doubles.night import NightRig, latched, option_trade, run, sells
from doubles.rig import OCC, Rig
from quantdesk_execution.auto_arm import night
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.risk.standing import LATE
from unit import auto_arm_rig as proto
from unit.test_exit_saves_unwritten import ProcessDied


def _fails(*_a: object, **_k: object) -> Any:
    raise TransportError("ReadTimeout")


def _full(*_a: object, **_k: object) -> Any:
    raise OSError(28, "no space left on device")


# ---- the first stop (F7) and an order list that was not read yet (FF-1) -------------------------------------------------
@pytest.fixture
def lost_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[NightRig]:
    """The disk ran full right after an entry's fill was saved: its stop went out at once, and no file says so. The process ended,
    the stop filled, and the next process starts with room on the disk."""
    r = NightRig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    real = r.sender.send

    def full(*_a: object, **_k: object) -> None:
        raise ledger.LedgerWriteError("no space left on device")

    with monkeypatch.context() as m:

        def sends(kind: str, *a: Any, **k: Any) -> Any:
            r.oms.store.save = _full  # type: ignore[method-assign,assignment]  # the fill was still saved
            m.setattr(ledger, "append", full)
            real(kind, *a, **k)
            raise ProcessDied

        r.sender.send = sends  # type: ignore[method-assign]
        with pytest.raises(ProcessDied):
            r.gw.poll()
    (stop,) = r.b.resting_stops(OCC)
    r.b.fill(stop.id, "1.50")
    r.clock.sleep(120)  # the lease of the process before has run out
    r.restart()
    (t,) = r.oms.trades.values()
    assert t.held == 1 and not t.stop_broker_id
    yield r


def test_joined_a_first_stop_is_not_judged_late_while_the_order_list_is_not_read(lost_stop: NightRig) -> None:
    """ "The broker did not show it in time" cannot be said by a process that has not seen the broker's list. The stop
    was in time, and it is what sold the trade: once the list is read it is booked. (The gateway's
    own count of polls without a stop goes on as before and latches `unprotected`: nothing was seen to protect it.)"""
    r = lost_stop
    (t,) = r.oms.trades.values()
    real, r.b.orders_since = r.b.orders_since, _fails  # type: ignore[method-assign]
    run(r, 90)
    assert t.trade_id in r.oms.unread and not any(LATE in n for n in t.notes)
    r.b.orders_since = real  # type: ignore[method-assign]
    run(r, 90)
    assert t.state == "closed" and t.held == 0 and not sells(r, OCC)
    assert not any(LATE in n for n in t.notes)


# ---- an arming refused after a start: who may wait unpaged --------------------------------------------------------------
def _an_engine_not_heard_yet(tmp_path: Path) -> NightRig:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r)
    run(r, 10)
    r.restart()
    r.pages.clear()
    return r


def test_joined_an_arming_refused_for_an_outage_not_on_disk_is_paged_at_once_after_a_start(tmp_path: Path) -> None:
    """LATCHED for an engine not heard yet waits 120 s; LATCHED for the lost database's latch that could not be
    written is a refusal, though the code is the same."""
    r = _an_engine_not_heard_yet(tmp_path)
    run(r, 10, beat=("gap_hunter",))
    assert r.gw.arm_refused == ["LATCHED"] and "ARM_REFUSED" not in r.pages
    r.gw.database_lost.owed = True
    r.gw.latches.trip = _full  # type: ignore[method-assign]
    run(r, 5, beat=("gap_hunter",))
    assert r.gw.arm_refused == ["LATCHED"] and r.pages.count("ARM_REFUSED") == 1


def test_joined_a_refused_automatic_arming_is_paged_though_an_engine_was_not_heard_yet(tmp_path: Path) -> None:
    """It is judged once: a page left for later would never come."""
    r = proto.rig(tmp_path)
    r.arm(env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=200)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    r.gw.poll()
    r.arm_record = None
    r.restart()  # no engine has beaten yet
    proto.touch(r, proto.T - dt.timedelta(days=1))
    r.chain.started()
    for _ in range(3):
        proto.later(r, 2)
        r.gw.poll()
    r.pages.clear()
    proto.issue(r)
    proto.later(r, 1)
    r.gw.poll()
    assert r.gw.arm_refused == ["LATCHED"] and r.pages.count("ARM_REFUSED") == 1
    assert night.read(r.data).status not in (night.TAKEN, night.JUDGING)


# ---- BG-6 -----------------------------------------------------------------------------------------------------------------
def test_joined_the_reconcile_s_time_is_the_reconcile_s_own_not_that_of_a_later_view(tmp_path: Path) -> None:
    """A poll that raised after its view was read has reconciled nothing: `clean` is the last reconcile's, and so is
    its time. A client that asks how old the answer is must not be told "now"."""
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    before = r.gw.reconcile_state()
    assert before["clean"] and before["as_of"] == to_utc_iso(r.clock())
    r.clock.sleep(5)
    real, r.gw._execution_stops = r.gw._execution_stops, _fails  # type: ignore[method-assign]
    with pytest.raises(TransportError):
        r.gw.poll()
    assert json.dumps(r.gw.reconcile_state()) == json.dumps(before)
    r.gw._execution_stops = real  # type: ignore[method-assign]
    r.clock.sleep(5)
    r.gw.poll()
    assert r.gw.reconcile_state() == {**before, "as_of": to_utc_iso(r.clock())}
    assert latched(r, "unprotected") is False
