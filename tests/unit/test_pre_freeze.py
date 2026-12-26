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
@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("down_s", [2.0, 40.0, 110.0, 300.0])
def test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after(
    tmp_path: Path, kind: str, down_s: float
) -> None:
    """The lease store cannot be reached. A renewal that fails for that takes nothing from the lease this gateway
    was last granted: until that lease has run out by its own clock, less the margin (110 s), an exit or a flatten
    is carried out. Past it the intent is refused with LEASE_NOT_HELD (a code the engine posts again), nothing is
    tried and the stop rests on; posted again once the store is back, it is carried out."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()  # the last renewal that was granted
    r.lease_store.down = True
    quote = r.quotes.q.pop("ABC") if down_s >= 110 else None  # no price: the trade is left under its stop (DB-4)
    for _ in range(int(down_s / 2)):
        r.clock.sleep(2.0)
        r.beat()
        r.gw.poll()
    doc = r.intent(kind, qty=10, limit=19.98, stop=None)
    res = r.submit(doc)
    if quote is not None:
        r.quotes.q["ABC"] = quote
    if down_s < 110:
        assert r.lease.token is not None  # a store that cannot be reached is not a refusal
        assert res.status == "accepted" and res.detail["flat"] is True and t.state == "closed", (res.codes, t.notes)
        return
    assert res.status == "refused" and res.codes == ["LEASE_NOT_HELD"], (res.status, res.codes, res.detail)
    assert r.lease.token is None  # run out: nothing is held any more
    assert t.state == "open" and t.held == 10 and r.b.orders[t.stop_broker_id].status == "new"
    assert "EXIT_DEFERRED_STOP_UNCONFIRMED" not in [x[1] for x in t.notes]  # nothing was tried
    r.lease_store.down = False
    r.clock.sleep(2.0)
    r.beat()
    r.gw.poll()
    again = r.submit(doc)  # the same intent, posted again
    assert again.status == "accepted" and again.detail["flat"] is True and t.state == "closed"


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_frz_past_the_cut_off_of_a_lost_lease_store_an_exit_is_held_and_says_why(tmp_path: Path, kind: str) -> None:
    """DB-3: 108 s into the outage the lease still runs, but a sell could not be undone before it ends. The exit is
    accepted, not flat, and names the reason; nothing is sent and the stop rests on."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    r.lease_store.down = True
    quote = r.quotes.q.pop("ABC")  # no price: the trade is left under its stop until then (DB-4)
    for _ in range(54):
        r.clock.sleep(2.0)
        r.beat()
        r.gw.poll()
    r.quotes.q["ABC"] = quote
    placed = len(r.b.placed)
    res = r.submit(r.intent(kind, qty=10, limit=19.98, stop=None))
    assert r.lease.token is not None  # a store that cannot be reached is not a refusal
    assert res.status == "accepted" and res.codes == []
    assert res.detail == {"flat": False, "state": "open", "held": "EXIT_DEFERRED_DATABASE_LOST"}
    assert len(r.b.placed) == placed and t.held == 10 and r.b.orders[t.stop_broker_id].status == "new"


