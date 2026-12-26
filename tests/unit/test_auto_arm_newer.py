"""The api serves another arming, a newer one that can be read: the older one is over from that poll on, whether or not
the new one passes this service's own checks. The owner ended it when he made the new one, with the figures he wants now.

The refused one is asked again at every poll and counts once it passes. Open trades stay protected and are closed as with
any arming that ended. Nothing is suspended, disarmed or paged for it beyond the one ARM_REFUSED."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.auto_arm import marker, night
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _first_night, _polls, enter, taken_and_confirmed
from unit.test_auto_arm_owner_stop import _at, _his, _rows

WHO = ["owner", "auto"]


def _in_force(tmp_path: Path, who: str) -> Any:
    r: Any = _first_night(tmp_path)
    if who == "auto":
        taken_and_confirmed(r)
    else:
        r.arm(env="paper", issued_at=r.clock().isoformat())
    _polls(r, 5)
    assert r.gw.armed() and r.gw.arming.per_trade_max_loss_usd == 200
    r.pages.clear()
    return r


def _newer(r: Any, why: str = "", **over: Any) -> dict[str, Any]:
    """He armed by hand again, with 50 a trade. `why`: what this service has against it."""
    proto.later(r, 1)
    if why == "PAGER_UNVERIFIED":
        (r.data / "pager-check.json").unlink()
    env = "live" if why == "ENV_MISMATCH" else "paper"
    r.arm_record = json.loads(
        json.dumps(r.arm_doc(**{"env": env, "issued_at": r.clock().isoformat(), "per_trade_max_loss_usd": 50, **over}))
    )
    doc: dict[str, Any] = r.arm_record
    return doc


@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("why", ["ENV_MISMATCH", "PAGER_UNVERIFIED"])
def test_newer_arming_that_is_refused_ends_the_older_one(tmp_path: Path, who: str, why: str) -> None:
    r = _in_force(tmp_path, who)
    _newer(r, why)
    _polls(r, 1)
    assert r.gw.arming is None and why in r.gw.arm_refused and not (r.data / "armed").exists()
    _, got = enter(r, "ABC", qty=1)
    assert got.status == "refused" and "NOT_ARMED" in got.codes
    _polls(r, 100)
    assert r.gw.arming is None and r.pages == ["ARM_REFUSED"] and why in r.gw.arm_refused
    assert _rows(r) == [] and r.disarm_reports == [] and r.gw.disarmed == {} and not marker.read(r.data).present
    if who == "auto":
        assert _his(r) and night.read(r.data).status == night.ENDED


@pytest.mark.parametrize("who", WHO)
def test_newer_arming_counts_from_the_poll_at_which_it_passes(tmp_path: Path, who: str) -> None:
    r = _in_force(tmp_path, who)
    _newer(r, "PAGER_UNVERIFIED")
    _polls(r, 20)
    assert not r.gw.armed()
    r.verify_pager()
    _polls(r, 1)
    assert r.gw.armed() and r.gw.arming.per_trade_max_loss_usd == 50 and (r.data / "armed").exists()


@pytest.mark.parametrize("who", WHO)
def test_newer_arming_that_passes_takes_the_place_of_the_older_one_in_that_poll(tmp_path: Path, who: str) -> None:
    r = _in_force(tmp_path, who)
    _newer(r)
    _polls(r, 1)
    assert r.gw.armed() and r.gw.arming.per_trade_max_loss_usd == 50 and r.pages == []


@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("ended", ["a newer one is refused", "the api serves none"])
def test_newer_arming_that_is_refused_leaves_an_open_trade_protected_and_closed_as_ever(
    tmp_path: Path, who: str, ended: str
) -> None:
    """The same in every step as when he disarms at the console."""
    r = _in_force(tmp_path, who)
    doc, got = enter(r, "ABC", qty=1)
    assert got.status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "20.00")
    _polls(r, 2)
    stop = [(o.id, o.qty) for o in r.b.resting_stops("ABC")]
    assert len(stop) == 1
    if ended == "a newer one is refused":
        _newer(r, "ENV_MISMATCH")
    else:
        r.arm_record = None
    _polls(r, 30)
    assert r.gw.arming is None and [(o.id, o.qty) for o in r.b.resting_stops("ABC")] == stop
    assert (r.data / "armed").exists()  # a trade is open: no deploy over it
    r.b.fill(stop[0][0], "18.99")
    _polls(r, 3)
    assert not r.gw.oms.active() and not (r.data / "armed").exists() and not marker.read(r.data).present


@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("what", ["invalid", "failed", "older", "same_second"])
def test_newer_arming_only_a_readable_and_newer_one_ends_the_older(tmp_path: Path, who: str, what: str) -> None:
    r = _in_force(tmp_path, who)
    held = r.gw.arming
    if what == "failed":
        _newer(r, "ENV_MISMATCH")
        r.arm_down = True
    elif what == "invalid":
        _newer(r, per_trade_max_loss_usd="much")
    else:
        at = held.issued_at - dt.timedelta(minutes=1 if what == "older" else 0)
        _newer(r, "ENV_MISMATCH", issued_at=at.isoformat())
    _polls(r, 5)
    assert r.gw.arming is held and r.gw.armed()
    assert (r.gw.arm_refused == ["ARM_INVALID"]) == (what == "invalid")


def test_newer_arming_a_take_the_api_never_noted_is_let_go_with_no_fault(tmp_path: Path) -> None:
    r: Any = _first_night(tmp_path)
    r.take_answer = None
    taken_and_confirmed(r)
    r.pages.clear()
    _newer(r, "ENV_MISMATCH")
    _polls(r, 30)
    assert r.gw.arming is None and night.read(r.data).status == night.DROPPED and r.pages.count("ARM_REFUSED") == 1
    assert _rows(r) == [] and r.disarm_reports == [] and not marker.read(r.data).present


def test_newer_automatic_arming_never_takes_the_place_of_one_in_force(tmp_path: Path) -> None:
    """His own is over too; the automatic one stays refused for the night, as ever."""
    r = _in_force(tmp_path, "owner")
    proto.later(r, 1)
    proto.issue(r)
    _polls(r, 30)
    assert r.gw.arming is None and night.read(r.data).status == night.REFUSED
    assert "ALREADY_ARMED" in r.gw.arm_refused and r.pages == ["ARM_REFUSED"]


@pytest.mark.parametrize("who", WHO)
def test_newer_arming_that_is_refused_leaves_nothing_to_restore(tmp_path: Path, who: str) -> None:
    """After a restart too, and also when the api shows the older one again."""
    r = _in_force(tmp_path, who)
    old = r.arm_record
    _newer(r, "ENV_MISMATCH")
    _polls(r, 5)
    r.restart()
    _polls(r, 5)
    assert not r.gw.armed() and not marker.read(r.data).present and _rows(r) == []
    if who == "auto":
        r.arm_record = old
        _polls(r, 5)
        assert not r.gw.armed()


def test_newer_arming_that_is_refused_ends_the_older_one_also_when_that_one_comes_back(tmp_path: Path) -> None:
    r = _in_force(tmp_path, "owner")
    old = r.arm_record
    _newer(r, "ENV_MISMATCH")
    _polls(r, 1)
    r.arm_record = old
    _polls(r, 5)
    assert not r.gw.armed()


def test_newer_arming_at_the_end_of_the_night_his_disarm_still_stands_in_the_record(tmp_path: Path) -> None:
    r = _in_force(tmp_path, "auto")
    _newer(r, "ENV_MISMATCH")
    _polls(r, 1)
    seen = (r.data / night.FILE).read_bytes()
    _at(r, 15, 59, 50)
    _polls(r, 10)
    assert (r.data / night.FILE).read_bytes() == seen and _his(r)
