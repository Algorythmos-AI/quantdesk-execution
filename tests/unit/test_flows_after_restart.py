"""FF-2 and FF-3: what the loss limits of the journalled arming are judged on after a restart, and while what is held.

The day's deposits less withdrawals are no profit and no loss. They were read when the arming was accepted and kept in
memory only: after a restart they counted as nothing, so a withdrawal read as a loss (the latches tripped on none) and
a deposit hid one. They are read again before that arming's limits are judged, whether the arming comes back or not.
While they cannot be read nothing is judged from it and it is not restored, the state says so, and they are asked for
again at the next poll: no figure is made up in their place.

FF-3: with no arming held those limits are judged while a trade of ours holds lots, and not on lots that are no trade
of ours. A trade still held after the arming's own end is judged on: the lots can still lose, and the owner's limit for
the day is still the only one there is.

All dollar figures are test figures.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from quantdesk_core.clock import ET

from doubles.rig import Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.gateway import PAGER_CHECK_FILE
from quantdesk_execution.types import AssetClass

PER_DAY = Decimal(300)
MOVED = Decimal(1000)  # what the owner moved in or out before arming
CENT = Decimal("0.01")
UNREAD = "CASH_FLOWS_UNREADABLE"


def _polls(r: Rig, n: int) -> None:
    for _ in range(n):
        r.clock.sleep(2.0)
        r.beat()
        r.gw.poll()


def _pnl(r: Rig, usd: Decimal) -> None:
    """The day's profit or loss, on top of what was moved."""
    r.b.equity = r.b.last_equity + r.b.flows + usd


def _day_latch(r: Rig) -> bool:
    return "day" in r.gw.latches.active(r.gw.ny_date())


def _restarted(tmp: Path, flows: Decimal, arming: str, *, readable: bool = True) -> Rig:
    """Money moved, then armed, ten lots bought under their stop, and a new process. `arming`: `restored`, or how it
    is lost (`gone` at the source, or served and `refused`)."""
    r = Rig(tmp)
    r.b.flows = flows
    _pnl(r, Decimal(0))
    r.arm(per_day_max_loss_usd=float(PER_DAY), per_week_max_loss_usd=float(PER_DAY * 100))
    assert r.gw.armed()
    r.entered()
    if arming == "gone":
        r.arm_record = None
    elif arming == "refused":
        (r.data / PAGER_CHECK_FILE).unlink()
    r.restart()
    if not readable:
        _unreadable(r)
    _polls(r, 2)
    assert r.gw.armed() is (arming == "restored" and readable)
    return r


def _unreadable(r: Rig) -> list[int]:
    """The day's flows cannot be read from here on; the returned list counts how often they were asked for."""
    asked = [0]

    def cash_flows(date: dt.date) -> Decimal:
        asked[0] += 1
        raise TransportError("ReadTimeout")

    r.b.cash_flows = cash_flows  # type: ignore[method-assign]
    return asked


def _readable(r: Rig) -> None:
    del r.b.cash_flows


ARMINGS = pytest.mark.parametrize("arming", ["restored", "gone", "refused"])


@ARMINGS
def test_ff2_a_withdrawal_is_not_a_loss_after_a_restart(tmp_path: Path, arming: str) -> None:
    r = _restarted(tmp_path, -MOVED, arming)
    _polls(r, 2)
    assert not _day_latch(r) and "DISARMED_LATCH" not in r.pages
    _pnl(r, -PER_DAY + CENT)
    _polls(r, 2)
    assert not _day_latch(r)
    _pnl(r, -PER_DAY)
    _polls(r, 2)
    assert _day_latch(r) and r.pages.count("DISARMED_LATCH") == 1


@ARMINGS
def test_ff2_a_deposit_hides_no_loss_after_a_restart(tmp_path: Path, arming: str) -> None:
    r = _restarted(tmp_path, MOVED, arming)
    _pnl(r, -PER_DAY + CENT)
    _polls(r, 2)
    assert not _day_latch(r)
    _pnl(r, -PER_DAY)
    _polls(r, 2)
    assert _day_latch(r) and r.pages.count("DISARMED_LATCH") == 1


@ARMINGS
@pytest.mark.parametrize("flows", [MOVED, -MOVED], ids=["deposit", "withdrawal"])
def test_ff2_while_the_flows_cannot_be_read_nothing_is_judged_the_state_says_so_and_they_are_asked_again(
    tmp_path: Path, arming: str, flows: Decimal
) -> None:
    r = _restarted(tmp_path, flows, arming, readable=False)
    asked = _unreadable(r)
    _pnl(r, -PER_DAY)
    _polls(r, 5)
    assert asked[0] == 5  # once a poll
    assert not _day_latch(r) and "DISARMED_LATCH" not in r.pages and not r.gw.armed()
    assert r.pages.count(UNREAD) == 1
    assert UNREAD in r.gw.engine_state("gap_hunter")["entries_off_codes"]
    entry = r.submit(r.intent(symbol="NEW", qty=5, limit=10.0, stop=9.5))
    assert entry.status == "refused"  # no limits are judged, so nothing new is opened on them
    _readable(r)
    _polls(r, 3)
    assert _day_latch(r) and r.pages.count("DISARMED_LATCH") == 1
    assert UNREAD not in r.gw.engine_state("gap_hunter")["entries_off_codes"]


