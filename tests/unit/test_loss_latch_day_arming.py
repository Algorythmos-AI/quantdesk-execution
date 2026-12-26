"""F8: which arming's limits the loss latches are judged by while none is held, and when.

`tests/unit/test_loss_latch_unarmed.py` states the requirement for a restart that lost its arming. These pin the
rest of the rule the fix follows (`Gateway._day_arming`): with no arming held and a trade of ours held, the limits are
those of the arm record this gateway last accepted and journalled, if that was today (New York), however the arming
came not to be held (withdrawn by the owner, run out, lost by a restart) and whatever the arm source serves now. A
record that no longer reads gives no limit, and none is made up.

All dollar figures are test figures.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from quantdesk_core.ids import canonical_json

from doubles.rig import Rig
from quantdesk_execution.gateway import PAGER_CHECK_FILE
from quantdesk_execution.types import AssetClass

SYM = "ABC"
POLL_S = 2.0
PER_DAY = Decimal(300)  # the day limit of the arming that is journalled (not the rig's usual one)
CENT = Decimal("0.01")


def _polls(r: Rig, n: int) -> None:
    for _ in range(n):
        r.clock.sleep(POLL_S)
        r.beat()
        r.gw.poll()


def _lose(r: Rig, usd: Decimal) -> dict[str, Any]:
    """The account is down `usd` on the day; three polls later, what the gateway did about it."""
    pages, orders = len(r.pages), set(r.b.orders)
    r.b.equity = r.b.last_equity - usd
    _polls(r, 3)
    return {
        "latches": r.gw.latches.active(r.gw.ny_date()),
        "paged": "DISARMED_LATCH" in r.pages[pages:],
        "orders sent": [(x.side, x.type, x.qty) for i, x in r.b.orders.items() if i not in orders],
        "held": r.b.held_qty(SYM),
        "working": sorted((x.type, x.qty - x.filled) for x in r.b.working(SYM)),
    }


TRIPPED = {"latches": ["day"], "paged": True, "orders sent": [], "held": 10, "working": [("stop", 10)]}
NOTHING = {"latches": [], "paged": False, "orders sent": [], "held": 10, "working": [("stop", 10)]}


def _armed_with_a_position(tmp: Path, **arm: Any) -> Rig:
    r = Rig(tmp)
    r.arm(per_day_max_loss_usd=float(PER_DAY), **arm)
    assert r.gw.armed()
    r.entered()
    assert r.b.held_qty(SYM) == 10 and [s.qty for s in r.b.resting_stops(SYM)] == [10]
    return r


def _disarm_rows(r: Rig) -> list[str]:
    return [
        x["reason_code"]
        for x in r.journal.records()
        if x.get("schema") == "quantdesk/control@1" and x.get("type") == "disarm"
    ]


def test_f8_an_arming_the_owner_withdrew_with_a_position_open_leaves_its_day_limit_judged(tmp_path: Path) -> None:
    r = _armed_with_a_position(tmp_path)
    r.arm_record = None  # withdrawn at the source: no restart
    _polls(r, 1)
    assert r.gw.arming is None and not r.gw.armed()
    assert _lose(r, PER_DAY - CENT) == NOTHING
    assert _lose(r, PER_DAY) == TRIPPED
    # one disarm row and one report, as when armed (the journal's first line is its own OWNER disarm)
    assert _disarm_rows(r) == ["OWNER", "LATCH"] and [x["reason_code"] for x in r.disarm_reports] == ["LATCH"]


def test_f8_an_arming_that_ran_out_with_a_position_open_leaves_its_day_limit_judged(tmp_path: Path) -> None:
    ends = (Rig(tmp_path / "clock").clock() + dt.timedelta(minutes=10)).isoformat()
    r = _armed_with_a_position(tmp_path / "rig", expires_at=ends)
    r.clock.sleep(601)
    _polls(r, 1)
    assert r.gw.arming is None and not r.gw.armed()
    assert _lose(r, PER_DAY - CENT) == NOTHING
    assert _lose(r, PER_DAY) == TRIPPED


def _restarted_with_another_record_served_and_refused(tmp: Path, per_day: int) -> Rig:
    """A restart after which the source serves a record with another day limit, which is refused (no pager check
    for the day): it is not an arming and was never journalled."""
    r = _armed_with_a_position(tmp)
    r.clock.sleep(60)
    r.arm_record = json.loads(json.dumps(r.arm_doc(per_day_max_loss_usd=per_day, per_week_max_loss_usd=50000)))
    (r.data / PAGER_CHECK_FILE).unlink()
    r.restart()
    _polls(r, 2)
    assert r.gw.arming is None and "PAGER_UNVERIFIED" in r.gw.arm_refused
    arms = [x for x in r.journal.records() if x.get("schema") == "quantdesk/control@1" and x.get("type") == "arm"]
    assert [Decimal(str(x["per_day_max_loss_usd"])) for x in arms] == [PER_DAY]
    return r


def test_f8_the_limit_judged_is_the_journalled_arming_s_not_a_wider_one_the_source_serves_now(tmp_path: Path) -> None:
    r = _restarted_with_another_record_served_and_refused(tmp_path, per_day=5000)
    assert _lose(r, PER_DAY) == TRIPPED


def test_f8_the_limit_judged_is_the_journalled_arming_s_not_a_tighter_one_the_source_serves_now(tmp_path: Path) -> None:
    r = _restarted_with_another_record_served_and_refused(tmp_path, per_day=200)
    assert _lose(r, PER_DAY - CENT) == NOTHING
    assert _lose(r, PER_DAY) == TRIPPED


def test_f8_a_journalled_arming_that_no_longer_reads_gives_no_limit_and_none_is_made_up(tmp_path: Path) -> None:
    r = _armed_with_a_position(tmp_path)
    r.arm_record = None
    r.restart()
    _polls(r, 2)
    assert r.gw.arming is None and r.gw._journal_arm is not None
    doc = json.loads(r.gw._journal_arm)
    for unreadable in (canonical_json({**doc, "per_day_max_loss_usd": "a lot"}), "{", canonical_json({"type": "arm"})):
        r.gw._journal_arm = unreadable
        assert r.gw._day_arming() is None
        assert _lose(r, PER_DAY * 100) == NOTHING


def test_f8_a_position_that_is_no_trade_of_ours_is_not_judged_once_the_arming_is_lost(tmp_path: Path) -> None:
    """Armed with no trade, then the arming is lost and the account shows lots no trade of ours holds: they are not
    judged by an arming nobody holds (FF-3). A latch they tripped would refuse the owner's next arming."""
    r = Rig(tmp_path)
    r.arm(per_day_max_loss_usd=float(PER_DAY))
    r.arm_record = None
    r.restart()
    _polls(r, 2)
    assert r.gw.arming is None and not r.oms.active()
    r.b.pos["XYZ"] = [5, Decimal("10.00"), AssetClass.STOCK]
    _polls(r, 1)
    assert r.gw._day_arming() is None
    r.b.equity = r.b.last_equity - PER_DAY
    _polls(r, 3)
    assert r.gw.latches.active(r.gw.ny_date()) == [] and "DISARMED_LATCH" not in r.pages
    assert all(x.side != "sell" for x in r.b.orders.values())


