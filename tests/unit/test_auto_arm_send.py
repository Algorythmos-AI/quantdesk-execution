"""The take report leaves on a thread of its own (`auto_arm.Chain`): no poll, exit or sell waits for the api, and the
answer counts from the poll that picks it up."""

from __future__ import annotations

import datetime as dt
import threading
import time
from pathlib import Path
from typing import Any

from quantdesk_execution import auto_arm
from quantdesk_execution.auto_arm import night
from quantdesk_execution.auto_arm.chain import send_thread
from unit import auto_arm_rig as proto
from unit.auto_arm_world import T, World
from unit.test_auto_arm_holes import confirm, enter, take

UNREPORTED = ["AUTO_TAKE_UNREPORTED"]


def _taken(w: World) -> Any:
    """Taken and confirmed, its report started and kept back."""
    w.held = []
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    assert w.chain.step(rec) is None
    w.confirm()
    return rec


def said(w: World) -> list[tuple[bool, list[str]]]:
    return [(r["taken"], r["codes"]) for r in w.reports]


def test_send_the_answer_counts_from_the_poll_that_picks_it_up(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None and len(w.held) == 1 and w.reports == []  # the poll is over, the api was not waited for
    for _ in range(3):
        w.later(1)
        assert w.chain.step(rec) is None
    assert w.chain.entry_codes(rec) == UNREPORTED and len(w.held) == 1
    w.held.pop()()
    assert w.chain.entry_codes(rec) == UNREPORTED  # answered, and no poll has read it
    w.later(1)
    assert w.chain.step(rec) is None
    assert w.chain.entry_codes(rec) == [] and w.held == [] and len(w.reports) == 1


def test_send_repeats_back_off_5_10_30_and_then_every_60_s(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 99
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    at = []
    for s in range(300):
        n = len(w.reports)
        assert w.chain.step(rec) is None
        if len(w.reports) > n:
            at.append(s)
        w.later(1)
    assert at == [0, 5, 15, 45, 105, 165, 225, 285]


def test_send_the_back_off_of_a_take_is_not_the_one_of_its_end(tmp_path: Path) -> None:
    """A take unanswered up to 09:59 waits 60 s between two sends. That it was let go is told at once, and 5 s later."""
    w = World(tmp_path)
    w.report_answers = [(None, ())] * 99
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    while w.t < T.replace(minute=59):
        assert w.chain.step(rec) is None
        w.later(1)
    w.reports.clear()
    assert w.chain.step(rec) == auto_arm.DROP
    assert said(w) == [(False, ["AUTO_UNCONFIRMED"])]
    w.later(5)
    w.chain.step(None)
    assert len(w.reports) == 2


def test_send_one_at_a_time_and_one_that_never_comes_back_is_left_behind(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None
    for _ in range(9):
        w.later(1)
        w.chain.step(rec)
    assert len(w.held) == 1 and w.pages == []
    w.later(1)
    w.chain.step(rec)
    assert len(w.held) == 2 and w.pages == []
    first, second = w.held
    w.report_answers = [(422, ("NO_SUCH_ARMING",))]
    first()  # the late answer of the one left behind is nobody's
    w.later(1)
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) == UNREPORTED
    second()
    w.later(1)
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) == []


def test_send_a_refusal_lets_the_arming_go_in_the_poll_that_picks_it_up(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None
    w.report_answers = [(422, ("NO_SUCH_ARMING",))]
    w.held.pop()()
    w.later(1)
    assert w.chain.step(rec) == auto_arm.DROP
    assert w.night().status == night.DROPPED and w.night().codes == ("ARM_TAKE_REPORT_REFUSED",)
    assert len(w.held) == 1
    w.held.pop()()
    assert said(w)[-1] == (False, ["ARM_TAKE_REPORT_REFUSED"])


def test_send_a_kill_in_the_poll_that_picks_up_a_refusal_is_still_a_kill(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None
    w.report_answers = [(422, ("NO_SUCH_ARMING",))]
    w.held.pop()()
    w.kill()
    w.later(1)
    assert w.chain.step(rec) == auto_arm.KILL and w.marker().present


def test_send_an_answer_picked_up_at_0959_notes_nothing(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None
    w.at(9, 58, 52)
    assert w.chain.step(rec) is None  # the first one is left behind and it is sent once more
    w.held[-1]()
    w.at(9, 59)
    assert w.chain.step(rec) == auto_arm.DROP and w.night().codes == ("AUTO_TAKE_UNREPORTED",)


def test_send_the_answer_to_a_take_let_go_meanwhile_changes_nothing(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None
    w.at(9, 58, 55)
    w.chain.step(rec)
    w.at(9, 59)
    assert w.chain.step(rec) == auto_arm.DROP
    n = len(w.held)
    w.held[-1]()  # 200 to the take
    w.later(1)
    w.chain.step(None)
    assert w.night().status == night.DROPPED and w.night().untold and len(w.held) == n + 1
    w.held[-1]()
    w.later(1)
    w.chain.step(None)
    assert not w.night().untold and [x[0] for x in said(w)] == [True, False]


def test_send_a_refusal_of_a_take_let_go_meanwhile_is_nobodys(tmp_path: Path) -> None:
    w = World(tmp_path)
    rec = _taken(w)
    assert w.held is not None
    w.at(9, 58, 55)
    w.chain.step(rec)
    w.at(9, 59)
    assert w.chain.step(rec) == auto_arm.DROP
    pages = list(w.pages)
    w.report_answers = [(422, ("NO_SUCH_ARMING",))]
    w.held[-1]()
    w.later(1)
    w.chain.step(None)
    assert w.pages == pages and w.night().codes == ("AUTO_TAKE_UNREPORTED",) and w.night().untold


def test_send_with_no_thread_to_be_had_is_a_failed_send(tmp_path: Path) -> None:
    w = World(tmp_path)

    def none(_send: Any) -> None:
        raise RuntimeError("can't start new thread")

    w.chain.spawn = none
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    for _ in range(2):
        assert w.chain.step(rec) is None
        w.later(1)
    assert w.reports == [] and w.chain.entry_codes(rec) == ["AUTO_UNCONFIRMED"]
    w.chain.spawn = w._spawn
    w.later(5)
    w.chain.step(rec)
    assert len(w.reports) == 1


def _wait(what: Any) -> None:
    end = time.monotonic() + 5
    while not what():
        assert time.monotonic() < end
        time.sleep(0.005)


def test_send_the_real_thread_never_needs_the_gateways_lock(tmp_path: Path) -> None:
    """The gateway's lock is held here for as long as the send takes, by another thread than the send's."""
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    r.chain.spawn = send_thread
    threads: list[threading.Thread] = []

    def sink(_doc: Any) -> Any:
        threads.append(threading.current_thread())
        return 200, ()

    r.take_sink = sink
    with r.gw.lock:
        take(r)
        _wait(lambda: r.take_reports and not threads[0].is_alive())
    assert threads[0].daemon and threads[0] is not threading.current_thread()
    confirm(r)
    assert enter(r, "ABC")[1].status == "accepted"


def test_send_no_poll_exit_or_sell_waits_for_an_api_that_does_not_answer(tmp_path: Path) -> None:
    r = proto.rig(tmp_path)
    assert isinstance(r, proto.AutoRig)
    r.chain.spawn = send_thread
    go, inside = threading.Event(), threading.Event()

    def stuck(_doc: Any) -> Any:
        inside.set()
        go.wait(20)
        return 200, ()

    r.take_sink = stuck
    began = time.monotonic()
    try:
        take(r)
        assert inside.wait(5) and r.gw.armed()
        for _ in range(5):
            r.clock.t += dt.timedelta(seconds=2)
            r.beat()
            r.gw.poll()
        assert time.monotonic() - began < 5 and enter(r, "ABC")[1].status == "refused"
    finally:
        go.set()
