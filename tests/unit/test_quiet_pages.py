"""QP: the owner's quiet hours. In them a page makes a sound only when a trade may be open and the system cannot
protect or close it; every other page is still sent, without sound.

This file is the rule: the setting, which pages ring, and what the page's key says. The two channels, on core's real
`Alerts` and `Pager`, are in test_quiet_pages_core.py."""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment

from doubles.rig import OCC, Rig
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.config import Settings
from quantdesk_execution.quiet import MARK, RINGS, QuietHours, QuietPages, listed
from quantdesk_execution.risk.latches import STANDING
from quantdesk_execution.types import AssetClass

SRC = Path(__file__).resolve().parents[2] / "src" / "quantdesk_execution"
NIGHT = "22:00-07:00 Europe/Berlin"
IN = dt.datetime(2026, 12, 1, 23, 0, tzinfo=dt.UTC)  # 00:00 in Berlin
OUT = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.UTC)  # 13:00 in Berlin

LISTED = (
    "NO_KNOWN_STOP",
    "NO_STOP_ORDER_UNKNOWN",
    "DATABASE_LOST_NO_STOP",
    "PROTECT_MISSING",
    "UNPROTECTED_NO_ROOM",
    "H1_PROTECTION_TIMEOUT",
    "LATCH_UNPROTECTED",
    "SELL_REFUSED_REPEATEDLY",
    "FLATTEN_LADDER_EXHAUSTED",
    "EOD_NOT_FLAT",
    "SHORT_POSITION",
    "UNKNOWN_POSITION",
    "PROTECT_FAILED_CLOSING",
    "STOP_LIMIT_UNFILLED",
    "PROTECTED_SHORTFALL",
    "STOP_UNDERSIZED",
    "FLATTEN_NOT_FLAT",
    "CLOSE_NOT_KNOWN",
    "CANNOT_CLOSE",
    "SHORT_DELIVERY",
    "OPTION_DELIVERY",
    "LATCH_EXIT_NOT_FLAT",
    "LATCH_HELD_PAST_CLOSE",
)
CANNOT_TELL = ("EOD_POSITIONS_UNREADABLE", "DNE_SWEEP_FAILED")  # a job that does not know whether a trade is open


def utc(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=dt.UTC)


def quiet(holds: Callable[[], Any] | None, at: dt.datetime = IN, setting: str | None = NIGHT) -> QuietPages:
    q = QuietPages(QuietHours.parse(setting), lambda: at)
    q.on = q.hours is not None  # what `install` sets once both channels carry the rule
    q.may_hold = holds
    return q


class Fired:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.priorities: list[int] = []
        self.resolved: list[str] = []

    def fire(self, key: str, title: str, message: str, priority: int = 4) -> None:
        self.keys.append(key)
        self.priorities.append(priority)

    def resolve(self, key: str, title: str, message: str) -> None:
        self.resolved.append(key)


def pages_of(q: QuietPages | None, ledger: Path | None = None) -> tuple[runtime.Pages, Fired]:
    f = Fired()
    key = lambda c: runtime.page_key(c, IN)  # noqa: E731
    return runtime.Pages(f, key, lambda *_a, **_k: None, Environment.LIVE, ledger=ledger, quiet=q), f  # type: ignore[arg-type]