@pytest.mark.parametrize(("refusal", "store_then"), [("holder", "down"), ("holder", "up"), ("lock", "up")])
def test_frz_a_lease_the_store_refuses_ends_this_gateway_s_own_at_once(
    tmp_path: Path, refusal: str, store_then: str
) -> None:
    """The store answers and does not grant the lease: that is a refusal, not a doubt, and the token is gone at
    that renewal. With another holder in the row an exit is refused at once, whether or not the store can be read
    afterwards. With only the account's lock not had (the row still names this gateway, unexpired, and can be
    read), no other writer is shown and the exit goes."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.gw.poll()
    if refusal == "holder":
        r.lease_store.rows["live-main"] = ["execution-2", 7, r.clock() + dt.timedelta(minutes=5)]
    else:
        r.lease_store.acquire = lambda *a, **k: None  # type: ignore[method-assign]
    r.clock.sleep(2.0)
    r.beat()
    r.gw.poll()
    assert r.lease.token is None
    r.lease_store.down = store_then == "down"  # a store that then cannot be read restores nothing
    r.fill_sells_when_sleeping("ABC")
    res = r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    if refusal == "lock":
        assert res.status == "accepted" and res.detail["flat"] is True and t.state == "closed"
        return
    assert res.status == "refused" and res.codes == ["LEASE_NOT_HELD"]
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"


def test_frz_entries_stay_off_while_the_lease_store_cannot_be_reached(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    r.lease_store.down = True
    r.clock.sleep(2.0)
    r.beat()
    r.gw.poll()
    assert r.lease.token is not None and not r.lease.ok()  # held by its own clock; not shown by the store
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent(symbol="ABC", limit=20.0, stop=19.0))
    assert res.status == "refused" and not [o for o in r.b.orders.values() if o.side == "buy"]


@pytest.mark.parametrize(
    ("bid_then", "status", "codes"), [("19.99", "accepted", []), ("19.40", "refused", ["STOP_MOVE_REFUSED"])]
)
def test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent(
    tmp_path: Path, bid_then: str, status: str, codes: list[str]
) -> None:
    """A protect is answered STOP_MOVE_DEFERRED (the old stop's cancel is not confirmed), and the engine does not
    post it again. The end comes at a later poll: the stop rests at the level, or the market has come down to it
    and the level is dropped. `GET /v1/intents/{id}` then shows that end, also from a new process."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.slow_cancel = True
    doc = r.intent("protect", stop=19.5, reason="TRAIL")
    res = r.submit(doc)
    assert res.status == "refused" and res.codes == ["STOP_MOVE_DEFERRED"]
    view = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert view is not None and (view["status"], view["codes"]) == ("refused", ["STOP_MOVE_DEFERRED"])
    r.quotes.set("ABC", bid_then, "20.01")
    r.b.slow_cancel = False
    r.b.settle()
    r.clock.sleep(2.0)
    r.beat()
    r.gw.poll()
    want_stop = Decimal("19.50") if status == "accepted" else Decimal("19.00")
    assert [x.stop for x in r.b.resting_stops("ABC")] == [want_stop] and t.stop_deferred is None
    view = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert view is not None and (view["status"], view["codes"]) == (status, codes)
    again = r.submit(doc)  # posted again all the same: the same end, and nothing is done for it
    assert (again.status, again.codes) == (status, codes)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [want_stop]
    r.restart()
    view = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert view is not None and (view["status"], view["codes"]) == (status, codes)


def test_frz_a_stop_move_that_still_waits_shows_its_level_on_its_intent(tmp_path: Path) -> None:
    """While a protect answered STOP_MOVE_DEFERRED waits, `GET /v1/intents/{id}` shows the level that will be
    rested as `stop_pending` (the answer itself is unchanged); once the move has ended it is null. Another kind
    of intent never has one."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.slow_cancel = True
    doc = r.intent("protect", stop=19.5, reason="TRAIL")
    assert r.submit(doc).codes == ["STOP_MOVE_DEFERRED"]
    view = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert view is not None and view["stop_pending"] == 19.5
    assert (view["status"], view["codes"]) == ("refused", ["STOP_MOVE_DEFERRED"])
    assert r.gw.intent_view(t.trade_id, "gap_hunter")["stop_pending"] is None  # type: ignore[index]
    r.restart()
    view = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert view is not None and view["stop_pending"] == 19.5
    r.b.slow_cancel = False
    r.b.settle()
    r.clock.sleep(2.0)
    r.beat()
    r.gw.poll()
    view = r.gw.intent_view(doc["intent_id"], "gap_hunter")
    assert view is not None and view["stop_pending"] is None and view["status"] == "accepted"


@pytest.mark.parametrize(
    ("code", "priority"),
    [
        ("STOP_MOVE_WAITING", 3),
        ("STOP_MOVE_WAITING_T12", 3),
        ("STOP_UNDERSIZED_T1", 3),
        ("PROTECT_MISSING_T1", 5),
        ("LEASE_LOST", 5),
    ],
)
def test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent(
    code: str, priority: int
) -> None:
    from quantdesk_execution.runtime import page_priority

    assert page_priority(code) == priority


def test_frz_a_page_the_manager_ends_is_resolved_through_the_gateway(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    out: list[str] = []
    assert r.oms.resolve is not None
    r.oms.resolve("STOP_UNDERSIZED_T1")  # no resolver wired: nothing to tell, and no error
    r.gw.resolve = out.append
    r.oms.resolve("STOP_UNDERSIZED_T1")
    assert out == ["STOP_UNDERSIZED_T1"]
