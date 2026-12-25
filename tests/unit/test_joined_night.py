"""Joined: the five scenes the lead asked for before the branches go out together. (a) a latch and the arming's
`suspended` marker, (b) a closer's sell refused by the rate limit or lost, (c) reads by id that fail after a closer's
cancel, (d) nothing can be written, then a restart, (e) the end-of-day run's books and the arming's judgement."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.safety import DisarmReason

from doubles.night import Lots, NightRig, Uncovered, option_trade, run, sells
from doubles.rig import OCC
from quantdesk_execution import gateway, jobs, quiet
from quantdesk_execution.auto_arm import first_night, marker, night
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.reconcile import eod
from quantdesk_execution.risk import latches as latch_files
from quantdesk_execution.risk.latches import KINDS, STANDING, week_key
from quantdesk_execution.types import AssetClass
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _end_of_day, _first_night, _stopped_out, enter, taken_and_confirmed


# ---- (a) every latch ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", [*KINDS, *STANDING])
def test_joined_a_latch_tripped_while_nothing_is_armed_leaves_the_suspended_marker(tmp_path: Path, kind: str) -> None:
    """Automatic arming stays off for it until the owner switches it on again, also when the latch itself is gone (the
    day's ends with the day) and also in the next process."""
    r = proto.rig(tmp_path)
    assert not r.gw.armed() and r.gw.arming is None and not marker.read(r.data).present
    day = r.gw.ny_date()
    r.gw.latches.trip(kind, week_key(day) if kind == "week" else day.isoformat(), kind.upper(), r.clock())
    proto.later(r, 2)
    r.beat()
    r.gw.poll()
    assert marker.read(r.data).present
    (r.gw.latches.root / kind).unlink()
    r.restart()
    r.beat()
    r.gw.poll()
    proto.issue(r)
    proto.later(r, 1)
    r.gw.poll()
    assert not r.gw.armed() and "AUTO_SUSPENDED" in r.gw.arm_refused


# ---- (b) and (c): a closer whose sell or whose cancel is not answered ------------------------------------------------------
UNKNOWN_FOR_S = 120  # an order the broker does not show is looked for this long, and no stop is sent
DARK_S = 60
STOP_BACK_S = 30  # after a cancel no read by id can confirm
POLL_S = 5
RINGS_BY_S = 65  # a lot with no known stop for a minute, and the poll that sees it
NEEDS_THE_WATCH = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="red until the quiet part's NO_KNOWN_STOP (risk/trade_watch.py) is merged",
)


def _kill_3(r: NightRig) -> None:
    r.kill(3)


def _silent(_r: NightRig) -> None:
    """Nothing to do: `_until_close` stops the engine's heartbeats."""


def _session_end(r: NightRig) -> None:
    r.clock.t = r.clock.t.astimezone(ET).replace(hour=15, minute=54, second=50)


CLOSERS: dict[str, Callable[[NightRig], None]] = {"kill_3": _kill_3, "silent": _silent, "session_end": _session_end}


def _beats(closer: str) -> tuple[str, ...]:
    return ("gap_hunter",) if closer == "silent" else ("gap_hunter", "options_clone")


def _held(tmp_path: Path) -> NightRig:
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r)
    run(r, 10)
    r.pages.clear()
    return r


def _codes(r: NightRig) -> list[str]:
    return list(dict.fromkeys(r.pages))


def _one_sell_not_answered(r: NightRig, fault: str) -> list[dt.datetime]:
    """The first sell from here on meets `fault`. The times at which a sell was sent, that one first."""
    sent: list[dt.datetime] = []

    def once(req: Any) -> None:
        if req.side == "sell" and req.type == "limit":
            sent.append(r.clock())
            if len(sent) > 1:
                return
            if fault == "429":
                r.b.rate_limit_places = 1
            else:
                r.b.fail_next_place = fault

    r.b.on_place.append(once)
    return sent