# ---- the setting ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        " ",
        "22:00-07:00",
        "22:00-07:00 Europe/Nowhere",
        "22:00-07:00 ../../etc/passwd",
        "22:00-07:00 /etc/localtime",
        "22:00-07:00 Europe",
        "22:00-24:00 Europe/Berlin",
        "22:60-07:00 Europe/Berlin",
        "22-07 Europe/Berlin",
        "2:00-07:00 Europe/Berlin",
        "22:00-22:00 Europe/Berlin",
        "22:00-07:00 Europe/Berlin\r",
        "22:00-07:00 Europe/Berlin\n",
        '"22:00-07:00 Europe/Berlin"',
        "22:00-07:00  Europe/Berlin",
        "22:00-07:00 Europe/Berlin x",
        "٢٢:00-07:00 Europe/Berlin",
        "07:00 22:00 Europe/Berlin",
        # a zone that is not Area/City, though the zone files have it
        "22:00-07:00 UTC",
        "22:00-07:00 EST",
        "22:00-07:00 Factory",
        "22:00-07:00 Europe/",
        "22:00-07:00 /Berlin",
        "22:00-07:00 Europe//Berlin",
        # more than twelve hours: start and end the wrong way round
        "07:00-22:00 Europe/Berlin",
        "19:00-07:01 Europe/Berlin",
        "07:00-19:01 Europe/Berlin",
        "00:00-23:59 Europe/Berlin",
        "22:00-21:59 Europe/Berlin",
        # the rest of the table the api's tests have: both read the setting the same way
        "22-07 Europe/Berlin ",
        "22:00-07:00 ",
        " 22:00-07:00 Europe/Berlin",
        "24:00-07:00 Europe/Berlin",
        "22:00-07:00 ../Berlin",
        "21:00-09:01 Europe/Berlin",
        "08:00-20:01 Europe/Berlin",
    ],
)
def test_qp_a_setting_that_is_missing_malformed_or_names_no_time_zone_gives_no_quiet_hours(bad: str | None) -> None:
    assert QuietHours.parse(bad) is None


@pytest.mark.parametrize(
    "good",
    [
        "19:00-07:00 Europe/Berlin",  # twelve hours to the minute, across midnight
        "07:00-19:00 Europe/Berlin",  # and inside one day
        "12:00-00:00 Europe/Berlin",
        "00:00-12:00 Europe/Berlin",
        "23:59-00:00 Europe/Berlin",
        NIGHT,
        "21:00-09:00 Europe/Berlin",
        "08:00-20:00 Europe/Berlin",
        "22:00-07:00 America/New_York",
        "22:00-07:00 America/Argentina/Buenos_Aires",
        "22:00-07:00 America/Port-au-Prince",
        "22:00-07:00 Etc/UTC",  # it has a slash: usable
    ],
)
def test_qp_up_to_twelve_hours_in_an_area_and_city_are_quiet_hours(good: str) -> None:
    hours = QuietHours.parse(good)
    assert hours is not None and hours.zone.key == good.split(" ")[1]


def test_qp_quiet_now_says_whether_pages_go_without_sound_now_and_never_raises() -> None:
    assert quiet(None, IN).quiet_now() is True and quiet(None, OUT).quiet_now() is False
    assert quiet(None, IN, None).quiet_now() is False
    q = quiet(None, IN)
    q.on = False  # the channels do not carry the rule: every page rings
    assert q.quiet_now() is False
    q = quiet(None, IN)
    q._now = lambda: dt.datetime(2026, 12, 1, 23, 0)  # not known: as the pages themselves, it rings
    assert q.quiet_now() is False


def test_qp_the_setting_is_read_from_its_variable_and_has_no_default() -> None:
    env = {"QD_ACCOUNT_REF": "live-main"}
    assert Settings.from_environ(env).quiet_hours is None
    assert Settings.from_environ({**env, "QD_QUIET_HOURS": NIGHT}).quiet_hours == NIGHT
    # a bad value never stops the start: it only means that pages ring
    assert Settings.from_environ({**env, "QD_QUIET_HOURS": "nonsense"}).quiet_hours == "nonsense"


@pytest.mark.parametrize(
    ("at", "want"),
    [
        ("2026-12-01 20:59:59", False),  # 21:59:59 in Berlin
        ("2026-12-01 21:00:00", True),  # 22:00: the start is in
        ("2026-12-02 05:59:59", True),  # 06:59:59
        ("2026-12-02 06:00:00", False),  # 07:00: the end is out
    ],
)
def test_qp_the_hours_begin_at_their_start_and_are_over_at_their_end_across_midnight(at: str, want: bool) -> None:
    h = QuietHours.parse(NIGHT)
    assert h is not None and h.at(utc(at)) is want


