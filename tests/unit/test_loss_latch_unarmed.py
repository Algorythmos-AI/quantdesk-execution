"""F8: the loss limits are still judged after a restart with a position open.

`Gateway._latches` returns at once when no arming is held, and takes its limits from the arming in memory. A restart
that does not get its arming back (the source no longer answers with it, cannot be reached, or the restore is refused)
therefore leaves an open position with no day, week or engine loss latch for the rest of the session.

Required: whenever a position is open, armed or not, the day's loss latches are evaluated, with the limits of the
day's journalled arming record (the `quantdesk/control@1` `arm` record this gateway accepted and journalled that New
York day). With no such record for the day, behaviour is as today.

Each test runs the same session on two rigs and compares what they did once the loss was there: one whose arming came
back with the restart (the latch as it trips when armed), and one whose arming did not. Nothing here says what "trips"
consists of beyond the armed run itself: the latch file, the pages, the orders sent and what is left at the broker.

`test_guard_...` tests pass today.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.rig import T0, Rig
from quantdesk_execution.gateway import PAGER_CHECK_FILE

SYM = "ABC"
POLL_S = 2.0
# the day limit of the rig's arming in these tests (a test figure); not the rig's usual one, so a limit taken from
# anywhere but the journalled record shows
PER_DAY = Decimal(300)
CENT = Decimal("0.01")
LOST = ("gone", "unreachable", "refused")  # the ways a restart ends with no arming held
# A restore that is refused is paged again whenever its reasons change (a latch in force is one more reason). That
# page is the restore's, not the latch's: it is left out of what the two runs are compared on.
RESTORE_PAGES = {"ARM_REFUSED"}


def _session(tmp: Path, arming: str, *, position: bool = True, now: dt.datetime = T0) -> Rig:
    """Armed with PER_DAY, a position opened under its stop (or none), then a restart. `arming` says what became of
    the arming: `armed` (the source still serves it: restored), `gone` (the source answers with none), `unreachable`
    (the source cannot be read) or `refused` (served, and the restore is refused: no pager check for the day)."""
    r = Rig(tmp, now=now)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    assert r.gw.armed()
    if position:
        r.entered()
        assert r.b.held_qty(SYM) == 10 and [s.qty for s in r.b.resting_stops(SYM)] == [10]
    _restart(r, arming)
    return r


def _restart(r: Rig, arming: str) -> None:
    if arming == "gone":
        r.arm_record = None
    elif arming == "unreachable":
        r.arm_down = True
    elif arming == "refused":
        (r.data / PAGER_CHECK_FILE).unlink()
    r.restart()
    for _ in range(2):  # the first poll reconciles; a restore happens at the second
        r.clock.sleep(POLL_S)
        r.beat()
        r.gw.poll()
    assert r.gw.armed() is (arming == "armed")
    assert (r.gw.arming is None) is (arming != "armed")


def _arm_records_of(r: Rig, day: dt.date) -> list[dict[str, Any]]:
    """The arm records in the journal that were issued on `day` (New York), as the gateway journalled them."""
    return [
        x
        for x in r.journal.records()
        if x.get("schema") == "quantdesk/control@1"
        and x.get("type") == "arm"
        and dt.datetime.fromisoformat(x["issued_at"]).astimezone(ET).date() == day
    ]


def _lose(r: Rig, usd: Decimal) -> dict[str, Any]:
    """The account is down `usd` on the day; three polls later, everything the gateway did about it."""
    pages, orders = len(r.pages), set(r.b.orders)
    r.b.equity = r.b.last_equity - usd
    for _ in range(3):
        r.clock.sleep(POLL_S)
        r.beat()
        r.gw.poll()
    day, file = r.gw.ny_date(), r.gw.latches.root / "day"
    latch = json.loads(file.read_text(encoding="utf-8")) if file.exists() else None
    return {
        "latches in force": r.gw.latches.active(day),
        "day latch": None if latch is None else {"key": latch["key"], "code": latch["code"]},
        "pages": sorted(set(r.pages[pages:]) - RESTORE_PAGES),
        "orders sent": [(x.side, x.type, x.qty) for i, x in r.b.orders.items() if i not in orders],
        "held": r.b.held_qty(SYM),
        "working": sorted((x.type, x.qty - x.filled) for x in r.b.working(SYM)),
    }


@pytest.mark.parametrize("arming", LOST)
@pytest.mark.parametrize("loss", [PER_DAY + CENT, PER_DAY], ids=["past_the_limit", "at_the_limit"])
def test_f8_a_day_loss_at_the_journalled_limit_latches_after_a_restart_that_lost_the_arming(
    tmp_path: Path, arming: str, loss: Decimal
) -> None:
    armed = _lose(_session(tmp_path / "armed", "armed"), loss)
    assert armed["latches in force"] == ["day"] and "DISARMED_LATCH" in armed["pages"]  # what tripping is
    r = _session(tmp_path / "lost", arming)
    (rec,) = _arm_records_of(r, r.gw.ny_date())  # the day's arming is in the journal, with the owner's limit
    assert Decimal(str(rec["per_day_max_loss_usd"])) == PER_DAY
    if arming == "unreachable":  # and one page of its own: the disarm cannot be told to an api that is not read
        armed["pages"] = sorted([*armed["pages"], "DISARM_REPORT_FAILED"])
    assert _lose(r, loss) == armed  # the same latch, the same close, the same page


@pytest.mark.parametrize("arming", ["armed", *LOST])
def test_guard_f8_a_day_loss_just_inside_the_limit_trips_nothing(tmp_path: Path, arming: str) -> None:
    r = _session(tmp_path, arming)
    seen = _lose(r, PER_DAY - CENT)
    assert seen["latches in force"] == [] and seen["day latch"] is None
    assert seen["pages"] == [] and seen["orders sent"] == []
    assert seen["held"] == 10 and seen["working"] == [("stop", 10)]


@pytest.mark.parametrize("arming", LOST)
def test_guard_f8_with_no_position_open_a_loss_trips_nothing_once_the_arming_is_lost(
    tmp_path: Path, arming: str
) -> None:
    r = _session(tmp_path, arming, position=False)
    assert not r.oms.active() and len(_arm_records_of(r, r.gw.ny_date())) == 1
    seen = _lose(r, PER_DAY + CENT)
    assert seen["latches in force"] == [] and seen["day latch"] is None
    assert seen["pages"] == [] and seen["orders sent"] == []


@pytest.mark.parametrize("arming", LOST)
def test_guard_f8_with_no_arm_record_for_the_day_nothing_is_judged(tmp_path: Path, arming: str) -> None:
    """A position held from Monday's session into Tuesday, and a restart on Tuesday with no arming: the journal's
    arm record is Monday's, so there is no limit of the day to judge by. As today: no loss latch trips. The standing
    stops judge no loss and need no arming, so theirs may be in force: these five, by name, and no other."""
    monday = dt.datetime(2026, 11, 30, 10, 30, tzinfo=ET)
    r = Rig(tmp_path, now=monday)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    r.entered()
    r.clock.t = monday + dt.timedelta(days=1)
    _restart(r, arming)
    assert r.b.held_qty(SYM) == 10 and len(r.oms.active()) == 1
    assert _arm_records_of(r, r.gw.ny_date()) == [] and len(_arm_records_of(r, monday.date())) == 1
    seen = _lose(r, PER_DAY + CENT)
    standing = {"engine_silent", "exit_not_flat", "sell_refused", "held_past_close", "blind_exits"}
    assert set(seen["latches in force"]) <= standing and seen["day latch"] is None
    assert "DISARMED_LATCH" not in seen["pages"] and seen["orders sent"] == []
    assert seen["held"] == 10 and seen["working"] == [("stop", 10)]


def test_guard_f8_armed_the_day_loss_latches_at_the_journalled_limit_and_not_a_cent_inside(tmp_path: Path) -> None:
    """What the armed run of the red test is: restarted, restored, and tripped by the limit of its arming record."""
    seen = _lose(_session(tmp_path, "armed"), PER_DAY)
    assert seen["latches in force"] == ["day"]
    assert seen["day latch"] == {"key": T0.date().isoformat(), "code": "DAY_LOSS"}
    assert "DISARMED_LATCH" in seen["pages"]