@pytest.mark.parametrize("fault", ["429", "never_arrived", "lost_response"])
@pytest.mark.parametrize("closer", CLOSERS)
def test_joined_a_closer_s_sell_that_is_not_answered(tmp_path: Path, closer: str, fault: str) -> None:
    """The stop is cancelled for the sell, and the one sell is refused by the rate limit (which says nothing of whether
    it was placed), or is lost. The lot has no stop until the sell is known not to be there: a stop beside a sell that
    may still rest could sell twice. So never longer than that, no second sell before it, and the owner is told."""
    r = _held(tmp_path)
    lots, exact = Lots(r), Uncovered(r, OCC)
    sent = _one_sell_not_answered(r, fault)
    CLOSERS[closer](r)
    run(r, 1500, beat=_beats(closer))
    (t,) = r.oms.trades.values()
    print(
        "\nB",
        closer,
        fault,
        "bare",
        exact.longest,
        "in all",
        exact.total,
        "over",
        lots.oversold,
        t.state,
        t.held,
        len(sells(r, OCC)),
        _codes(r),
    )
    assert sent and not lots.oversold and exact.longest <= UNKNOWN_FOR_S + POLL_S
    if fault != "lost_response":  # a sell nobody can find: said while it lasts
        assert "ORDER_OUTCOME_UNKNOWN" in r.pages
        assert len(sent) > 1 and (sent[1] - sent[0]).total_seconds() >= UNKNOWN_FOR_S


@NEEDS_THE_WATCH
@pytest.mark.parametrize("fault", ["429", "never_arrived"])
@pytest.mark.parametrize("closer", CLOSERS)
def test_joined_a_closer_s_sell_nobody_can_find_rings_after_a_minute(tmp_path: Path, closer: str, fault: str) -> None:
    r = _held(tmp_path)
    exact = Uncovered(r, OCC)
    _one_sell_not_answered(r, fault)
    CLOSERS[closer](r)
    run(r, 200 + (r.gw.lim.engine_silent_s if closer == "silent" else 0), beat=_beats(closer))
    told = exact.told("NO_KNOWN_STOP")
    if exact.longest <= RINGS_BY_S:
        pytest.fail("the scene has to leave the lot bare for longer than a minute")  # not what the mark is for
    assert told is not None and told <= RINGS_BY_S


@pytest.mark.parametrize("reads", ["by_id", "both"])
@pytest.mark.parametrize("closer", CLOSERS)
def test_joined_reads_by_id_that_fail_after_a_closer_s_cancel(tmp_path: Path, closer: str, reads: str) -> None:
    """The stop's cancel lands, and for a minute no read by id can say so. Its end is taken from the open orders and the
    free lots: a stop rests again soon, nothing is sold twice, and nothing rings for a stop that was not missing for a
    minute."""
    r = _held(tmp_path)
    lots, exact = Lots(r), Uncovered(r, OCC)
    (stop,) = r.b.resting_stops(OCC)
    real_cancel, real_get, real_cid = r.b.cancel, r.b.get, r.b.get_by_client_id
    until: list[dt.datetime] = []

    def cancel(broker_order_id: str, **k: Any) -> None:
        real_cancel(broker_order_id, **k)
        if broker_order_id == stop.id and not until:
            until.append(r.clock() + dt.timedelta(seconds=DARK_S))

    def dark() -> bool:
        return bool(until) and r.clock() < until[0]

    def get(*a: Any, **k: Any) -> Any:
        if dark():
            raise TransportError("ReadTimeout")
        return real_get(*a, **k)

    def by_cid(*a: Any, **k: Any) -> Any:
        if dark() and reads == "both":
            raise TransportError("ReadTimeout")
        return real_cid(*a, **k)

    r.b.cancel = cancel  # type: ignore[method-assign]
    r.b.get = get  # type: ignore[method-assign]
    r.b.get_by_client_id = by_cid  # type: ignore[method-assign]
    back: list[dt.datetime] = []

    def rests() -> None:
        if until and not back and r.b.resting_stops(OCC):
            back.append(r.clock())

    r.clock.on_sleep.append(rests)
    CLOSERS[closer](r)
    run(r, 1500, beat=_beats(closer))
    (t,) = r.oms.trades.values()
    print(
        "\nC",
        closer,
        reads,
        "bare",
        exact.longest,
        "in all",
        exact.total,
        "over",
        lots.oversold,
        t.state,
        t.held,
        len(sells(r, OCC)),
        _codes(r),
    )
    assert until and back and not lots.oversold
    cancelled = until[0] - dt.timedelta(seconds=DARK_S)
    assert (back[0] - cancelled).total_seconds() <= STOP_BACK_S and exact.longest <= STOP_BACK_S
    missing = [p for p in r.pages if p.startswith(("NO_KNOWN_STOP", *quiet.UNPROTECTED))]
    assert missing == []  # what rings here is only that the close is not done (FLATTEN_NOT_FLAT, LATCH_HELD_PAST_CLOSE)


