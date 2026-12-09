"""Follow-ups before the freeze: the do-not-exercise retry window and the entitlement window run on the monotonic
clock, not on a wall clock that can be set back or forward."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from quantdesk_core.clock import ET

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.gateway import DNE_RETRY_WINDOW_S, ENTITLEMENT_WINDOW_S
from quantdesk_execution.types import AssetClass, Position

EXPIRY_DNE = dt.datetime(2026, 12, 4, 14, 55, tzinfo=ET)  # OCC expires today; the do-not-exercise time
TEN_MIN = dt.timedelta(minutes=10)


def _apart(r: Rig) -> Callable[[float], None]:
    """Give the gateway a monotonic clock of its own, apart from the wall clock; returns the step that moves both."""
    mono = [r.clock().timestamp()]
    r.gw.monotonic = lambda: mono[0]

    def tick(s: float) -> None:
        mono[0] += s
        if s > 0:
            r.clock.sleep(s)

    return tick


def _sweep_failing(tmp_path: Path) -> tuple[Rig, Callable[[float], None], list[bool]]:
    """An option that expires today is held, the do-not-exercise time has come, and the positions read fails (while
    `down[0]`): the first try of the sweep is made and has failed."""
    r = Rig(tmp_path, now=EXPIRY_DNE - dt.timedelta(minutes=1))
    tick = _apart(r)
    r.gw.poll()  # the calendar is read before the time
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    real, down = r.b.positions, [True]

    def positions() -> list[Position]:
        if down[0]:
            raise TransportError("HTTP 503")
        return real()

    r.b.positions = positions  # type: ignore[method-assign]
    tick(60)
    r.gw.poll()
    assert r.clock.t == EXPIRY_DNE and r.gw._dne_first is not None and r.gw._dne_done is None and r.b.dne == []
    return r, tick, down


@pytest.mark.parametrize("step", [-TEN_MIN, dt.timedelta(0), dt.timedelta(minutes=3)])
def test_frz_a_failed_sweep_is_paged_two_minutes_after_its_first_try_wherever_the_wall_clock_is_set(
    tmp_path: Path, step: dt.timedelta
) -> None:
    """The wall clock is set back ten minutes (to before the do-not-exercise time), left alone, or set forward three
    minutes just after the first failed try: the tries go on for the two minutes that really pass, and
    DNE_SWEEP_FAILED is paged then, not ten minutes late and not at once."""
    r, tick, _ = _sweep_failing(tmp_path)
    r.clock.t += step
    for _ in range(int(DNE_RETRY_WINDOW_S) // 2 - 1):
        tick(2)
        r.gw.poll()
        assert r.gw._dne_done is None and "DNE_SWEEP_FAILED" not in r.pages  # 118 s on: still trying
    tick(2)
    r.gw.poll()
    assert r.gw._dne_done == EXPIRY_DNE.date() and r.pages.count("DNE_SWEEP_FAILED") == 1 and r.b.dne == []


def test_frz_a_sweep_begun_is_tried_again_and_sent_after_the_wall_clock_is_set_back_before_its_time(
    tmp_path: Path,
) -> None:
    r, tick, down = _sweep_failing(tmp_path)
    r.clock.t -= TEN_MIN  # 14:45 by the wall now: before the do-not-exercise time
    tick(10)
    r.gw.poll()
    assert r.b.dne == []
    down[0] = False  # the broker answers again, forty seconds into the window
    tick(30)
    r.gw.poll()
    assert r.b.dne == [OCC] and "DNE_SENT" in r.pages and "DNE_SWEEP_FAILED" not in r.pages


def test_frz_a_time_since_the_first_try_that_reads_as_negative_ends_the_tries_and_pages(tmp_path: Path) -> None:
    r, tick, _ = _sweep_failing(tmp_path)
    tick(-5)
    r.gw.poll()
    assert r.gw._dne_done == EXPIRY_DNE.date() and r.pages.count("DNE_SWEEP_FAILED") == 1


def test_frz_before_its_time_no_sweep_is_begun_whatever_the_monotonic_clock_reads(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=EXPIRY_DNE - dt.timedelta(minutes=1))
    tick = _apart(r)
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    for _ in range(20):
        tick(2)
        r.gw.poll()
    assert r.gw._dne_first is None and r.b.dne == []  # 14:54:40: not yet
    tick(20)
    r.gw.poll()
    assert r.b.dne == [OCC]


@pytest.mark.parametrize(
    ("step", "after", "off"),
    [
        (-TEN_MIN, 88, False),
        (-TEN_MIN, 90, True),  # ninety seconds really passed: off, not ten minutes later
        (dt.timedelta(0), 88, False),
        (dt.timedelta(0), 90, True),
        (TEN_MIN, 60, False),  # a wall clock set forward does not turn entries off before the ninety seconds
        (TEN_MIN, 90, True),
    ],
)
def test_frz_failed_entitlement_reads_turn_entries_off_ninety_seconds_on_wherever_the_wall_clock_is_set(
    tmp_path: Path, step: dt.timedelta, after: int, off: bool
) -> None:
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.market.entitled = False
    r.gw.poll()  # the first failed read
    r.clock.t += step
    r.b.clock_skew = step  # the broker's clock is as right as it was
    for _ in range(after // 2):
        tick(2)
        r.beat()
        r.gw.poll()
    assert ("ENTITLEMENT_LOST" in r.gw.entries_off) is off


def test_frz_a_time_since_the_first_failed_entitlement_read_that_reads_as_negative_turns_entries_off(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    tick = _apart(r)
    r.arm()
    r.market.entitled = False
    for _ in range(3):
        tick(2)
        r.gw.poll()
    assert "ENTITLEMENT_LOST" not in r.gw.entries_off  # three failed reads in six seconds: not yet
    tick(-10)
    r.gw.poll()
    assert "ENTITLEMENT_LOST" in r.gw.entries_off
    assert ENTITLEMENT_WINDOW_S == 90.0


# ---- re-review: an exit with no writer's right is refused, not accepted -----------------------------------------------
@pytest.mark.parametrize("renewal_failed", [False, True])
def test_frz_an_exit_with_the_lease_store_down_and_the_lease_not_renewed_is_refused_for_the_engine_to_post_again(
    tmp_path: Path, renewal_failed: bool
) -> None:
    """The lease store is down. While this gateway's own lease still runs, an exit is carried out. Once a renewal
    has failed the gateway holds no lease: the exit is refused with LEASE_NOT_HELD (a code the engine posts
    again), never answered accepted with the lots still held; the stop rests on, and the exit posted again after
    the store is back is carried out."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.lease_store.down = True
    if not renewal_failed:
        res = r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
        assert res.status == "accepted" and res.detail["flat"] is True and t.state == "closed"
        return
    r.clock.sleep(2.0)
    r.gw.poll()
    doc = r.intent("exit", qty=10, limit=19.98, stop=None)
    res = r.submit(doc)
    assert res.status == "refused" and res.codes == ["LEASE_NOT_HELD"], (res.status, res.codes, res.detail)
    assert t.state == "open" and t.held == 10 and r.b.orders[t.stop_broker_id].status == "new"
    assert "EXIT_DEFERRED_STOP_UNCONFIRMED" not in [x[1] for x in t.notes]  # nothing was tried
    r.lease_store.down = False
    r.clock.sleep(2.0)
    r.gw.poll()
    again = r.submit(doc)  # the same intent, posted again
    assert again.status == "accepted" and again.detail["flat"] is True and t.state == "closed"
