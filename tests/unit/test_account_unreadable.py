"""Only the broker's ACCOUNT cannot be read; its orders and positions answer (FV-1). The open trade keeps its stop, its
exits, its kill and its closes, and nothing else runs on that view: no purchase, no arming, no reconcile, no latch."""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerError, BrokerRejected, TransportError
from quantdesk_execution.gateway import SNAPSHOT_MAX_AGE_S
from quantdesk_execution.oms.trades import Trade
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, opened, polls

FAULTS: dict[str, Callable[[], BrokerError]] = {
    "503": lambda: TransportError("HTTP 503", no_answer=True),
    "paused": lambda: TransportError("BACKING_OFF"),
    "429": lambda: TransportError("HTTP 429", no_answer=True),
    "403": lambda: BrokerRejected(403, "read refused"),
    "unreadable": lambda: TransportError("BAD_ACCOUNT"),
}


def _gone(r: Rig, how: str = "503") -> None:
    def account() -> Any:
        raise FAULTS[how]()

    r.b.account = account  # type: ignore[method-assign]


def _held(tmp: Path, how: str = "503", *, wait: float = SNAPSHOT_MAX_AGE_S + 10) -> tuple[Rig, Trade]:
    """A contract held with its stop resting, and the account gone for longer than the last whole view is good for."""
    r, t = opened(tmp)
    _gone(r, how)
    polls(r, wait)
    assert t.state == "open" and t.held == 1 and len(r.b.resting_stops(OCC)) == 1
    return r, t


@pytest.mark.parametrize("how", list(FAULTS))
def test_fv1_a_full_stop_sells_while_only_the_account_cannot_be_read(tmp_path: Path, how: str) -> None:
    r, t = _held(tmp_path, how)
    r.fill_sells_when_sleeping(OCC)
    r.kill(int(KillState.FLATTEN), ENGINE)
    assert polls(r, 60, lambda: t.state == "closed") < 15
    assert r.b.held_qty(OCC) == 0 and not r.b.resting_stops(OCC)


def test_fv1_an_exit_goes_out(tmp_path: Path) -> None:
    r, t = _held(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    assert r.submit(exit_intent(r)).status == "accepted"
    polls(r, 15)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


def test_fv1_a_stop_that_is_gone_rests_again(tmp_path: Path) -> None:
    r, t = _held(tmp_path)
    r.b.resting_stops(OCC)[0].status = "canceled"
    assert polls(r, 60, lambda: bool(r.b.resting_stops(OCC))) <= SNAPSHOT_MAX_AGE_S + 4 and t.held == 1


def test_fv1_a_purchase_that_fills_has_its_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, limit=2.0, stop=1.5, qty=1, max_loss=300, ttl=600)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    _gone(r)
    polls(r, SNAPSHOT_MAX_AGE_S + 10)
    r.b.fill(t.entry_cid, "2.00")
    assert polls(r, 60, lambda: bool(r.b.resting_stops(OCC))) <= SNAPSHOT_MAX_AGE_S + 4 and t.held == 1


def test_fv1_a_stop_that_filled_is_booked_and_nothing_is_sold_again(tmp_path: Path) -> None:
    r, t = _held(tmp_path)
    r.b.fill(t.stop_broker_id, "1.50")
    r.kill(int(KillState.FLATTEN), ENGINE)
    polls(r, 60)  # `polls` looks at every step that no more is sold than was bought
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


def test_fv1_the_service_s_own_close_at_the_end_of_the_day(tmp_path: Path) -> None:
    r, t = _held(tmp_path)
    r.fill_sells_when_sleeping(OCC)
    end = r.gw._session().close
    r.clock.t = end - dt.timedelta(minutes=11)
    polls(r, 40)
    assert t.state == "open"  # not before its time
    r.clock.t = end - dt.timedelta(minutes=10)
    polls(r, 60)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


def test_fv1_it_is_no_view_for_anything_else(tmp_path: Path) -> None:
    r, _t = _held(tmp_path)
    ran: list[str] = []
    for name in ("_reconcile", "_latches"):
        setattr(r.gw, name, lambda *a, _n=name: ran.append(_n))
    seen = r.gw.last_view
    r.b.pos["ZZZ"] = [5, *r.b.pos[OCC][1:]]
    polls(r, SNAPSHOT_MAX_AGE_S + 4)
    assert "ZZZ" in r.gw.positions  # the orders and the positions are the broker's, half a minute old at most
    assert ran == [] and r.gw.last_view == seen and not r.gw.view_fresh()
    assert r.pages.count("BROKER_VIEW_STALE") == 1
    r.arm_record = r.arm_doc(per_trade_max_loss_usd=500, issued_at=r.clock().isoformat())
    polls(r, 4)
    assert not r.gw.armed() and "ACCOUNT_UNREADABLE" in r.gw.arm_refused
    r.quotes.set("ABC", "19.98", "20.00")
    got = r.submit(r.intent(symbol="ABC"))
    assert got.status == "refused"


def test_fv1_a_purchase_is_refused_under_the_arming_that_stands(tmp_path: Path) -> None:
    r, _t = _held(tmp_path)
    assert r.gw.armed()
    got = r.submit(r.intent(symbol="ABC"))
    assert got.status == "refused" and "BROKER_VIEW_STALE" in got.codes


