"""W2 and W3 (plan-safety 2026-12-18, A3): a lost priority-5 page keeps entries off for the rest of its New York day,
across restarts, and no pager at all keeps them off; neither ever stops an exit, a stop or a flatten."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from quantdesk_core.alerts import PageLostError
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment

from doubles.rig import Rig
from quantdesk_execution import runtime
from quantdesk_execution.gateway import PAGE_LOST_FILE, PagerUnavailable


def _lose_one_page(r: Rig) -> None:
    """core's Pager.check raises a lost priority-5 page once, then reads clean again."""
    told = {"n": 0}

    def check() -> None:
        told["n"] += 1
        if told["n"] == 1:
            raise PageLostError()

    r.gw.pager_check = check


def _pager_check(r: Rig) -> dict[str, object]:
    return next(c for c in r.gw.health_doc("1.0.0")["checks"] if c["name"] == "pager")


def _next_session(r: Rig, at: str = "10:30") -> None:
    """Move the clock to the next New York day's session time and arm again (the old arming has expired)."""
    ny = r.clock().astimezone(ET) + dt.timedelta(days=1)
    h, m = (int(x) for x in at.split(":"))
    r.clock.t = ny.replace(hour=h, minute=m, second=0, microsecond=0)
    r.arm_record = None
    r.gw.poll()
    r.arm()


def test_page_lost_stays_until_the_next_new_york_day(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _lose_one_page(r)
    r.gw.poll()  # the poll hears of it, not only the entry gate
    assert "PAGE_LOST" in r.gw.engine_state("gap_hunter")["entries_off_codes"]
    assert _pager_check(r)["code"] == "PAGE_LOST" and r.gw.health_doc("1.0.0")["status"] == "degraded"
    r.quotes.set("ABC", "19.99", "20.01")
    for _ in range(3):  # later checks are clean: a clean check is not a page delivered
        r.gw.poll()
        res = r.submit(r.intent(qty=2 + _))
        assert res.status == "refused" and res.codes[0] == "PAGE_LOST" and not r.gw.disarmed
    r.clock.t = r.clock().astimezone(ET).replace(hour=23, minute=59)  # the same New York day, to its last minute
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off and (r.data / PAGE_LOST_FILE).exists()
    _next_session(r, "09:31")
    assert "PAGE_LOST" not in r.gw.entries_off
    assert json.loads((r.data / PAGE_LOST_FILE).read_text(encoding="utf-8"))["ny_date"] == "2026-12-01"  # it stays
    assert _pager_check(r)["status"] == "ok"
    assert r.submit(r.intent(qty=7)).status == "accepted"


def test_page_lost_survives_a_gateway_restart(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _lose_one_page(r)
    r.gw.poll()
    doc = json.loads((r.data / PAGE_LOST_FILE).read_text(encoding="utf-8"))
    assert doc["code"] == "PAGE_LOST" and doc["ny_date"] == "2026-12-01"
    assert dt.datetime.fromisoformat(doc["lost_at"]).utcoffset() == dt.timedelta(0)  # UTC, with its offset
    r.restart()  # a new process, its pager clean: the loss is on the disk
    assert "PAGE_LOST" in r.gw.engine_state("gap_hunter")["entries_off_codes"]  # before its first poll
    r.beat()
    r.gw.poll()
    r.gw.poll()
    assert r.gw.armed()  # the arming is restored; only entries are off
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent())
    assert res.status == "refused" and "PAGE_LOST" in res.codes
    assert r.gw.snapshot_doc()["engines"][0]["entries_off_codes"] == ["PAGE_LOST"]


@pytest.mark.parametrize("text", ["{not json", "{}", '{"ny_date": 5}', '{"ny_date": "yesterday"}', "[]", ""])
def test_a_corrupt_page_lost_file_keeps_entries_off(tmp_path: Path, text: str) -> None:
    r = Rig(tmp_path)
    (r.data / PAGE_LOST_FILE).write_text(text, encoding="utf-8")
    r.restart()
    assert "PAGE_LOST" in r.gw.entries_off  # at the start
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    for n in range(3):
        r.gw.poll()
        res = r.submit(r.intent(qty=2 + n))
        assert res.status == "refused" and res.codes[0] == "PAGE_LOST"
    assert [e for e, _ in r.logs].count("page_lost_file_unreadable") == 1  # logged once, not every poll
    _next_session(r)  # no date to clear on: it holds until the owner removes it
    assert "PAGE_LOST" in r.gw.entries_off and (r.data / PAGE_LOST_FILE).read_text(encoding="utf-8") == text
    (r.data / PAGE_LOST_FILE).unlink()
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off


def test_no_pager_means_no_entries_and_exits_still_run(tmp_path: Path) -> None:
    with pytest.raises(PagerUnavailable):  # runtime's Pages without a pager says so at every check
        runtime.Pages(None, lambda code: code, lambda e, **f: None, Environment.LIVE).check()
    with pytest.raises(PagerUnavailable):
        runtime.Pages(None, lambda code: code, lambda e, **f: None, Environment.LIVE).check()
    r = Rig(tmp_path)
    r.arm()
    # wired as runtime.build wires it: the check is always given, and without a pager it says PagerUnavailable
    r.gw.pager_check = runtime.Pages(None, lambda code: code, lambda e, **f: None, Environment.LIVE).check
    r.gw.poll()
    r.quotes.set("XYZ", "9.99", "10.01")
    res = r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5, qty=3))
    assert res.status == "refused" and res.codes[0] == "PAGER_UNAVAILABLE"
    assert "PAGER_UNAVAILABLE" in r.gw.engine_state("gap_hunter")["entries_off_codes"]
    r.gw.pager_check = r._pager_ok
    r.gw.poll()
    doc, t = r.entered()
    r.no_pager = True
    r.restart()  # a gateway given no check at all is the same
    assert "PAGER_UNAVAILABLE" in r.gw.entries_off
    r.beat()
    r.gw.poll()
    r.gw.poll()  # the restore waits for the first reconcile since the start
    assert r.gw.armed() and _pager_check(r)["code"] == "PAGER_UNAVAILABLE"
    assert t.stop_broker_id is not None and r.b.orders[t.stop_broker_id].status in ("new", "accepted")
    r.quotes.set("XYZ", "9.99", "10.01")
    res = r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5))
    assert res.status == "refused" and res.codes[0] == "PAGER_UNAVAILABLE"
    r.fill_sells_when_sleeping("ABC")
    out = r.submit(r.intent("exit", qty=10, limit=19.9, stop=None))
    assert out.status == "accepted", out.codes
    assert r.oms.trades[doc["intent_id"]].state == "closed"
    assert not (r.data / PAGE_LOST_FILE).exists()  # no pager is not a lost page: nothing held past the process