def test_ff2_an_arming_waits_for_the_flows_and_is_then_restored(tmp_path: Path) -> None:
    r = _restarted(tmp_path, MOVED, "restored", readable=False)
    assert r.gw.arming is None and r.gw.arm_refused == [UNREAD] and (r.data / "armed").exists()
    _readable(r)
    _polls(r, 1)
    assert r.gw.armed() and r.gw.arm_refused == [] and r.gw.cash_flows == MOVED


@pytest.mark.parametrize("flows", [MOVED, -MOVED], ids=["deposit", "withdrawal"])
def test_ff2_an_arming_restored_with_nothing_held_has_the_flows_too(tmp_path: Path, flows: Decimal) -> None:
    """No trade of ours is open, so nothing was judged before the arming came back: the restore itself reads them."""
    r = Rig(tmp_path)
    r.b.flows = flows
    _pnl(r, Decimal(0))
    r.arm(per_day_max_loss_usd=float(PER_DAY), per_week_max_loss_usd=float(PER_DAY * 100))
    r.restart()
    _polls(r, 3)
    assert r.gw.armed() and r.gw.cash_flows == flows and not _day_latch(r)
    _pnl(r, -PER_DAY)
    _polls(r, 1)
    assert _day_latch(r)


def test_ff2_a_restart_reads_the_flows_once(tmp_path: Path) -> None:
    r = _restarted(tmp_path, MOVED, "restored")
    asked = _unreadable(r)
    _polls(r, 5)
    assert asked == [0] and r.gw.cash_flows == MOVED and r.gw.armed()


def test_ff2_flows_read_on_one_day_are_not_the_next_day_s(tmp_path: Path) -> None:
    """The process runs on over midnight with an arming of the new day that its restart lost. Each day has a trade of
    its own: one held over the first day's close would let nothing be armed on the next (`held_past_close`)."""
    r = _restarted(tmp_path, MOVED, "restored")
    r.b.fill(r.b.resting_stops("ABC")[0].id, "19.50")
    _polls(r, 1)
    assert not any(t.active for t in r.oms.trades.values())
    r.clock.t = dt.datetime(2026, 12, 1, 18, 0, tzinfo=ET)  # the first day's arming has ended
    _polls(r, 1)
    assert r.gw.arming is None
    r.clock.t = dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET)
    r.b.flows = -MOVED
    _pnl(r, Decimal(0))
    r.arm(per_day_max_loss_usd=float(PER_DAY), per_week_max_loss_usd=float(PER_DAY * 100))
    assert r.gw.armed() and r.gw.cash_flows == -MOVED
    r.entered(symbol="NEW")
    r.arm_record = None
    _polls(r, 3)
    assert any(t.active for t in r.oms.trades.values())  # so the day is judged with no arming in force
    assert r.gw.arming is None and not _day_latch(r)


# ---- FF-3 ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ends", ["withdrawn", "past_its_end"])
def test_ff3_lots_that_are_no_trade_of_ours_are_not_judged_by_an_arming_that_is_not_held(
    tmp_path: Path, ends: str
) -> None:
    """The owner's own lots, marked down after hours: a latch tripped by them refuses the next morning's arming."""
    r = Rig(tmp_path)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    r.b.pos["XYZ"] = [5, Decimal("10.00"), AssetClass.STOCK]
    if ends == "withdrawn":
        r.arm_record = None
    else:
        r.clock.t = dt.datetime(2026, 12, 1, 18, 0, tzinfo=ET)
    _polls(r, 2)
    assert r.gw.arming is None and not r.oms.active()
    _pnl(r, -PER_DAY * 10)
    _polls(r, 5)
    assert r.gw.latches.active(r.gw.ny_date()) == [] and "DISARMED_LATCH" not in r.pages


def test_ff3_a_trade_of_ours_held_past_the_arming_s_end_is_judged_on(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(per_day_max_loss_usd=float(PER_DAY), expires_at=(r.clock() + dt.timedelta(minutes=10)).isoformat())
    r.entered()
    r.clock.sleep(601)
    r.restart()
    _polls(r, 2)
    assert r.gw.arming is None and [t.held for t in r.oms.active()] == [10]
    _pnl(r, -PER_DAY)
    _polls(r, 2)
    assert _day_latch(r)
