"""A start is not a refusal, nor is an arming issued a moment ahead of this clock: while nothing else is against an
automatic arming it is not judged yet, nothing is written and the night's one try is not used. The wait never helps an
arming in: whatever a fresh judgement would refuse is refused, and it ends at 09:59 New York."""

from __future__ import annotations

import datetime as dt
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.safety import DisarmReason

from quantdesk_execution.auto_arm import marker, night
from quantdesk_execution.broker.base import TransportError
from unit import auto_arm_rig as proto
from unit.auto_arm_world import AUTO_ENV, T, World

UNCLEAN, NO_LEASE = "RECONCILE_UNCLEAN", "LEASE_NOT_HELD"


def _files(w: World) -> list[tuple[str, bytes]]:
    return [(p.name, p.read_bytes()) for p in sorted(w.data.iterdir()) if p.is_file()]


# ---- the start -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("codes", [[UNCLEAN], [NO_LEASE], [NO_LEASE, UNCLEAN]])
def test_wait_a_start_alone_is_not_judged_and_the_arming_is_taken_when_it_is_over(
    tmp_path: Path, codes: list[str]
) -> None:
    w = World(tmp_path)
    w.chain.step(None)  # the first poll notes the standing yes
    raw, rec = w.record()
    before = _files(w)
    w.pre_arm = codes
    for _ in range(3):
        assert w.judge(raw, rec, reconciled=False) is None
        w.chain.step(None)
        w.later(2)
    assert _files(w) == before and w.reports == [] and w.pages == []
    w.pre_arm = []
    assert w.judge(raw, rec) == []
    w.settle([])
    assert w.night().status == night.TAKEN and [r["taken"] for r in w.reports] == [True]


