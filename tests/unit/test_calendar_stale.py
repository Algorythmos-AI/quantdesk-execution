"""CALENDAR_STALE: an arming, and the 09:20 arm-window check, need a calendar fetched on today's New York day.

P-CAL 4 fetches the calendar again on the first poll of each New York day; a failed fetch keeps the held calendar,
which goes on answering for the dates it covers (CALENDAR_REFETCH_FAILED is paged). That stays as it is for a
session already armed and for everything a poll does. Only a new arming (or the restore of one after a restart) and
the 09:20 check refuse while the held calendar was not fetched today, or none was ever fetched. A failed or
unreadable read is never fresh.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from quantdesk_core.clock import ET

from doubles.rig import Rig, calendar
from quantdesk_execution import jobs
from quantdesk_execution.gateway import CALENDAR_RETRY_KEPT_S

WED = dt.date(2026, 12, 2)  # a session the rig's calendar covers


def at(day: dt.date, hhmm: str) -> dt.datetime:
    h, m = map(int, hhmm.split(":"))
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=ET).astimezone(dt.UTC)


def _kept_from_yesterday(r: Rig) -> None:
    """The rig's first poll fetched Tuesday's calendar; Wednesday's daily fetch fails, so Tuesday's is kept and
    answers for Wednesday (P-CAL 4)."""
    r.gw.poll()
    r.market.cal = None
    r.clock.t = at(WED, "09:25")
    r.gw.poll()
    assert r.gw.calendar is not None and r.gw._calendar_ok()  # kept, covers today: no CALENDAR_NOT_COVERED
    assert "CALENDAR_REFETCH_FAILED" in r.gw._firing


def _health_checks(r: Rig) -> dict[str, str | None]:
    return {c["name"]: c["code"] for c in r.gw.health_doc("1.0.0")["checks"] if c["status"] != "ok"}


def test_calstale_an_arming_on_a_calendar_not_fetched_today_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    _kept_from_yesterday(r)
    r.arm()
    assert r.gw.arming is None and "CALENDAR_STALE" in r.gw.arm_refused
    assert "CALENDAR_NOT_COVERED" not in r.gw.arm_refused  # the kept calendar covers today: only the age refuses
    assert "ARM_REFUSED" in r.pages
    r.market.cal = calendar()  # the next try succeeds
    r.clock.sleep(CALENDAR_RETRY_KEPT_S)
    r.gw.poll()  # with a calendar held, the fetch comes after the protective work, so after the arming is read...
    assert r.gw._calendar_fresh() and not r.gw.armed()
    r.clock.sleep(2)
    r.gw.poll()  # ...and the same record arms on the next poll
    assert r.gw.armed() and r.gw.arm_refused == []


def test_calstale_a_gateway_that_never_fetched_a_calendar_cannot_be_armed(tmp_path: Path) -> None:
    """A gateway (re)started mid-day holds no calendar until a fetch succeeds: never fetched is stale, as well as
    not covered."""
    r = Rig(tmp_path)
    r.market.cal = None
    r.arm()
    assert r.gw.arming is None
    assert {"CALENDAR_STALE", "CALENDAR_NOT_COVERED"} <= set(r.gw.arm_refused)


def test_calstale_a_restarted_gateway_fetches_before_its_arming_is_restored(tmp_path: Path) -> None:
    """A restart mid-day: the accepted arming is restored only by a poll whose own fetch succeeded first (the poll
    fetches the calendar before it reads the arming)."""
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed()
    r.market.cal = None
    r.build()  # the restart: the new gateway holds no calendar
    r.gw.poll()
    assert not r.gw.armed() and "CALENDAR_STALE" in r.gw.arm_refused
    r.market.cal = calendar()
    r.clock.sleep(15)  # past CALENDAR_RETRY_NONE_S
    r.gw.poll()
    assert r.gw.armed()


def test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping(
    tmp_path: Path,
) -> None:
    """P-CAL 4 unchanged for a session already armed: the kept calendar answers for today; the session stays armed,
    an entry and an exit go through, and the fit-to-manage ping has no word. Only health says the calendar is stale
    (degraded: never an all-clear on a guess)."""
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed()
    r.gw._calendar_day = r.gw.ny_date() - dt.timedelta(days=1)  # as if today's daily fetch had not run yet...
    r.market.cal = None  # ...and then failed
    for _ in range(3):
        r.clock.sleep(2)
        r.gw.poll()
    assert "CALENDAR_REFETCH_FAILED" in r.gw._firing and r.gw._calendar_ok()
    assert r.gw.armed() and "CALENDAR_STALE" not in r.gw.entries_off
    assert _health_checks(r).get("calendar_fresh") == "CALENDAR_STALE"
    _, t = r.entered()  # an entry goes through
    assert t.state == "open"
    watching, word, _ = r.gw.fitness()
    assert watching and word is None  # holding and armed: the fit-to-manage ping has no word
    assert r.submit(r.intent("exit", qty=10, limit=19.9, stop=None, reason="OUT")).status == "accepted"
    assert r.gw.armed()


def test_calstale_health_reports_the_calendar_fresh_only_when_fetched_today(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    assert "calendar_fresh" not in _health_checks(r)
    assert any(c["name"] == "calendar_fresh" for c in r.gw.health_doc("1.0.0")["checks"])
    _kept_from_yesterday(r)
    assert _health_checks(r).get("calendar_fresh") == "CALENDAR_STALE"
    assert r.gw.health_doc("1.0.0")["status"] == "degraded"


def _serve_and_job(tmp_path: Path) -> tuple[Rig, object]:
    r = Rig(tmp_path)
    r.arm()
    serve = r.gw
    jobs.write_health(serve, r.data / "health.json", "1.0.0")
    r.build(job=True)
    return r, serve


def test_calstale_the_0920_check_refuses_when_serve_holds_a_calendar_not_fetched_today(tmp_path: Path) -> None:
    """The job fetches a calendar of its own (fresh), so serve's age comes from serve's health (`calendar_fresh`)."""
    r, serve = _serve_and_job(tmp_path)
    assert jobs.readiness_codes(r.gw) == []
    serve._calendar_day = serve.ny_date() - dt.timedelta(days=1)  # type: ignore[attr-defined]
    jobs.write_health(serve, r.data / "health.json", "1.0.0")  # type: ignore[arg-type]
    assert jobs.readiness_codes(r.gw) == ["CALENDAR_STALE"]
    assert jobs.arm_window_check(r.gw) == jobs.REFUSED and "ARM_WINDOW_NOT_READY" in r.pages


def test_calstale_the_0920_check_refuses_when_serves_health_lacks_the_check(tmp_path: Path) -> None:
    """A health document without `calendar_fresh` (an older serve) proves nothing: refused, never passed."""
    r, _ = _serve_and_job(tmp_path)
    p = r.data / "health.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["checks"] = [c for c in doc["checks"] if c["name"] != "calendar_fresh"]
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert jobs.readiness_codes(r.gw) == ["CALENDAR_STALE"]


def test_calstale_the_0920_check_refuses_when_its_own_calendar_read_fails(tmp_path: Path) -> None:
    """The job's own read failing is a refusal too, never an ok (no calendar: not covered, no session known)."""
    r, _ = _serve_and_job(tmp_path)
    r.market.cal = None
    codes = jobs.readiness_codes(r.gw)
    assert "CALENDAR_NOT_COVERED" in codes and "NO_SESSION_TODAY" in codes
