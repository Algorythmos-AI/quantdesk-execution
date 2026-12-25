"""GS-1 to GS-6 of the general review of the standing stops, and each of their thresholds at its exact second.

Every silent engine's every trade is closed whatever becomes of the latch, a latch that could not be written is owed
after its condition is over, a second episode of a day is paged again, and a fault is told once and with its class.
"""

from __future__ import annotations

import datetime as dt
import errno
import json
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET, to_utc_iso

from doubles.night import NightRig, latch_page, latched, option_trade, run, run_until, sells
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.protect.first_stop import stop_in_time
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
OTHER = "gap_hunter"
OCC_2 = "ABC261204C00021000"
LATE = "STOP_NOT_CONFIRMED_IN_TIME"
FAILED = "STANDING_CHECK_FAILED"


def _s(n: float) -> dt.timedelta:
    return dt.timedelta(seconds=n)


def _full_disk(*_: object, **__: object) -> None:
    raise OSError(errno.ENOSPC, "no space left")


def _exit(r: NightRig, occ: str = OCC, reason: str = "TARGET") -> Any:
    r.clock.sleep(0.01)
    return r.submit(r.intent("exit", engine=ENGINE, option=True, occ=occ, qty=1, limit=1.9, stop=None, reason=reason))


def _new_arming(r: NightRig) -> None:
    r.verify_pager()
    r.arm_record = json.loads(json.dumps(r.arm_doc()))


def _at(r: NightRig, t: dt.datetime, *beat: str) -> None:
    """One poll at exactly `t`."""
    r.clock.t = t
    for e in beat:
        r.gw.heartbeat(e)
    r.gw.poll()


def _late(t: Trade) -> bool:
    return any(n[1:2] == [LATE] for n in t.notes)