def test_wait_for_the_old_lease_lasts_150_s_from_the_start_and_then_it_is_judged(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.pre_arm = [NO_LEASE]
    w.later(149.9)
    assert w.judge(raw, rec) is None
    w.later(0.1)
    assert w.judge(raw, rec) == [NO_LEASE] and w.night().status == night.JUDGING


def test_wait_not_after_the_first_reconcile_of_this_process(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.pre_arm = [UNCLEAN]
    assert w.judge(raw, rec, reconciled=True) == [UNCLEAN]


@pytest.mark.parametrize("other", ["LATCHED", "ACCOUNT_UNREADABLE", "PAGER_UNVERIFIED", "ARM_EXPIRED"])
def test_wait_any_other_code_beside_them_is_judged_at_once(tmp_path: Path, other: str) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    w.pre_arm = [other, NO_LEASE, UNCLEAN]
    assert w.judge(raw, rec, reconciled=False) == w.pre_arm
    w.pre_arm = []
    assert w.judge(raw, rec) is None  # and final


@pytest.mark.parametrize("what", ["marker", "no_figures", "kill"])
def test_wait_what_only_the_chain_sees_against_it_is_judged_at_once_too(tmp_path: Path, what: str) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    if what == "marker":
        w.chain.suspend("LATCH_DAY")
    elif what == "kill":
        w.kill(1)
    else:
        w.auto = {**w.auto, "grant_figures_sha256": None}
    w.pre_arm = [UNCLEAN]
    codes = w.judge(raw, rec, reconciled=False)
    want = {"marker": "AUTO_SUSPENDED", "kill": "KILL_IN_FORCE", "no_figures": "AUTO_STATE_UNREADABLE"}[what]
    assert codes == [want, UNCLEAN]


def test_wait_not_for_an_arming_this_night_already_had(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.settle([])
    w.start()
    w.pre_arm = [UNCLEAN]
    assert w.judge(raw, rec, reconciled=False) == ["AUTO_RESTART"]


def test_wait_a_marker_the_owner_already_answered_does_not_end_the_wait_and_is_not_touched_by_it(
    tmp_path: Path,
) -> None:
    w = World(tmp_path)
    marker.write(w.data, "LATCH", w.t - dt.timedelta(days=2))  # older than the standing yes: a judgement clears it
    marker.note(w.data, {**w.auto, "granted_at": (w.t - dt.timedelta(days=3)).isoformat()}, after=True)
    raw, rec = w.record()
    w.pre_arm = [UNCLEAN]
    assert w.judge(raw, rec, reconciled=False) is None and w.marker().present
    w.pre_arm = []
    assert w.judge(raw, rec) == [] and not w.marker().present


def test_wait_a_check_that_raises_uses_the_try_once_and_never_again(tmp_path: Path) -> None:
    """An exception at every poll would cost every poll its protective work."""
    w = World(tmp_path)
    raw, rec = w.record()

    def boom() -> list[str]:
        raise RuntimeError("half-way")

    with pytest.raises(RuntimeError):
        w.chain.judge(raw, rec, AUTO_ENV, boom, armed=False, starting=lambda: [UNCLEAN])
    assert w.night().status == night.JUDGING
    assert w.judge(raw, rec, reconciled=False) is None


# ---- issued a moment ahead of this clock -------------------------------------------------------------------------------
@pytest.mark.parametrize("ahead", [0.4, 5.0])
def test_wait_an_arming_issued_up_to_5_s_ahead_is_taken_when_its_second_has_come(tmp_path: Path, ahead: float) -> None:
    w = World(tmp_path)
    w.chain.step(None)  # the first poll notes the standing yes
    raw, rec = w.record(issued_at=(w.t + dt.timedelta(seconds=ahead)).isoformat())
    before = _files(w)
    w.pre_arm = ["ARM_NOT_STARTED"]
    assert w.judge(raw, rec) is None and _files(w) == before
    w.pre_arm = []
    w.later(ahead - 0.1)
    assert w.judge(raw, rec) is None  # still ahead, whatever the other checks say
    w.later(0.1)
    assert w.judge(raw, rec) == []


def test_wait_not_for_an_arming_more_than_5_s_ahead(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record(issued_at=(w.t + dt.timedelta(seconds=5.1)).isoformat())
    w.pre_arm = ["ARM_NOT_STARTED"]
    assert w.judge(raw, rec) == ["ARM_NOT_STARTED"]


# ---- 09:59 -----------------------------------------------------------------------------------------------------------
def test_wait_no_take_at_or_after_0959(tmp_path: Path) -> None:
    for i, (at, want) in enumerate([((9, 58, 59), []), ((9, 59, 0), ["AUTO_PAST_DEADLINE"]), ((10, 30, 0), None)]):
        w = World(tmp_path / str(i))
        w.at(*at)
        raw, rec = w.record()
        assert w.judge(raw, rec) == (["AUTO_PAST_DEADLINE"] if want is None else want)


def test_wait_a_judgement_that_begins_before_0959_and_ends_after_it_takes_nothing(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.at(9, 58, 58)
    raw, rec = w.record()

    def slow() -> list[str]:
        w.later(3)
        return []

    assert w.chain.judge(raw, rec, AUTO_ENV, slow, armed=False) == ["AUTO_PAST_DEADLINE"]


@pytest.mark.parametrize("why", ["start", "ahead"])
def test_wait_ends_at_0959(tmp_path: Path, why: str) -> None:
    w = World(tmp_path)
    w.at(9, 58, 57)
    w.start()
    w.pre_arm = [UNCLEAN, NO_LEASE] if why == "start" else ["ARM_NOT_STARTED"]
    raw, rec = w.record(issued_at=(w.t + dt.timedelta(seconds=4 if why == "ahead" else 0)).isoformat())
    assert w.judge(raw, rec, reconciled=False) is None
    w.later(3)
    codes = w.judge(raw, rec, reconciled=False)
    assert codes is not None and "AUTO_PAST_DEADLINE" in codes
    w.settle(codes)
    assert w.night().status == night.REFUSED and w.reports[-1]["taken"] is False


# ---- what comes up during the wait wins ------------------------------------------------------------------------------
def _kill(w: World) -> None:
    w.kill(1)


def _kill_and_clear(w: World) -> None:
    w.kill(1, None)
    w.kill_clear()


def _kill_unreadable(w: World) -> None:
    (w.control / "stop").write_text("x")


def _marker(w: World) -> None:
    w.chain.suspend("LATCH_DAY")


def _marker_unwritable(w: World) -> None:
    w.data.chmod(0o555)
    w.chain.suspend("LATCH_DAY")
    w.data.chmod(0o755)


def _latch(w: World) -> None:
    w.latches.trip("unprotected", "standing", "TEST", w.t)
    w.pre_arm = ["LATCHED"]  # as the gateway's own check says it


def _no_grant(w: World) -> None:
    w.auto = {"granted": False}


HINDER: list[Callable[[World], None] | None] = [
    None, _kill, _kill_and_clear, _kill_unreadable, _marker, _marker_unwritable, _latch, _no_grant,
]  # fmt: skip


@pytest.mark.parametrize("polled", [False, True], ids=["seen_first_by_the_judgement", "seen_by_a_poll"])
@pytest.mark.parametrize("why", ["start", "ahead"])
@pytest.mark.parametrize("hinder", HINDER)
def test_wait_never_ends_in_an_arming_that_a_fresh_judgement_would_refuse(
    tmp_path: Path, hinder: Callable[[World], None] | None, why: str, polled: bool
) -> None:
    w = World(tmp_path / "a")
    raw, rec = w.record(issued_at=(w.t + dt.timedelta(seconds=4 if why == "ahead" else 0)).isoformat())
    w.pre_arm = ["ARM_NOT_STARTED"] if why == "ahead" else [UNCLEAN, NO_LEASE]
    assert w.judge(raw, rec, reconciled=False) is None
    w.chain.step(None)
    w.pre_arm = []
    w.later(1)
    if hinder is not None:
        hinder(w)
    if polled:
        w.chain.step(None)
    w.later(4)
    shutil.copytree(w.data, tmp_path / "b" / "data")  # the same disk, for a process that never waited
    shutil.copytree(w.control, tmp_path / "b" / "control")
    codes = w.judge(raw, rec)

    f = World(tmp_path / "c", w.t)
    f.data, f.control, f.auto, f.pre_arm = tmp_path / "b" / "data", tmp_path / "b" / "control", w.auto, w.pre_arm
    f.start()
    fresh = f.judge(raw, rec)
    if hinder is None:
        assert codes == fresh == []
    else:
        assert codes, "the arming was taken"
    if fresh:
        assert codes


# ---- through the real gateway ----------------------------------------------------------------------------------------
def _starting(tmp_path: Path, old_lease_s: float) -> proto.AutoRig:
    """A gateway that has not polled yet, beside the old process's lease with so much time left, and tonight's arming."""
    r = proto.rig(tmp_path, polls=0)
    r.lease_store.rows["live-main"] = ["execution.old", 7, r.clock() + dt.timedelta(seconds=old_lease_s)]
    proto.issue(r)
    return r


def _polls(r: Any, n: int) -> None:
    for _ in range(n):
        r.beat()
        r.gw.poll()
        proto.later(r, 2)


def test_wait_hook_a_first_poll_waits_and_the_second_takes(tmp_path: Path) -> None:
    r = proto.rig(tmp_path, polls=0)
    proto.issue(r)
    _polls(r, 1)
    assert not r.gw.armed() and night.read(r.data).status is None and r.gw.arm_refused == [] and r.take_reports == []
    _polls(r, 1)
    assert r.gw.armed() and [x["taken"] for x in r.take_reports] == [True]
    assert "ARM_REFUSED" not in r.pages


def test_wait_hook_a_view_that_is_unclean_after_the_first_reconcile_is_a_refusal(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    r.gw.reconcile_clean = False
    proto.issue(r)
    _polls(r, 1)
    assert not r.gw.armed() and r.gw.arm_refused == [UNCLEAN] and night.read(r.data).status == night.REFUSED


def test_wait_hook_the_old_process_s_lease_is_waited_for(tmp_path: Path) -> None:
    r = _starting(tmp_path, 100)
    _polls(r, 49)
    assert not r.gw.armed() and night.read(r.data).status is None and "ARM_REFUSED" not in r.pages
    _polls(r, 3)
    assert r.gw.armed() and proto.arms(r) == 1


def test_wait_hook_a_lease_that_never_comes_free_is_a_refusal_after_150_s(tmp_path: Path) -> None:
    r = _starting(tmp_path, 3000)
    _polls(r, 77)
    assert not r.gw.armed() and r.gw.arm_refused == [NO_LEASE] and night.read(r.data).status == night.REFUSED
    assert [(x["taken"], x["codes"]) for x in r.take_reports] == [(False, [NO_LEASE])]


@pytest.mark.parametrize("what", ["kill", "latch", "marker"])
def test_wait_hook_a_stop_during_the_wait_wins(tmp_path: Path, what: str) -> None:
    r = _starting(tmp_path, 60)
    _polls(r, 5)
    if what == "kill":
        r.kill(1)
        (r.control / "ROOT").unlink()
        proto.touch(r)
    elif what == "latch":
        r.gw.latches.trip("unprotected", "standing", "TEST", r.clock())
    else:
        marker.write(r.data, "TEST", r.clock())
    _polls(r, 60)
    assert not r.gw.armed() and r.gw.arming is None and proto.arms(r) == 0
    assert night.read(r.data).status == night.REFUSED


def test_wait_hook_an_arming_a_moment_ahead_is_taken_a_poll_later(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    proto.issue(r, issued_at=(r.clock() + dt.timedelta(seconds=1.5)).isoformat())
    _polls(r, 1)
    assert not r.gw.armed() and night.read(r.data).status is None and "ARM_REFUSED" not in r.pages
    _polls(r, 1)
    assert r.gw.armed()


def test_wait_hook_nothing_is_taken_at_0959(tmp_path: Path) -> None:
    r = proto.rig(tmp_path, now=T.replace(minute=58, second=50))
    r.clock.t = T.replace(minute=59)
    proto.issue(r)
    _polls(r, 1)
    assert r.gw.arming is None and proto.arms(r) == 0 and r.gw.arm_refused == ["AUTO_PAST_DEADLINE"]


# ---- a broker account that cannot be read ------------------------------------------------------------------------------
def _account_fails(r: Any, n: int) -> None:
    real, left = r.b.account, [n]

    def account() -> Any:
        if left[0] > 0:
            left[0] -= 1
            raise TransportError("t")
        return real()

    r.b.account = account


def test_wait_hook_an_account_that_cannot_be_read_once_is_asked_again(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    proto.issue(r)
    _account_fails(r, 2)
    _polls(r, 1)
    assert not r.gw.armed() and night.read(r.data).status is None and r.take_reports == [] and r.pages == []
    _polls(r, 4)
    assert r.gw.armed() and night.read(r.data).status == night.TAKEN and "ARM_REFUSED" not in r.pages


def test_wait_hook_an_account_still_not_read_at_0957_is_a_refusal(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    proto.issue(r)
    _account_fails(r, 10**6)
    r.clock.t = T.replace(minute=56, second=56)
    r.beat()
    r.gw.poll()
    assert night.read(r.data).status is None
    r.clock.t = T.replace(minute=57)
    r.beat()
    r.gw.poll()
    n = night.read(r.data)
    assert not r.gw.armed() and n.status == night.REFUSED and n.codes == ("ACCOUNT_UNREADABLE",)
    assert "ARM_REFUSED" in r.pages


@pytest.mark.parametrize("what", ["kill", "disarm"])
def test_wait_hook_a_stop_while_the_account_cannot_be_read_wins(tmp_path: Path, what: str) -> None:
    r = proto.rig(tmp_path)
    proto.issue(r)
    _account_fails(r, 2)
    _polls(r, 1)
    if what == "kill":
        r.kill(1)
        proto.touch(r)
    else:
        r.gw.disarm(DisarmReason.OWNER)
    _polls(r, 5)
    assert not r.gw.armed() and night.read(r.data).status == night.REFUSED and marker.read(r.data).present
