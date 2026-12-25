"""Joined: a standing latch and the arming's rule for a disarm that a poll makes before it has read the arming. A latch
that stands at a healthy start is one event: one page, one journal row, one report, however many starts follow. A latch
tripped before the poll's own read (a stop given up while the broker is read) is of the arming that read shows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.auto_arm import marker
from quantdesk_execution.risk import standing
from quantdesk_execution.risk.latches import KINDS, STANDING, week_key
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _first_night, enter, taken_and_confirmed
from unit.test_auto_arm_owner_stop import _rows
from unit.test_disarm_report import Api, _again, _polls


def _night(tmp_path: Path, *, auto: bool, held: bool) -> tuple[Any, Any]:
    r = _first_night(tmp_path)
    if auto:
        taken_and_confirmed(r)
    else:
        r.arm(env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed()
    t = None
    if held:
        doc, res = enter(r, "ABC")
        assert res.status == "accepted", res.codes
        t = r.trade(doc)
        r.b.fill(t.entry_cid, "20.00")
    _polls(r, 3, 5)
    r.pages.clear()
    return r, t


def _told(r: Any, *apis: Api) -> tuple[int, int, int]:
    """DISARMED_LATCH pages, LATCH rows, LATCH reports."""
    rows = [x for x in _rows(r) if x["reason_code"] == "LATCH"]
    got = [x for a in apis for x in a.got if x["reason_code"] == "LATCH"]
    return r.pages.count("DISARMED_LATCH"), len(rows), len(got)


@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("auto", [False, True])
@pytest.mark.parametrize("kind", [*KINDS, *STANDING])
def test_joined_a_latch_that_stands_is_one_disarm_however_many_healthy_starts_follow(
    tmp_path: Path, kind: str, auto: bool, held: bool
) -> None:
    r, t = _night(tmp_path, auto=auto, held=held)
    apis = [Api(r)]
    day = r.gw.ny_date()
    r.gw.latches.trip(kind, week_key(day) if kind == "week" else day.isoformat(), kind.upper(), r.clock())
    _polls(r, 3, 5)
    assert not r.gw.armed() and _told(r, *apis) == (1, 1, 1)
    for _ in range(2):
        r.restart()
        apis.append(Api(r))
        _polls(r, 5, 5)
        assert not r.gw.armed() and _told(r, *apis) == (1, 1, 1)
        assert r.gw.arm_refused == (["AUTO_RESTART"] if auto else ["LATCHED"])  # an automatic one is never restored
    if not auto:  # his newer arming is refused while it stands, which is no second disarm, and taken once it is gone
        proto.later(r, 60)
        _again(r)
        _polls(r, 3, 5)
        assert r.gw.arm_refused == ["LATCHED"] and _told(r, *apis) == (1, 1, 1)
        (r.gw.latches.root / kind).unlink()
        _polls(r, 3, 5)
        assert r.gw.armed()
    assert t is None or (t.held == t.qty and len(r.b.resting_stops("ABC")) == 1)
    assert marker.read(r.data).present  # automatic arming stays off until he switches it on again


@pytest.mark.parametrize("newer", [False, True])
def test_joined_a_stop_given_up_before_the_poll_reads_the_arming_ends_the_one_that_read_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newer: bool
) -> None:
    """The lost lease store's rule puts stops back while the broker is read. A trade it gives up trips `unprotected`, and
    a latch no disk takes disarms at once: before the read. Also when that read shows his newer arming: it is not taken
    as armed over the fault, in this process or the next, and only a still newer one is."""
    r, t = _night(tmp_path, auto=False, held=True)
    api = Api(r)
    real = r.gw._account_gate
    gave_up: list[bool] = []

    def gives_up() -> None:
        if not gave_up:
            gave_up.append(r.gw._unread)
            with monkeypatch.context() as mp:
                mp.setattr(standing.StandingStops, "_found", _no_room)
                r.gw.standing.given_up(t)
        real()

    monkeypatch.setattr(r.gw, "_account_gate", gives_up)
    if newer:
        proto.later(r, 60)
        _again(r)
    _polls(r, 5)
    assert gave_up == [True] and not r.gw.armed() and _told(r, api) == (1, 1 + newer, 1)
    r.restart()
    after = Api(r)
    _polls(r, 30)
    assert not r.gw.armed() and _told(r, api, after) == (1, 1 + newer, 1)
    assert t.held == t.qty and len(r.b.resting_stops("ABC")) == 1
    _again(r)
    _polls(r, 5)
    assert r.gw.armed()


def _no_room(*_a: Any, **_k: Any) -> None:
    raise OSError(28, "no space left")