@pytest.mark.parametrize(
    ("at", "want"),
    [
        ("2026-12-01 05:59:59", False),
        ("2026-12-01 06:00:00", True),
        ("2026-12-01 13:59:59", True),
        ("2026-12-01 14:00:00", False),
    ],
)
def test_qp_hours_inside_one_day_have_the_same_edges(at: str, want: bool) -> None:
    h = QuietHours.parse("01:00-09:00 America/New_York")
    assert h is not None and h.at(utc(at)) is want


@pytest.mark.parametrize(
    ("setting", "at", "want"),
    [
        # Berlin puts the clock forward on 28 March 2027 at 01:00 UTC: that night is an hour shorter
        (NIGHT, "2027-03-27 20:59:59", False),
        (NIGHT, "2027-03-27 21:00:00", True),
        (NIGHT, "2027-03-28 04:59:59", True),
        (NIGHT, "2027-03-28 05:00:00", False),  # 07:00 summer time
        # and back on 25 October 2026 at 01:00 UTC: that night is an hour longer
        (NIGHT, "2026-10-24 19:59:59", False),
        (NIGHT, "2026-10-24 20:00:00", True),  # 22:00 summer time
        (NIGHT, "2026-10-25 05:59:59", True),
        (NIGHT, "2026-10-25 06:00:00", False),  # 07:00 winter time
        # a start in the hour that does not exist: quiet from the first minute after it
        ("02:30-05:00 Europe/Berlin", "2027-03-28 00:59:59", False),
        ("02:30-05:00 Europe/Berlin", "2027-03-28 01:00:00", True),
        # an end in the hour that comes twice: what the clock on the wall shows, both times
        ("22:00-02:30 Europe/Berlin", "2026-10-25 00:29:59", True),
        ("22:00-02:30 Europe/Berlin", "2026-10-25 00:30:00", False),
        ("22:00-02:30 Europe/Berlin", "2026-10-25 01:29:59", True),
        ("22:00-02:30 Europe/Berlin", "2026-10-25 01:30:00", False),
    ],
)
def test_qp_the_hours_follow_the_wall_clock_through_both_daylight_saving_changes(
    setting: str, at: str, want: bool
) -> None:
    h = QuietHours.parse(setting)
    assert h is not None and h.at(utc(at)) is want


def test_qp_a_time_with_no_zone_is_never_taken_for_a_quiet_one() -> None:
    h = QuietHours.parse(NIGHT)
    assert h is not None
    with pytest.raises(ValueError, match="zone"):
        h.at(dt.datetime(2026, 12, 1, 23, 0))


# ---- which pages ring ----------------------------------------------------------------------------------------------
def test_qp_the_ringing_codes_are_the_owner_s_list_and_the_two_of_a_job_that_cannot_tell() -> None:
    assert frozenset(LISTED + CANNOT_TELL) == RINGS


@pytest.mark.parametrize("numbered", [False, True])
@pytest.mark.parametrize("code", LISTED + CANNOT_TELL)
def test_qp_a_listed_code_is_marked_silent_only_when_nothing_is_held(code: str, numbered: bool) -> None:
    code = f"{code}_T3" if numbered else code
    plain = runtime.page_key(code, IN)
    held, f = pages_of(quiet(lambda: True))
    held.page(code)
    assert f.keys == [plain]  # as it always was: it rings
    flat, f = pages_of(quiet(lambda: False))
    flat.page(code)
    assert f.keys == [plain + MARK]


def _boom() -> bool:
    raise RuntimeError("dictionary changed size during iteration")


@pytest.mark.parametrize("holds", [None, _boom, lambda: None, lambda: 0], ids=["not attached", "raises", "none", "0"])
@pytest.mark.parametrize("code", LISTED + CANNOT_TELL)
def test_qp_a_trade_state_that_cannot_be_read_rings(code: str, holds: Callable[[], Any] | None) -> None:
    pages, f = pages_of(quiet(holds))
    pages.page(code)
    assert f.keys == [runtime.page_key(code, IN)]