# ---- (d) nothing can be written ------------------------------------------------------------------------------------------
def _full(*_a: Any, **_k: Any) -> None:
    raise OSError(28, "No space left on device")


def test_joined_a_disarm_no_file_took_then_a_restart_has_ended_the_automatic_night(tmp_path: Path) -> None:
    """Neither the journal nor disarms.json (nor the marker) could take the disarm, and the process is replaced. The
    api still serves the arming: the next process holds none, and the night is over on the disk."""
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    proto.later(r, 10)
    with pytest.MonkeyPatch.context() as m:
        for mod in (latch_files, gateway, marker, night):
            m.setattr(mod, "durable_write", _full)
        r.gw.j.healthy = False
        r.data.chmod(0o555)
        try:
            r.gw.disarm(DisarmReason.CLOCK_SKEW)
        finally:
            r.data.chmod(0o755)
    assert not r.gw.armed() and night.read(r.data).in_force
    assert not marker.read(r.data).present and not (r.data / "disarms.json").exists()
    r.restart()
    for _ in range(5):
        proto.later(r, 2)
        r.beat()
        r.gw.poll()
        assert not r.gw.armed()
    assert night.read(r.data).status == night.ENDED and marker.read(r.data).code == "AUTO_RESTART"


# ---- (e) the end-of-day run's books ---------------------------------------------------------------------------------------
def _no_funds(*_a: Any, **_k: Any) -> Any:
    raise BrokerRejected(403, "insufficient buying power")


def _eod_night(tmp_path: Path) -> Any:
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    return r


def test_joined_a_night_flat_by_the_end_of_day_books_is_clean_for_the_arming(tmp_path: Path) -> None:
    r = _eod_night(tmp_path)
    got = _end_of_day(r)
    assert got["judged"] and got["traded"] and got["clean"], got
    assert not first_night.pending(r.data) and not marker.read(r.data).present
    assert not (r.data / eod.BLOCK_FILE).exists()


@pytest.mark.parametrize("held", ["at_the_first_look", "at_the_second_look"])
def test_joined_a_night_not_flat_by_the_end_of_day_books_is_not_clean_for_the_arming(tmp_path: Path, held: str) -> None:
    """The books call an entry that never came `absent` and look at the positions a second time for it: what the second
    look shows counts for the arming too, though the first showed nothing."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    if held == "at_the_first_look":
        _stopped_out(r)
    else:
        place = r.b.place
        r.b.place = _no_funds
        enter(r, "ABC")
        r.b.place = place
        run(r, 200)
        assert [t.state for t in r.oms.trades.values()] == ["absent"]
    real, reads = r.b.positions, [0]

    def positions() -> list[Any]:
        reads[0] += 1
        if reads[0] >= (1 if held == "at_the_first_look" else 2):
            r.b.pos[OCC] = [1, Decimal("2.00"), AssetClass.OPTION]
        return list(real())

    job = jobs.eod_reconcile

    def at_the_job(*a: Any) -> int:
        r.b.positions = positions
        return job(*a)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(jobs, "eod_reconcile", at_the_job)
        got = _end_of_day(r)
    assert got["judged"] and not got["clean"] and "NOT_FLAT" in got["reasons"], got
    assert first_night.pending(r.data) and marker.read(r.data).present and (r.data / eod.BLOCK_FILE).exists()