def test_page_lost_never_blocks_an_exit(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered()
    _lose_one_page(r)
    r.gw.poll()
    (r.data / PAGE_LOST_FILE).unlink()
    (r.data / PAGE_LOST_FILE).mkdir()  # and a file that cannot even be read: the poll still does its work
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off and r.gw.armed()
    assert t.stop_broker_id is not None and r.b.orders[t.stop_broker_id].status in ("new", "accepted")
    r.quotes.set("XYZ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).codes[0] == "PAGE_LOST"
    r.fill_sells_when_sleeping("ABC")
    out = r.submit(r.intent("exit", qty=10, limit=19.9, stop=None))
    assert out.status == "accepted", out.codes
    assert r.oms.trades[doc["intent_id"]].state == "closed"


def test_a_clock_set_back_keeps_the_loss(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.clock.t += dt.timedelta(days=1)  # the clock runs a day ahead
    _lose_one_page(r)
    r.gw.poll()  # a loss dated 2026-12-02
    r.clock.t -= dt.timedelta(days=1)  # set back to the right day
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off  # a loss dated after today holds
    _lose_one_page(r)
    r.gw.poll()  # another loss today: the later date stands
    assert json.loads((r.data / PAGE_LOST_FILE).read_text(encoding="utf-8"))["ny_date"] == "2026-12-02"
    r.clock.t += dt.timedelta(days=1)
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off  # still that day: held until 2026-12-03


def test_a_forward_clock_step_then_correction_holds_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _lose_one_page(r)
    r.gw.poll()
    r.clock.t += dt.timedelta(days=1)  # the clock steps a day ahead: the loss reads as yesterday's
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off and (r.data / PAGE_LOST_FILE).exists()
    r.clock.t -= dt.timedelta(days=1)  # and is put right
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off
    r.restart()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_job_never_writes_page_lost_json(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.build(job=True)
    _lose_one_page(r)
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off and not (r.data / PAGE_LOST_FILE).exists()