@pytest.mark.parametrize(
    "code",
    [
        "LEASE_LOST",
        "BROKER_UNREACHABLE",
        "TRADE_STREAM_DOWN",
        "DISARMED_LATCH",
        "LATCH_STOP_SLIPPAGE",
        "ARM_WINDOW_NOT_READY",
        "STOP_MOVE_WAITING_T2",
        "FLATTEN_FAILED_T2",
        "OVERNIGHT_HOLD",
        "BROKER_REJECTED_ENTRY_403",
        "EXIT_STOP_UNCONFIRMED_T3",
    ],
)
def test_qp_a_code_of_the_silent_list_keeps_its_key_and_the_trades_are_not_even_asked(code: str) -> None:
    """The host's evening command reads the delivery latches by their key: every ordinary page keeps the one it had."""
    asked: list[int] = []

    def holds() -> bool:
        asked.append(1)
        return True

    pages, f = pages_of(quiet(holds))
    pages.page(code)
    assert f.keys == [runtime.page_key(code, IN)] and asked == []


@pytest.mark.parametrize(
    "code", ["BRAND_NEW", "BRAND_NEW_2_T7", "PROTECT_MISSING_X", "LATCH_BRAND_NEW", "DISARMED", "X_LEASE_LOST", ""]
)
def test_qp_a_code_on_neither_list_is_taken_for_a_danger(code: str) -> None:
    """QB-6: nobody decided it, so it is not known to be harmless: as a listed one, it rings while a trade may be open."""
    q = quiet(lambda: True)
    pages, f = pages_of(q)
    pages.page(code)
    key = runtime.page_key(code, IN)
    assert f.keys == [key] and listed(code) and q.danger(code)
    q.may_hold = lambda: False
    pages, f = pages_of(q)
    pages.page(code)
    assert f.keys == [key + MARK]


def test_qp_a_clock_that_fails_never_keeps_a_page_that_became_a_danger_from_ringing() -> None:
    """QB-7: not known whether it made a sound, or whether it would now: it is sent again."""
    for fails in ("when it was marked", "when it is asked again"):
        holds, clock = [False], [False]

        def now(clock: list[bool] = clock) -> dt.datetime:
            if clock[0]:
                raise OSError("no clock")
            return IN.replace(hour=12)  # by day, so that a clock that works says: it rang then, and needs no more

        q = QuietPages(QuietHours.parse(NIGHT), now)
        q.on, q.may_hold = True, lambda holds=holds: holds[0]
        clock[0] = fails == "when it was marked"
        assert q.suffix("PROTECT_MISSING_T1") == MARK
        holds[0] = True
        clock[0] = not clock[0]
        assert q.rings_now("PROTECT_MISSING_T1"), fails
        assert q.suffix("PROTECT_MISSING_T1") == "" and not q.rings_now("PROTECT_MISSING_T1")


@pytest.mark.parametrize("text", [f" {NIGHT}", f"{NIGHT} ", f"{NIGHT}\n", f"\t{NIGHT}"])
def test_qp_the_setting_is_read_as_it_was_written_and_never_tidied(text: str) -> None:
    """QB-7: what is not exactly a setting gives no quiet hours, from the variable to the rule."""
    got = Settings.from_environ({"QD_ACCOUNT_REF": "live-main", "QD_QUIET_HOURS": text}).quiet_hours
    assert got == text and QuietHours.parse(got) is None


@pytest.mark.parametrize("setting", [None, "nonsense", "22:00-07:00 Europe/Nowhere"])
def test_qp_with_no_usable_setting_no_key_is_marked(setting: str | None) -> None:
    pages, f = pages_of(quiet(lambda: False, setting=setting))
    pages.page("PROTECT_MISSING_T1")
    assert f.keys == [runtime.page_key("PROTECT_MISSING_T1", IN)]