def test_fv1_when_the_account_answers_again_everything_runs_on_the_whole_view(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    whole = r.b.account
    _gone(r)
    polls(r, 60)
    r.b.account = whole  # type: ignore[method-assign]
    polls(r, 4)
    assert r.gw.view_fresh() and r.gw.armed() and t.state == "open" and r.gw.reconcile_state()["clean"]


def test_fv1_with_no_trade_open_nothing_more_is_read(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _gone(r)
    asked: list[str] = []
    r.b.open_orders = lambda: asked.append("orders") or []  # type: ignore[method-assign, func-returns-value]
    polls(r, 40)
    assert asked == []


def test_fv1_an_account_not_yet_found_to_be_ours_gives_no_positions(tmp_path: Path) -> None:
    """After a restart the key's account is not checked yet (QD-DEC-0005): what it holds is not taken for ours."""
    r, _t = _held(tmp_path)
    r.restart()
    r.b.account_verified = False
    asked: list[int] = []
    r.b.closing_reads = lambda: asked.append(1) or ([], [])  # type: ignore[method-assign, func-returns-value]
    polls(r, 40)
    assert asked == [] and r.gw.positions == {} and len(r.b.resting_stops(OCC)) == 1


@pytest.mark.parametrize("which", ["open_orders", "positions"])
def test_fv1_with_the_orders_or_the_positions_gone_too_nothing_is_kept(tmp_path: Path, which: str) -> None:
    r, _t = opened(tmp_path)
    _gone(r)
    polls(r, 4)

    def gone() -> Any:
        raise TransportError("HTTP 503")

    before = r.gw.positions, r.gw.open_orders, r.gw._positions_at
    setattr(r.b, which, gone)
    r.b.closing_reads = gone  # type: ignore[method-assign]
    polls(r, SNAPSHOT_MAX_AGE_S + 5)
    after = r.gw.positions, r.gw.open_orders, r.gw._positions_at
    assert after == before and not r.gw._may_close()


def test_fv1_on_a_full_call_budget_the_closing_reads_are_the_ones_made(tmp_path: Path) -> None:
    """LO-4 as it was: no routine call goes to the orders when there was none left for the account."""
    r, _t = opened(tmp_path)
    asked: list[str] = []
    orders, held = r.b.open_orders, r.b.positions
    r.b.open_orders = lambda: asked.append("routine") or orders()  # type: ignore[method-assign, func-returns-value]
    r.b.closing_reads = lambda: asked.append("closing") or (orders(), held())  # type: ignore[method-assign, func-returns-value]

    def account() -> Any:
        raise TransportError("RATE_BUDGET")

    r.b.account = account  # type: ignore[method-assign]
    polls(r, SNAPSHOT_MAX_AGE_S * 3)
    assert set(asked) == {"closing"} and r.gw._may_close()


def test_fv1_a_night_without_the_fault_reads_what_it_read(tmp_path: Path) -> None:
    r, _t = opened(tmp_path)
    r.b.calls.clear()
    polls(r, 20)
    n = r.b.calls["account"]
    assert n and r.b.calls["open_orders"] == r.b.calls["positions"] == n
    assert r.gw._closing_at is None


@pytest.mark.parametrize("how", ["503", "429"])
def test_fv1_through_the_real_adapter_and_its_call_budget(tmp_path: Path, how: str) -> None:
    """With the account refused, or every routine call held back after a 429, the closing reads (LO-4) take over."""
    r, t = opened(tmp_path)
    net = RealReads(r)

    def account() -> Any:
        net.budget.take()
        if how == "429":
            net.budget.cool_down(5)
        raise FAULTS[how]()

    r.b.account = account  # type: ignore[method-assign]
    polls(r, 60)
    assert r.gw._may_close()
    r.fill_sells_when_sleeping(OCC)
    r.kill(int(KillState.FLATTEN), ENGINE)
    assert polls(r, 60, lambda: t.state == "closed") < 20 and r.b.held_qty(OCC) == 0


def test_fv1_an_account_read_that_hangs_leaves_time_for_the_closes(tmp_path: Path) -> None:
    """No answer within the 5 s a read is given, then paused as the adapter pauses it (2 s doubling to 60 s)."""
    r, t = opened(tmp_path)
    until, step = r.clock(), 1.0

    def account() -> Any:
        nonlocal until, step
        if r.clock() < until:
            raise TransportError("BACKING_OFF")
        r.clock.t += dt.timedelta(seconds=5)
        step = min(step * 2, 60.0)
        until = r.clock() + dt.timedelta(seconds=step)
        raise TransportError("ReadTimeout", no_answer=True)

    r.b.account = account  # type: ignore[method-assign]
    polls(r, 45)
    r.b.resting_stops(OCC)[0].status = "canceled"
    polls(r, 20)
    assert len(r.b.resting_stops(OCC)) == 1
    r.fill_sells_when_sleeping(OCC)
    r.kill(int(KillState.FLATTEN), ENGINE)
    assert polls(r, 60, lambda: t.state == "closed") < 25 and r.b.held_qty(OCC) == 0


def test_fv1_a_broker_that_answers_nothing_costs_one_more_time_out_in_half_a_minute(tmp_path: Path) -> None:
    """The second try after CLOSING_RETRY_S (LO-20) is for a full call budget alone: here it would make most polls wait
    for two time-outs."""
    r, _t = opened(tmp_path)
    RealReads(r)  # its budget has room for a second try
    _gone(r)
    asked: list[dt.datetime] = []

    def dead() -> Any:
        asked.append(r.clock())
        raise TransportError("ReadTimeout", no_answer=True)

    r.b.closing_reads = dead  # type: ignore[method-assign]
    polls(r, SNAPSHOT_MAX_AGE_S * 5)
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(asked)]
    assert len(asked) in {4, 5} and min(gaps) >= SNAPSHOT_MAX_AGE_S