def _latch_disarms(r: Rig) -> tuple[int, int, int]:
    """(LATCH disarm rows in the journal, LATCH disarms reported to the api, DISARMED_LATCH pages)."""
    return (
        _disarm_rows(r).count("LATCH"),
        [x["reason_code"] for x in r.disarm_reports].count("LATCH"),
        r.pages.count("DISARMED_LATCH"),
    )


def _restart_twice_still_down(r: Rig) -> None:
    for _ in range(2):
        r.restart()
        _polls(r, 3)
        assert r.gw.arming is None and r.b.held_qty(SYM) == 10
        assert "day" in r.gw.latches.active(r.gw.ny_date())


def test_f8_a_latch_disarm_that_is_journalled_is_not_written_paged_or_reported_again_by_a_restart(
    tmp_path: Path,
) -> None:
    """Tripped while armed, the position still open and the account still down: after each restart the restore is
    refused (LATCHED), so no arming is held and the day's limit is judged again. The disarm it finds is the one
    already in the journal for this arming."""
    r = _armed_with_a_position(tmp_path)
    assert _lose(r, PER_DAY) == TRIPPED and _latch_disarms(r) == (1, 1, 1)
    _restart_twice_still_down(r)
    assert _latch_disarms(r) == (1, 1, 1)
    assert "LATCH" in r.gw.disarmed and not r.gw.latch_fault


def test_f8_a_latch_disarm_made_with_no_arming_held_is_not_made_again_by_a_restart(tmp_path: Path) -> None:
    r = _armed_with_a_position(tmp_path)
    r.arm_record = None
    r.restart()
    _polls(r, 2)
    assert r.gw.arming is None
    assert _lose(r, PER_DAY) == TRIPPED and _latch_disarms(r) == (1, 1, 1)
    _restart_twice_still_down(r)
    assert _latch_disarms(r) == (1, 1, 1)


def test_f8_a_latch_fault_marked_before_a_restart_is_still_a_fault_after_it(tmp_path: Path) -> None:
    """A LATCH disarm that came from a latch file that could not be read is marked a fault (disarms.json). With no
    arming held after a restart the mark is read back with the disarm, never overwritten as a loss."""
    r = _armed_with_a_position(tmp_path)
    (r.gw.latches.root).mkdir(parents=True, exist_ok=True)
    (r.gw.latches.root / "day").write_text("{", encoding="utf-8")
    _polls(r, 1)
    assert "LATCH" in r.gw.disarmed and r.gw.latch_fault and _latch_disarms(r) == (1, 1, 1)
    r.restart()
    _polls(r, 3)
    rows, _, pages = _latch_disarms(r)
    assert r.gw.arming is None and (rows, pages) == (1, 1)
    reports = [x for x in r.disarm_reports if x["reason_code"] == "LATCH"]
    assert reports and all(x == reports[0] for x in reports)  # told until it is answered: a repeat is the same document
    assert "LATCH" in r.gw.disarmed and r.gw.latch_fault
    assert json.loads((r.data / "disarms.json").read_text(encoding="utf-8"))["latch_fault"] is True