def test_qp_until_the_channels_carry_the_rule_no_key_is_marked() -> None:
    q = quiet(lambda: False)
    q.on = False
    pages, f = pages_of(q)
    pages.page("PROTECT_MISSING_T1")
    assert f.keys == [runtime.page_key("PROTECT_MISSING_T1", IN)]


def test_qp_the_priority_and_the_ledger_line_of_a_silent_page_are_what_they_were(tmp_path: Path) -> None:
    ledger = tmp_path / runtime.PAGE_LEDGER
    pages, f = pages_of(quiet(lambda: False), ledger)
    pages.page("LATCH_UNPROTECTED")
    pages.page("LEASE_LOST")
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    assert f.priorities == [5, 5]
    assert [(r["event"], r["code"], r["priority"], r["outcome"]) for r in rows] == [
        ("page", "LATCH_UNPROTECTED", 5, "queued"),
        ("page", "LEASE_LOST", 5, "queued"),
    ]
    assert all(set(r) == {"ts", "proc", "event", "code", "priority", "channel", "outcome"} for r in rows)


# ---- is a trade open? (`Gateway.may_hold`) -------------------------------------------------------------------------
def test_qp_a_gateway_that_has_not_read_the_broker_yet_may_hold(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    assert r.gw.may_hold() is True  # a job never polls: it is always here
    r.gw.poll()
    assert r.gw.may_hold() is False


def test_qp_a_trade_that_holds_and_an_entry_that_may_have_filled_both_count(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.may_hold() is False
    _, t = r.entered(fill=False)
    assert t.state == "entering" and t.held == 0 and r.gw.may_hold() is True
    r.b.fill(t.entry_cid, "20.00")
    r.gw.poll()
    assert t.held == 10 and r.gw.may_hold() is True


def test_qp_a_position_of_nobody_s_counts(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.b.pos["ZZZ"] = [5, Decimal(10), AssetClass.STOCK]
    r.gw.poll()
    assert not r.oms.active() and r.gw.may_hold() is True


def test_qp_an_old_view_of_the_broker_says_nothing_about_now(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    assert r.gw.may_hold() is False
    r.clock.sleep(31)
    assert r.gw.may_hold() is True


def test_qp_the_question_waits_for_no_lock_and_asks_no_broker(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    calls = dict(r.b.calls)
    got: list[bool] = []
    with r.gw.lock:
        t = threading.Thread(target=lambda: got.append(r.gw.may_hold()), daemon=True)
        t.start()
        t.join(2.0)
    assert got == [False] and r.b.calls == calls


# ---- the once-a-day key --------------------------------------------------------------------------------------------
def _wired(tmp_path: Path, holds: dict[str, bool], at: list[dt.datetime]) -> tuple[Rig, Fired]:
    r = Rig(tmp_path)
    q = quiet(lambda: holds["now"])
    q._now = lambda: at[0]
    pages, f = pages_of(q)
    r.gw.page, r.gw.resolve, r.gw.rings_now = pages.page, pages.resolve, pages.rings_now
    return r, f


def test_qp_a_page_sent_silently_that_becomes_danger_the_same_night_is_sent_again_to_ring_once(tmp_path: Path) -> None:
    holds, at = {"now": False}, [IN]
    r, f = _wired(tmp_path, holds, at)
    plain = runtime.page_key("SHORT_POSITION", IN)
    for _ in range(3):
        r.gw._condition("SHORT_POSITION")
    assert f.keys == [plain + MARK]
    holds["now"] = True
    for _ in range(3):
        r.gw._condition("SHORT_POSITION")
    assert f.keys == [plain + MARK, plain]
    holds["now"] = False
    r.gw._condition("SHORT_POSITION")
    holds["now"] = True
    r.gw._condition("SHORT_POSITION")
    assert f.keys == [plain + MARK, plain]  # it rang already: once a day, as ever


def test_qp_a_page_that_rang_by_day_is_not_repeated_by_day_and_rings_at_night(tmp_path: Path) -> None:
    holds, at = {"now": False}, [OUT]
    r, f = _wired(tmp_path, holds, at)
    plain = runtime.page_key("SHORT_POSITION", IN)
    r.gw._condition("SHORT_POSITION")  # by day it makes its sound whatever its key says
    holds["now"] = True
    r.gw._condition("SHORT_POSITION")
    assert f.keys == [plain + MARK]  # outside the hours: as today
    at[0] = IN
    r.gw._condition("SHORT_POSITION")
    assert f.keys == [plain + MARK, plain]


def test_qp_a_page_sent_silently_at_night_that_becomes_danger_in_the_morning_rings(tmp_path: Path) -> None:
    holds, at = {"now": False}, [IN]
    r, f = _wired(tmp_path, holds, at)
    r.gw._condition("SHORT_POSITION")
    holds["now"], at[0] = True, OUT
    r.gw._condition("SHORT_POSITION")
    assert f.keys[-1] == runtime.page_key("SHORT_POSITION", IN)


def test_qp_a_code_off_the_list_is_still_paged_once_a_day_whatever_is_held(tmp_path: Path) -> None:
    holds, at = {"now": False}, [IN]
    r, f = _wired(tmp_path, holds, at)
    r.gw._condition("LEASE_LOST")
    holds["now"] = True
    r.gw._condition("LEASE_LOST")
    assert f.keys == [runtime.page_key("LEASE_LOST", IN)]


def test_qp_a_question_that_cannot_be_answered_never_breaks_the_page_path(tmp_path: Path) -> None:
    """The clock fails, then the trades cannot be read: the page goes out, rings, and nothing is raised."""
    holds, at = {"now": False}, [IN]
    r, f = _wired(tmp_path, holds, at)

    def no_clock() -> dt.datetime:
        raise OSError("no clock")

    q = quiet(lambda: holds["now"])
    q._now = no_clock
    pages, f = pages_of(q)
    r.gw.page, r.gw.rings_now = pages.page, pages.rings_now
    r.gw._condition("SHORT_POSITION")
    q.may_hold = _boom
    r.gw._condition("SHORT_POSITION")
    assert f.keys == [runtime.page_key("SHORT_POSITION", IN) + MARK, runtime.page_key("SHORT_POSITION", IN)]


# ---- from where the gateway and the job raise them -------------------------------------------------------------------
def _real(r: Rig) -> Fired:
    """The rig's own pages through `runtime.Pages`, in the hours, with the gateway's own answer (as `build` wires it)."""
    q = quiet(r.gw.may_hold)
    pages, f = pages_of(q)
    raised = r.gw.page

    def page(code: str) -> None:
        raised(code)
        pages.page(code)

    r.gw.page, r.gw.rings_now = page, pages.rings_now
    return f


def _keys(f: Fired, code: str) -> set[str]:
    """The keys `code` went out under. The plain one rings only because the code is listed."""
    assert listed(code)
    return {k for k in f.keys if k.startswith(code.lower() + ":")}


@pytest.mark.parametrize(("code", "qty"), [("SHORT_POSITION", -5), ("UNKNOWN_POSITION", 5)])
def test_qp_a_poll_that_finds_a_position_the_system_will_not_manage_rings(tmp_path: Path, code: str, qty: int) -> None:
    r = Rig(tmp_path)
    r.arm()
    f = _real(r)
    r.b.pos["XYZ"] = [qty, Decimal(10), AssetClass.STOCK]
    r.gw.poll()
    r.gw.poll()
    assert _keys(f, code) == {runtime.page_key(code, IN)}  # the plain key: it rings
    assert not [k for k in f.keys if k.endswith(MARK)]


def test_qp_a_poll_that_finds_a_trade_with_no_stop_rings(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    f = _real(r)
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.refuse_stop_types = {"stop"}  # the broker takes the entry and never a stop
    r.b.fill(t.entry_cid, "2.00")
    for _ in range(65):
        r.clock.sleep(2)
        r.beat()
        r.gw.poll()
        if "LATCH_UNPROTECTED" in r.pages:
            break
    assert "LATCH_UNPROTECTED" in r.pages and t.held > 0
    assert _keys(f, "LATCH_UNPROTECTED") == {runtime.page_key("LATCH_UNPROTECTED", IN)}


def test_qp_a_do_not_exercise_sweep_that_never_read_the_positions_rings(tmp_path: Path) -> None:
    """The gateway's own sweep, two minutes of failed reads: the last view of the broker is too old to say anything."""
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 14, 54, tzinfo=ET))
    r.gw.poll()
    assert r.gw.may_hold() is False  # flat, by a view just taken
    f = _real(r)

    def unreadable() -> Any:
        raise TransportError("HTTP 503")

    r.b.positions = unreadable  # type: ignore[method-assign]
    for _ in range(100):
        r.clock.sleep(2)
        r.gw.poll()
    assert _keys(f, "DNE_SWEEP_FAILED") == {runtime.page_key("DNE_SWEEP_FAILED", IN)}


def test_qp_the_expiry_job_that_cannot_read_the_positions_rings(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 14, 55, tzinfo=ET))
    r.build(job=True)
    f = _real(r)

    def unreadable() -> Any:
        raise TransportError("HTTP 503")

    r.b.positions = unreadable  # type: ignore[method-assign]
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.FAILED
    assert _keys(f, "DNE_SWEEP_FAILED") == {runtime.page_key("DNE_SWEEP_FAILED", IN)}


def test_qp_a_close_that_is_put_off_makes_no_sound(tmp_path: Path) -> None:
    """FLATTEN_DEFERRED: no quote or a halt. The stop rests, and the close is tried at every poll."""
    held, f = pages_of(quiet(lambda: True))
    held.page("FLATTEN_DEFERRED_T1")
    assert "FLATTEN_DEFERRED" not in RINGS and f.keys == [runtime.page_key("FLATTEN_DEFERRED_T1", IN)]


@pytest.mark.skipif("exit_not_flat" not in STANDING, reason="the exit_not_flat latch is on a branch not merged yet")
def test_qp_joined_an_option_an_engine_cannot_flatten_rings_five_minutes_on_though_its_price_steps_ran_out(
    tmp_path: Path,
) -> None:
    """The price steps of an option's flatten run out without a page of their own (`OMS.flatten`: the page is for a
    stock). When the engine asked for it, LATCH_EXIT_NOT_FLAT is the page. It must RUN once both branches are joined."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.beat()
    r.gw.poll()
    f = _real(r)
    ask = r.intent(
        "flatten", engine="options_clone", option=True, qty=1, limit=None, stop=None, otype="market", reason="FLAT"
    )
    assert r.submit(ask).status == "accepted"
    for _ in range(64):  # five minutes and a little: nobody takes a sell
        r.clock.sleep(5)
        r.beat()
        r.quotes.set(OCC, "1.95", "2.05")
        r.gw.poll()
    assert t.held == 1 and "FLATTEN_LADDER_EXHAUSTED" not in r.pages
    assert _keys(f, "LATCH_EXIT_NOT_FLAT") == {runtime.page_key("LATCH_EXIT_NOT_FLAT", IN)}


@pytest.mark.parametrize("tail", ["", "_T1", "_2", "_2_T1", "_12_T34"])
def test_qp_a_listed_page_rings_whatever_numbers_follow_its_code(tail: str) -> None:
    """A trade's number, and the number of an outage (the second loss of the database pages as `<CODE>_2`)."""
    q = quiet(lambda: False)
    assert listed("DATABASE_LOST_NO_STOP" + tail) and q.suffix("DATABASE_LOST_NO_STOP" + tail) == MARK
    assert not listed("LEASE_LOST" + tail)