# ---- GS-1 --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("written", [True, False])
def test_gs1_every_trade_of_every_silent_engine_is_closed_on_though_no_buyer_takes_the_first(
    tmp_path: Path, written: bool
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    option_trade(r, engine=ENGINE, occ=OCC_2)
    r.entered()  # the other engine's trade
    r.beat()
    last = r.clock()
    if not written:
        r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    run_until(r, last + _s(700), beat=())
    assert all(sells(r, s) for s in ("ABC", OCC, OCC_2))
    assert latched(r, "engine_silent") is written and not r.gw.armed()


# ---- GS-4 --------------------------------------------------------------------------------------------------------
def test_gs4_a_latch_not_written_is_owed_though_its_condition_is_over(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    _exit(r)
    trip = r.gw.latches.trip
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    run(r, 320)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    run(r, 10)
    assert t.state == "closed" and not latched(r, "exit_not_flat")
    _new_arming(r)
    run(r, 10)
    assert not r.gw.armed() and r.gw.arm_refused == ["LATCHED"]
    r.gw.latches.trip = trip  # type: ignore[method-assign]
    run(r, 5)
    assert latched(r, "exit_not_flat") and not r.gw.armed()


def test_gs4_a_blind_exits_latch_the_hook_could_not_write_refuses_every_arming_until_it_stands(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    option_trade(r, engine=ENGINE, occ=OCC_2)
    _exit(r, reason="EXIT_BLIND")
    trip = r.gw.latches.trip
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    _exit(r, OCC_2, "EXIT_BLIND")
    _new_arming(r)
    run(r, 10)
    assert not r.gw.armed() and r.gw.arm_refused == ["LATCHED"] and not latched(r, "blind_exits")
    r.gw.latches.trip = trip  # type: ignore[method-assign]
    run(r, 5)
    assert latched(r, "blind_exits") and not r.gw.armed()


# ---- GS-6 --------------------------------------------------------------------------------------------------------
def test_gs6_a_second_episode_of_the_day_is_paged_again(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    page, resolved = latch_page("exit_not_flat"), list[str]()
    r.gw.resolve = resolved.append
    option_trade(r, engine=ENGINE)
    _exit(r)
    run(r, 320)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    run(r, 10)
    assert r.pages.count(page) == 1 and page not in resolved  # its file stands: it is not over
    (r.gw.latches.root / "exit_not_flat").unlink()
    r.clock.sleep(60)
    _new_arming(r)
    run(r, 10)
    assert r.gw.armed() and resolved.count(page) == 1
    option_trade(r, engine=ENGINE, occ=OCC_2)
    _exit(r, OCC_2)
    run(r, 320)
    assert latched(r, "exit_not_flat") and r.pages.count(page) == 2


def test_guard_gs6_a_file_removed_while_its_condition_holds_is_back_and_not_paged_again(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    _exit(r)
    run(r, 320)
    (r.gw.latches.root / "exit_not_flat").unlink()
    run(r, 30)
    assert latched(r, "exit_not_flat") and r.pages.count(latch_page("exit_not_flat")) == 1


def test_gs6_an_unexpected_error_in_the_exit_hook_is_logged_with_its_class_and_the_exit_goes_out(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)

    def bad(*_: object) -> None:
        raise KeyError("x")

    r.gw.standing._asked = bad  # type: ignore[method-assign,assignment]
    assert _exit(r).status == "accepted" and len(sells(r, OCC)) == 1
    assert [f for e, f in r.logs if e == "standing_check_failed"] == [{"check": "asked", "error": "KeyError"}]


def test_gs6_a_check_that_still_fails_is_not_paged_as_over_while_the_view_is_gone(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    resolved: list[str] = []
    r.gw.resolve = resolved.append

    def bad() -> None:
        raise BrokerRejected(403, "x")

    r.gw.standing._sells_refused = bad  # type: ignore[method-assign]
    run(r, 30)
    view = r.gw._view
    r.gw._view = lambda: None  # type: ignore[method-assign]
    run(r, 75)
    r.gw._view = view  # type: ignore[method-assign]
    run(r, 100)
    assert r.pages.count(FAILED) == 1 and FAILED not in resolved


# ---- the exit hook ------------------------------------------------------------------------------------------------
def test_a_latch_the_hook_cannot_write_disarms_at_once_as_an_unreadable_latch(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    option_trade(r, engine=ENGINE, occ=OCC_2)
    _exit(r, reason="EXIT_BLIND")
    r.gw.latches.trip = _full_disk  # type: ignore[method-assign]
    assert _exit(r, OCC_2, "EXIT_BLIND").status == "accepted"
    assert not r.gw.armed() and "LATCH_UNREADABLE" in r.pages  # before any poll


def test_a_stop_move_starts_no_five_minutes_and_is_no_blind_exit(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    t = option_trade(r, engine=ENGINE, occ=OCC_2)
    _exit(r, reason="EXIT_BLIND")
    doc = r.intent("protect", engine=ENGINE, option=True, occ=OCC_2, qty=1, stop=1.6, reason="EXIT_BLIND")
    r.submit(doc)
    assert not t.exit_asked_at and not latched(r, "blind_exits")


def test_a_blind_exit_posted_again_after_the_owner_cleared_the_latch_trips_nothing(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    t = option_trade(r, engine=ENGINE, occ=OCC_2)
    _exit(r, reason="EXIT_BLIND")
    doc = r.intent("exit", engine=ENGINE, option=True, occ=OCC_2, qty=1, limit=1.9, stop=None, reason="EXIT_BLIND")
    r.submit(doc)
    assert latched(r, "blind_exits")
    (r.gw.latches.root / "blind_exits").unlink()
    r.submit(doc)
    r.gw.standing.asked(doc, r.gw.oms.trades[t.trade_id])  # and the hook itself, whatever hands it the intent again
    assert not latched(r, "blind_exits")


# ---- the first stop: when it is judged ------------------------------------------------------------------------------
def _filled_and_no_stop_shown(tmp_path: Path) -> tuple[NightRig, Trade, dt.datetime]:
    """A contract filled now; the broker answers no send of a stop."""
    r = NightRig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    real = r.b.place

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in ("stop", "stop_limit"):
            raise TransportError("timeout")
        return real(req)

    r.b.place = place  # type: ignore[method-assign]
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    filled = r.b.rec(t.entry_cid).filled_at
    assert filled is not None
    run_until(r, filled + _s(50), every=5)
    return r, t, filled


def test_a_first_stop_is_late_at_sixty_seconds_and_not_at_fifty_nine(tmp_path: Path) -> None:
    r, t, filled = _filled_and_no_stop_shown(tmp_path)
    _at(r, filled + _s(59), ENGINE, OTHER)
    assert not _late(t)
    _at(r, filled + _s(60), ENGINE, OTHER)
    assert _late(t)


def test_a_first_stop_is_not_judged_on_a_view_that_was_not_read(tmp_path: Path) -> None:
    r, t, filled = _filled_and_no_stop_shown(tmp_path)
    r.b.fail_reads = 1
    _at(r, filled + _s(61), ENGINE, OTHER)
    assert not _late(t)
    _at(r, filled + _s(63), ENGINE, OTHER)
    assert _late(t)


def test_a_trade_the_manager_gave_up_is_not_judged_late_too(tmp_path: Path) -> None:
    r, t, filled = _filled_and_no_stop_shown(tmp_path)
    t.protect_given_up = True
    _at(r, filled + _s(61), ENGINE, OTHER)
    assert not _late(t)


@pytest.mark.parametrize(("after", "in_time"), [(60, True), (61, False)])
def test_a_stop_the_broker_took_sixty_seconds_after_the_fill_is_in_time(
    tmp_path: Path, after: int, in_time: bool
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    filled = r.b.rec(t.entry_cid).filled_at
    assert filled is not None
    r.b.orders[t.stop_broker_id].submitted_at = filled + _s(after)
    r.sender._open.clear()
    r.sender._done.clear()
    assert stop_in_time(r.oms, t, filled + _s(90), 60.0) is in_time


@pytest.mark.parametrize(("ago", "due"), [(59, False), (60, True)])
def test_a_late_trades_next_try_is_due_a_minute_after_the_last(tmp_path: Path, ago: int, due: bool) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    t.give_up_at = to_utc_iso(r.clock() - _s(ago))
    assert r.gw.standing._due(t) is due


# ---- the other thresholds ---------------------------------------------------------------------------------------------
def test_an_engine_is_silent_at_six_hundred_seconds_and_not_at_five_ninety_nine(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    r.beat()
    last = r.clock()
    run_until(r, last + _s(590), beat=(OTHER,))
    _at(r, last + _s(599), OTHER)
    assert not latched(r, "engine_silent")
    _at(r, last + _s(600), OTHER)
    assert latched(r, "engine_silent")


def test_an_exit_is_not_flat_at_three_hundred_seconds_and_not_at_two_ninety_nine(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    _exit(r)
    asked = dt.datetime.fromisoformat(t.exit_asked_at).astimezone(ET)
    run_until(r, asked + _s(290))
    _at(r, asked + _s(299), ENGINE, OTHER)
    assert not latched(r, "exit_not_flat")
    _at(r, asked + _s(300), ENGINE, OTHER)
    assert latched(r, "exit_not_flat")


@pytest.mark.parametrize(("off", "held"), [(-1, False), (0, True)])
def test_a_position_is_held_past_the_close_from_the_very_second_of_the_close(
    tmp_path: Path, off: int, held: bool
) -> None:
    r = NightRig(tmp_path, now=dt.datetime(2026, 12, 1, 15, 30, tzinfo=ET))
    r.arm()
    option_trade(r)
    r.gw.oms.flatten = lambda *a, **k: False  # type: ignore[method-assign]  # nothing sells: the poll takes no time
    run_until(r, dt.datetime(2026, 12, 1, 15, 59, 50, tzinfo=ET))
    _at(r, dt.datetime(2026, 12, 1, 16, 0, tzinfo=ET) + _s(off), ENGINE, OTHER)
    assert latched(r, "held_past_close") is held


def test_the_wait_for_a_first_heartbeat_is_paged_at_a_hundred_and_twenty_seconds_and_not_before(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r, engine=ENGINE)
    run(r, 10)
    r.restart()
    start = r.clock()
    run_until(r, start + _s(115), beat=(OTHER,))
    _at(r, start + _s(119), OTHER)
    assert "ARM_REFUSED" not in r.pages
    _at(r, start + _s(120), OTHER)
    assert r.pages.count("ARM_REFUSED") == 1
